"""Фоновое обогащение каталога.

Состояние игры хранится в game.enrich_state:
new|partial|complete|blocked|failed. Селектор берёт только new и
partial с наступившим enrich_next_at. Сеть — вне транзакции,
запись — батчами по 500.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, delete, func, or_
from sqlmodel import Session, select

from app.core.steam_api import (
    create_http_session,
    fetch_app_reviews,
    fetch_game_metadata,
)
from app.db.models import Game, GameTag, TopSeller, UserGame
from app.db.session import worker_engine
from app.services import catalog, jobs

logger = logging.getLogger(__name__)

MAX_WORKERS = 5
BATCH_SIZE = 500
RATE_LIMIT_RETRY = timedelta(minutes=1)
TRANSIENT_TAG_ERRORS = {"http_429", "http_5xx", "network"}
BLOCKING_ERRORS = {"not_found", "age_gate"}

_thread_local = threading.local()


def _http_session():
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = create_http_session(pool_maxsize=8)
        _thread_local.session = session
    return session


@dataclass(frozen=True)
class FetchResult:
    appid: int
    data: dict | None
    error: str | None
    reviews: dict | None


@dataclass(frozen=True)
class EnrichResult:
    selected: int
    processed: int
    completed: int
    partial: int
    blocked: int
    failed: int
    errors: dict[str, int]
    duration_ms: int

    def as_dict(self) -> dict:
        return {
            "selected": self.selected,
            "processed": self.processed,
            "completed": self.completed,
            "partial": self.partial,
            "blocked": self.blocked,
            "failed": self.failed,
            "errors": self.errors,
            "duration_ms": self.duration_ms,
        }


def _priority_expr():
    """0 — есть в библиотеке, 1 — в топе, 2 — остальные."""
    in_library = select(UserGame.id).where(UserGame.appid == Game.appid).exists()
    in_top = select(TopSeller.id).where(TopSeller.appid == Game.appid).exists()
    return case((in_library, 0), (in_top, 1), else_=2)


def _due_conditions(
    *,
    priority: int | None,
    appids: list[int] | None,
    now,
) -> list:
    """Общие условия очереди для селектора и подсчёта."""
    conditions = [
        Game.enrich_state.in_(("new", "partial")),
        or_(Game.enrich_next_at.is_(None), Game.enrich_next_at <= now),
    ]
    if priority is not None:
        conditions.append(_priority_expr() == priority)
    if appids is not None:
        conditions.append(Game.appid.in_(appids))
    return conditions


def count_due_games(
    session: Session,
    *,
    priority: int | None = None,
    appids: list[int] | None = None,
    now=None,
) -> int:
    """Сколько игр готово к обогащению (для прогресса и батчей)."""
    if appids is not None and not appids:
        return 0
    now = now or catalog.utc_now()
    stmt = select(func.count(Game.appid)).where(
        *_due_conditions(priority=priority, appids=appids, now=now)
    )
    return int(session.scalar(stmt) or 0)


def select_due_games(
    session: Session,
    *,
    limit: int = BATCH_SIZE,
    priority: int | None = None,
    appids: list[int] | None = None,
    now=None,
) -> list[Game]:
    """Игры, которым пора обогащаться, в порядке приоритета."""
    if appids is not None and not appids:
        return []
    now = now or catalog.utc_now()
    priority_expr = _priority_expr()

    stmt = (
        select(Game)
        .where(*_due_conditions(priority=priority, appids=appids, now=now))
        .order_by(
            priority_expr,
            Game.enrich_attempts,
            # Сначала популярные игры: выше шанс, что они доступны и дадут теги.
            func.coalesce(Game.total_positive, -1).desc(),
            Game.appid,
        )
        .limit(limit)
    )
    return list(session.exec(stmt).all())


def _fetch_one(appid: int, need_reviews: bool) -> FetchResult:
    http = _http_session()
    data, error = fetch_game_metadata(appid, session=http)

    reviews = None
    if need_reviews and data is not None and error not in BLOCKING_ERRORS:
        reviews = fetch_app_reviews(appid, session=http)

    return FetchResult(appid=appid, data=data, error=error, reviews=reviews)


def _apply_data(session: Session, game: Game, result: FetchResult) -> None:
    data = result.data or {}
    for field in (
        "name",
        "genres",
        "tags",
        "developers",
        "publishers",
        "categories",
        "release_year",
        "header_image",
        "app_type",
    ):
        value = data.get(field)
        if value not in (None, ""):
            setattr(game, field, value)

    reviews = result.reviews or {}
    for field in ("review_score_desc", "total_positive", "total_negative"):
        value = reviews.get(field)
        if value is not None:
            setattr(game, field, value)

    if data.get("tags"):
        session.exec(delete(GameTag).where(GameTag.appid == game.appid))
        for tag in str(data["tags"]).split(","):
            tag = tag.strip()
            if tag:
                session.add(GameTag(appid=game.appid, tag=tag))


def _apply_state(game: Game, result: FetchResult, now) -> str:
    """Меняет состояние игры и возвращает итоговую категорию для статистики."""
    error = result.error
    attempts = (game.enrich_attempts or 0) + 1

    if result.data is None:
        if error == "http_429":
            # Лимит Steam — не вина игры: не сжигаем попытку, повторяем скоро.
            catalog.set_state(
                game,
                game.enrich_state,
                attempts=game.enrich_attempts or 0,
                next_at=now + RATE_LIMIT_RETRY,
                error=error,
            )
            return game.enrich_state

        if error in BLOCKING_ERRORS:
            catalog.set_state(
                game,
                "blocked",
                attempts=attempts,
                next_at=catalog.blocked_until(error, now),
                error=error,
            )
            return "blocked"

        # Данных не получили: не выдаём игру за «partial», если она ещё «new».
        keep = "new" if game.enrich_state == "new" else "partial"
        return _finish_attempt(game, attempts, error or "empty", now, keep)

    # Данные appdetails получены. Ошибка могла прийти только со страницы тегов:
    # not_found/age_gate там не блокируют игру, если есть жанры.
    scorable = bool(game.tags) or bool(game.genres)
    if scorable and error not in TRANSIENT_TAG_ERRORS:
        catalog.set_state(
            game,
            "complete",
            attempts=0,
            next_at=None,
            error=None,
            enriched_at=now,
        )
        return "complete"

    if scorable:
        # Данные пригодны, но теги не догрузились из-за временной ошибки.
        return _finish_attempt(game, attempts, error or "no_tags", now)

    return _finish_attempt(game, attempts, error or "no_tags", now)


def _finish_attempt(
    game: Game,
    attempts: int,
    error: str,
    now,
    state: str = "partial",
) -> str:
    next_at = catalog.next_retry_at(attempts, now)
    if next_at is None:
        catalog.set_state(
            game,
            "failed",
            attempts=attempts,
            next_at=None,
            error=error,
            enriched_at=now,
        )
        return "failed"

    catalog.set_state(
        game,
        state,
        attempts=attempts,
        next_at=next_at,
        error=error,
    )
    return state


def _persist(results: list[FetchResult], now) -> tuple[dict[str, int], dict[str, int]]:
    counters = {"complete": 0, "partial": 0, "blocked": 0, "failed": 0}
    errors: dict[str, int] = {}
    if not results:
        return counters, errors

    with Session(worker_engine) as session:
        for start in range(0, len(results), BATCH_SIZE):
            batch = results[start:start + BATCH_SIZE]
            appids = [item.appid for item in batch]
            games = {
                game.appid: game
                for game in session.exec(
                    select(Game).where(Game.appid.in_(appids))
                ).all()
            }

            for item in batch:
                game = games.get(item.appid)
                if game is None:
                    continue
                if item.error:
                    errors[item.error] = errors.get(item.error, 0) + 1
                _apply_data(session, game, item)
                outcome = _apply_state(game, item, now)
                counters[outcome] = counters.get(outcome, 0) + 1
                if item.data is not None and game.enriched_at is None:
                    game.enriched_at = now
                session.add(game)

            session.commit()

    return counters, errors


def update_game_data(
    appids: list[int] | None = None,
    limit: int = BATCH_SIZE,
    priority: int | None = None,
    progress=None,
) -> EnrichResult:
    """Обогащает игры, которым пора по состоянию и backoff.

    Работа идёт батчами по BATCH_SIZE: после каждого батча результат
    сохраняется, поэтому прерывание не теряет обработанные игры.
    """
    started = time.perf_counter()
    now = catalog.utc_now()

    with Session(worker_engine) as session:
        due = count_due_games(
            session,
            priority=priority,
            appids=appids,
            now=now,
        )
    total = min(due, limit)

    if total == 0:
        logger.info("Очередь обогащения пуста: сетевых вызовов нет")
        if progress is not None:
            progress(total=0, message="Очередь обогащения пуста")
        return EnrichResult(0, 0, 0, 0, 0, 0, {}, 0)

    logger.info(
        "Обогащение: к обработке %s игр, приоритет=%s, воркеров=%s, батч=%s",
        total,
        priority if priority is not None else "любой",
        MAX_WORKERS,
        BATCH_SIZE,
    )
    if progress is not None:
        progress(total=total, message="Обогащение каталога")

    counters = {"complete": 0, "partial": 0, "blocked": 0, "failed": 0}
    errors: dict[str, int] = {}
    processed = 0

    while processed < total:
        batch_limit = min(BATCH_SIZE, total - processed)
        with Session(worker_engine) as session:
            selected = select_due_games(
                session,
                limit=batch_limit,
                priority=priority,
                appids=appids,
                now=now,
            )
            rows = [
                (game.appid, game.total_positive, game.review_score_desc)
                for game in selected
            ]

        if not rows:
            break

        need_reviews = {
            appid
            for appid, total_positive, review_desc in rows
            if total_positive is None
            or total_positive < 0
            or review_desc in (None, "Error")
        }

        results: list[FetchResult] = []
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {
                executor.submit(_fetch_one, appid, appid in need_reviews): appid
                for appid, _, _ in rows
            }
            for future in as_completed(futures):
                results.append(future.result())

        batch_counters, batch_errors = _persist(results, now)
        for key, value in batch_counters.items():
            counters[key] = counters.get(key, 0) + value
        for key, value in batch_errors.items():
            errors[key] = errors.get(key, 0) + value

        processed += len(results)
        if progress is not None:
            progress(
                progress=processed,
                total=total,
                message=f"Обогащение: {processed}/{total}",
            )

    result = EnrichResult(
        selected=total,
        processed=processed,
        completed=counters["complete"],
        partial=counters["partial"],
        blocked=counters["blocked"],
        failed=counters["failed"],
        errors=errors,
        duration_ms=round((time.perf_counter() - started) * 1000),
    )
    logger.info(
        "Обогащение завершено: обработано=%s complete=%s partial=%s "
        "blocked=%s failed=%s ошибки=%s duration_ms=%s",
        result.processed,
        result.completed,
        result.partial,
        result.blocked,
        result.failed,
        result.errors,
        result.duration_ms,
    )
    return result


_enrich_lock = threading.Lock()


def run_enrichment_once(
    appids: list[int] | None = None,
    limit: int = BATCH_SIZE,
    priority: int | None = None,
    progress=None,
) -> EnrichResult:
    """Запускает обогащение, если оно ещё не идёт (защита от параллельных запусков)."""
    if not _enrich_lock.acquire(blocking=False):
        logger.info("Обогащение уже выполняется, повторный запуск пропущен")
        return EnrichResult(0, 0, 0, 0, 0, 0, {}, 0)
    try:
        return update_game_data(
            appids=appids,
            limit=limit,
            priority=priority,
            progress=progress,
        )
    finally:
        _enrich_lock.release()


def run_enrichment_task(
    limit: int = BATCH_SIZE,
    priority: int | None = None,
    progress=None,
) -> dict:
    """Job-обёртка: своя сессия уже внутри update_game_data."""
    return run_enrichment_once(
        limit=limit,
        priority=priority,
        progress=progress,
    ).as_dict()


_enrich_loop_lock = threading.Lock()
_enrich_loop_started = False


def start_enrichment_loop(interval: int = 600) -> bool:
    """Фоновый цикл: периодически ставит обогащение в очередь задач.

    Цикл создаётся один раз на процесс; повторный вызов ничего не делает.
    """
    global _enrich_loop_started

    with _enrich_loop_lock:
        if _enrich_loop_started:
            logger.info("Enrich-цикл уже запущен, повторный запуск пропущен")
            return False
        _enrich_loop_started = True

    def _loop():
        while True:
            time.sleep(interval)
            try:
                jobs.submit("enrich", "global", run_enrichment_task)
            except Exception:
                logger.exception("Не удалось поставить enrich-задачу в очередь")

    threading.Thread(target=_loop, daemon=True, name="enrich-loop").start()
    logger.info("Фоновое обогащение запущено (интервал %s с)", interval)
    return True


if __name__ == "__main__":
    update_game_data()
