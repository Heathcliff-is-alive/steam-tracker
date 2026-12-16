"""Сервис каталога: скелеты игр, состояние обогащения и статистика.

Каждая строка Game имеет состояние new|partial|complete|blocked|failed.
Состояние меняется только здесь и в app.workers.enrich_worker.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, text
from sqlmodel import Session, select

from app.core.steam_api import (
    CatalogPage,
    create_http_session,
    fetch_catalog_page,
)
from app.db.models import Game

logger = logging.getLogger(__name__)

CATALOG_TARGET = 10_000
CHUNK_SIZE = 500
PAGE_SIZE = 100
MAX_PAGE_REQUESTS = 600
BACKOFF_HOURS = (1, 6, 24)
MAX_ATTEMPTS = len(BACKOFF_HOURS) + 1
BLOCKED_NOT_FOUND_DAYS = 30
BLOCKED_AGE_GATE_DAYS = 90

DEFAULT_SORTS = (
    "Reviews_DESC",
    "TopSellers",
    "Released_DESC",
    "Price_ASC",
    "Price_DESC",
)
DEFAULT_GENRES = (
    "Action",
    "Adventure",
    "RPG",
    "Strategy",
    "Simulation",
    "Indie",
    "Casual",
    "Racing",
    "Sports",
)

TRANSIENT_ERRORS = {"http_429", "http_5xx", "network"}
ENRICH_STATES = {"new", "partial", "complete", "blocked", "failed"}


@dataclass(frozen=True)
class IngestResult:
    added: int
    updated: int
    skipped_complete: int
    total: int
    duration_ms: int

    def as_dict(self) -> dict:
        return {
            "added": self.added,
            "updated": self.updated,
            "skipped_complete": self.skipped_complete,
            "total": self.total,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class CatalogIngestResult:
    target: int
    total: int
    added: int
    updated: int
    skipped_complete: int
    pages: int
    requests: int
    errors: dict[str, int]
    duration_ms: int

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "total": self.total,
            "added": self.added,
            "updated": self.updated,
            "skipped_complete": self.skipped_complete,
            "pages": self.pages,
            "requests": self.requests,
            "errors": self.errors,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class CatalogStats:
    total: int
    states: dict[str, int]
    by_type: dict[str, int]
    scorable: int
    scorable_coverage: float
    due: dict[str, int]
    overdue_blocked: int

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "new": self.states.get("new", 0),
            "partial": self.states.get("partial", 0),
            "complete": self.states.get("complete", 0),
            "blocked": self.states.get("blocked", 0),
            "failed": self.states.get("failed", 0),
            "scorable_coverage": self.scorable_coverage,
            "by_type": self.by_type,
            "due": self.due,
            "overdue_blocked": self.overdue_blocked,
        }


def utc_now() -> datetime:
    """Текущее время UTC (aware), как и в остальном проекте."""
    return datetime.now(UTC)


def is_scorable(game: Game) -> bool:
    """Игра пригодна для рекомендаций, если есть теги или хотя бы жанры."""
    return bool(game.tags) or bool(game.genres)


def next_retry_at(
    attempts: int,
    now: datetime | None = None,
) -> datetime | None:
    """Backoff 1 ч → 6 ч → 24 ч → ``None`` (после этого — failed)."""
    now = now or utc_now()
    if attempts < 1:
        return now
    if attempts > len(BACKOFF_HOURS):
        return None
    return now + timedelta(hours=BACKOFF_HOURS[attempts - 1])


def blocked_until(error: str | None, now: datetime | None = None) -> datetime:
    now = now or utc_now()
    days = BLOCKED_AGE_GATE_DAYS if error == "age_gate" else BLOCKED_NOT_FOUND_DAYS
    return now + timedelta(days=days)


def compute_state(game: Game) -> str:
    """Состояние по фактическому набору полей (для бэкфилла и reset)."""
    if is_scorable(game):
        return "complete"
    if any(
        getattr(game, name, None)
        for name in ("developers", "publishers", "categories", "app_type")
    ):
        return "partial"
    return "new"


def set_state(
    game: Game,
    state: str,
    *,
    attempts: int | None = None,
    next_at: datetime | None = None,
    error: str | None = None,
    enriched_at: datetime | None = None,
) -> None:
    """Единая точка смены состояния обогащения."""
    if state not in ENRICH_STATES:
        raise ValueError(f"Неизвестное состояние обогащения: {state}")
    game.enrich_state = state
    if attempts is not None:
        game.enrich_attempts = attempts
    game.enrich_next_at = next_at
    game.enrich_error = error
    if enriched_at is not None:
        game.enriched_at = enriched_at


def _chunks(items: list, size: int = CHUNK_SIZE):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _count_games(session: Session) -> int:
    return int(session.scalar(select(func.count(Game.appid))) or 0)


def ingest_skeleton(
    session: Session,
    rows: Iterable[dict],
) -> IngestResult:
    """Идемпотентный upsert скелетов из search/results.

    Не перезаписывает ``complete`` и не трогает уже заполненные поля.
    Один commit на вызов; вызывающий код группирует строки по 500.
    """
    started = time.perf_counter()
    normalized: list[dict] = []
    seen: set[int] = set()

    for row in rows:
        try:
            appid = int(row["appid"])
        except (KeyError, TypeError, ValueError):
            continue
        name = str(row.get("name") or "").strip()
        if not appid or not name or appid in seen:
            continue
        seen.add(appid)
        normalized.append(
            {
                "appid": appid,
                "name": name,
                "header_image": row.get("header_image"),
                "release_year": row.get("release_year"),
                "review_score_desc": row.get("review_score_desc"),
                "total_positive": row.get("total_positive"),
                "total_negative": row.get("total_negative"),
            }
        )

    if not normalized:
        return IngestResult(0, 0, 0, _count_games(session), 0)

    existing: dict[int, Game] = {}
    for chunk in _chunks([row["appid"] for row in normalized]):
        for game in session.exec(select(Game).where(Game.appid.in_(chunk))).all():
            existing[game.appid] = game

    added = 0
    updated = 0
    skipped_complete = 0

    for row in normalized:
        game = existing.get(row["appid"])
        if game is None:
            session.add(
                Game(
                    appid=row["appid"],
                    name=row["name"],
                    header_image=row["header_image"],
                    release_year=row["release_year"],
                    review_score_desc=row["review_score_desc"],
                    total_positive=row["total_positive"],
                    total_negative=row["total_negative"],
                    enrich_state="new",
                    enrich_attempts=0,
                )
            )
            added += 1
            continue

        if game.enrich_state == "complete":
            skipped_complete += 1
            continue

        changed = False
        if row["name"] and game.name != row["name"]:
            game.name = row["name"]
            changed = True
        if not game.header_image and row["header_image"]:
            game.header_image = row["header_image"]
            changed = True
        if game.release_year is None and row["release_year"] is not None:
            game.release_year = row["release_year"]
            changed = True
        if (
            game.review_score_desc in (None, "Error")
            and row["review_score_desc"]
        ):
            game.review_score_desc = row["review_score_desc"]
            changed = True
        if (
            (game.total_positive is None or game.total_positive < 0)
            and row["total_positive"] is not None
        ):
            game.total_positive = row["total_positive"]
            changed = True
        if (
            (game.total_negative is None or game.total_negative < 0)
            and row["total_negative"] is not None
        ):
            game.total_negative = row["total_negative"]
            changed = True

        if changed:
            session.add(game)
            updated += 1

    session.commit()
    total = _count_games(session)
    duration_ms = round((time.perf_counter() - started) * 1000)
    logger.info(
        "Каталог: +%s игр, обновлено %s, complete пропущено %s, всего %s",
        added,
        updated,
        skipped_complete,
        total,
    )
    return IngestResult(added, updated, skipped_complete, total, duration_ms)


def ingest_catalog(
    session: Session,
    *,
    region: str = "ru",
    target: int = CATALOG_TARGET,
    sorts: tuple[str, ...] = DEFAULT_SORTS,
    genres: tuple[str, ...] = DEFAULT_GENRES,
    max_requests: int = MAX_PAGE_REQUESTS,
    progress=None,
) -> CatalogIngestResult:
    """Наполняет каталог до ``target`` строк, обходя несколько сортировок и жанров.

    Страницы обходятся по кругу (по одной с каждого источника), дубли appid
    отбрасываются, ``ingest_skeleton`` вызывается пачками по 500 строк.
    """
    started = time.perf_counter()
    sources: list[tuple[str | None, str | None]] = [
        (sort_by, None) for sort_by in sorts
    ] + [(None, genre) for genre in genres]
    positions: dict[int, int] = {index: 0 for index in range(len(sources))}
    exhausted: set[int] = set()

    total = _count_games(session)
    added = 0
    updated = 0
    skipped_complete = 0
    pages = 0
    requests_made = 0
    errors: dict[str, int] = {}
    seen: set[int] = set()
    buffer: list[dict] = []

    def flush() -> None:
        nonlocal added, updated, skipped_complete, total
        if not buffer:
            return
        result = ingest_skeleton(session, buffer)
        added += result.added
        updated += result.updated
        skipped_complete += result.skipped_complete
        total = result.total
        buffer.clear()

    if progress is not None:
        progress(total=target, progress=min(total, target), message="Каталог: старт")

    http = create_http_session()
    try:
        while (
            total < target
            and len(exhausted) < len(sources)
            and requests_made < max_requests
        ):
            progressed = False
            for index, (sort_by, genre) in enumerate(sources):
                if index in exhausted:
                    continue
                if total >= target or requests_made >= max_requests:
                    break

                page: CatalogPage = fetch_catalog_page(
                    region=region,
                    start=positions[index],
                    count=PAGE_SIZE,
                    sort_by=sort_by or "Released_DESC",
                    genre=genre,
                    session=http,
                )
                requests_made += 1

                if page.error:
                    errors[page.error] = errors.get(page.error, 0) + 1
                    if page.error in TRANSIENT_ERRORS:
                        # Не двигаем позицию: повторим этот источник в след. круге.
                        continue
                    exhausted.add(index)
                    continue

                if not page.rows:
                    exhausted.add(index)
                    continue

                for row in page.rows:
                    try:
                        appid = int(row["appid"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if appid in seen:
                        continue
                    seen.add(appid)
                    buffer.append(row)

                pages += 1
                progressed = True
                positions[index] += PAGE_SIZE
                if positions[index] >= page.total_count:
                    exhausted.add(index)

                if len(buffer) >= CHUNK_SIZE:
                    flush()

                if progress is not None:
                    progress(
                        total=target,
                        progress=min(total, target),
                        message=(
                            f"Каталог: {total}/{target}, "
                            f"страниц {pages}, запросов {requests_made}"
                        ),
                    )

                if total >= target:
                    break

            if not progressed and requests_made >= max_requests:
                break
    finally:
        flush()
        http.close()

    result = CatalogIngestResult(
        target=target,
        total=total,
        added=added,
        updated=updated,
        skipped_complete=skipped_complete,
        pages=pages,
        requests=requests_made,
        errors=errors,
        duration_ms=round((time.perf_counter() - started) * 1000),
    )
    logger.info(
        "Каталог наполнен: total=%s target=%s добавлено=%s страниц=%s "
        "запросов=%s ошибки=%s duration_ms=%s",
        result.total,
        result.target,
        result.added,
        result.pages,
        result.requests,
        result.errors,
        result.duration_ms,
    )
    if progress is not None:
        progress(
            total=result.total,
            progress=result.total,
            message=f"Каталог: {result.total} игр",
        )
    return result


def backfill_header_images(session: Session) -> int:
    """Заполняет пустые картинки по appid, без сети."""
    result = session.execute(
        text(
            "UPDATE game SET header_image = "
            "'https://cdn.akamai.steamstatic.com/steam/apps/' || appid || '/header.jpg' "
            "WHERE header_image IS NULL OR header_image = ''"
        )
    )
    session.commit()
    filled = result.rowcount or 0
    logger.info("header_image заполнен без сети: %s строк", filled)
    return filled


def reset_state(session: Session) -> int:
    """Сбрасывает состояние обогащения и пересчитывает его по полям.

    Данные игры не удаляются; сбрасываются только state/attempts/backoff.
    """
    result = session.execute(
        text(
            "UPDATE game SET enrich_state = 'new', enrich_attempts = 0, "
            "enrich_next_at = NULL, enrich_error = NULL, enriched_at = NULL"
        )
    )
    session.commit()
    reset = result.rowcount or 0

    session.execute(
        text(
            "UPDATE game SET enrich_state = CASE "
            "WHEN (tags IS NOT NULL AND tags != '') "
            "  OR (genres IS NOT NULL AND genres != '') THEN 'complete' "
            "WHEN (developers IS NOT NULL AND developers != '') "
            "  OR (publishers IS NOT NULL AND publishers != '') "
            "  OR (categories IS NOT NULL AND categories != '') "
            "  OR (app_type IS NOT NULL AND app_type != '') THEN 'partial' "
            "ELSE 'new' END"
        )
    )
    session.commit()
    logger.info("Состояние обогащения сброшено: %s строк", reset)
    return reset


def stats(session: Session, now: datetime | None = None) -> CatalogStats:
    """Сводка по каталогу и очереди обогащения."""
    now = now or utc_now()

    state_rows = session.execute(
        select(Game.enrich_state, func.count(Game.appid)).group_by(
            Game.enrich_state
        )
    ).all()
    states = {state or "unknown": count for state, count in state_rows}

    type_rows = session.execute(
        select(func.coalesce(Game.app_type, "unknown"), func.count(Game.appid))
        .group_by(func.coalesce(Game.app_type, "unknown"))
        .order_by(func.count(Game.appid).desc())
    ).all()
    by_type = {app_type: count for app_type, count in type_rows}

    scorable_filter = or_(
        and_(Game.tags.is_not(None), Game.tags != ""),
        and_(Game.genres.is_not(None), Game.genres != ""),
    )
    scorable = int(
        session.execute(
            select(func.count(Game.appid)).where(scorable_filter)
        ).one()[0]
    )

    due_rows = session.execute(
        select(Game.enrich_state, func.count(Game.appid))
        .where(
            Game.enrich_state.in_(("new", "partial")),
            or_(Game.enrich_next_at.is_(None), Game.enrich_next_at <= now),
        )
        .group_by(Game.enrich_state)
    ).all()
    due = {state: count for state, count in due_rows}

    overdue_blocked = int(
        session.execute(
            select(func.count(Game.appid)).where(
                Game.enrich_state.in_(("blocked", "failed")),
                Game.enrich_next_at.is_not(None),
                Game.enrich_next_at <= now,
            )
        ).one()[0]
    )

    total = sum(states.values())
    coverage = round(scorable / total, 4) if total else 0.0
    return CatalogStats(
        total=total,
        states=states,
        by_type=by_type,
        scorable=scorable,
        scorable_coverage=coverage,
        due=due,
        overdue_blocked=overdue_blocked,
    )


def catalog_page(**kwargs) -> CatalogPage:
    """Тонкая обёртка, чтобы сценарий каталога жил в сервисе (§3.1)."""
    return fetch_catalog_page(**kwargs)


__all__ = [
    "CatalogIngestResult",
    "CatalogStats",
    "IngestResult",
    "backfill_header_images",
    "blocked_until",
    "catalog_page",
    "compute_state",
    "ingest_catalog",
    "ingest_skeleton",
    "is_scorable",
    "next_retry_at",
    "reset_state",
    "set_state",
    "stats",
    "utc_now",
]
