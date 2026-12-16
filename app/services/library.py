"""Сервис библиотеки: быстрый и медленный пути синхронизации.

``sync_fast`` — список игр и плейтайм (один-два запроса Steam и один commit).
``sync_achievements`` — достижения для топ-50 недавно игравших, выполняется
фоновой задачей. Обе операции идемпотентны по ``(steam_id, appid)``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_
from sqlmodel import Session, select

from app.core.steam_api import (
    SteamAuthError,
    SteamError,
    create_http_session,
    fetch_player_achievements,
)
from app.core.steam_user import fetch_owned_games, get_steam_id
from app.db.models import Game, UserGame
from app.db.session import engine

logger = logging.getLogger(__name__)

CHUNK_SIZE = 500
ACHIEVEMENTS_LIMIT = 50
ACHIEVEMENTS_FRESH_DAYS = 7


class LibraryError(Exception):
    """Базовое доменное исключение библиотеки; ``status_code`` — для API."""

    status_code = 400


class InvalidProfileError(LibraryError):
    status_code = 400


class ProfileUnavailableError(LibraryError):
    status_code = 403


class SteamUnavailableError(LibraryError):
    status_code = 502


class SteamCredentialsError(LibraryError):
    """STEAM_API_KEY отклонён Steam: это ошибка конфигурации, не сети."""

    status_code = 503


@dataclass(frozen=True)
class LibraryGameRow:
    appid: int
    name: str
    header_image: str | None
    playtime_forever: int
    playtime_2weeks: int
    rtime_last_played: int
    achievements_unlocked: int
    achievements_total: int

    def as_dict(self) -> dict:
        return {
            "appid": self.appid,
            "name": self.name,
            "header_image": self.header_image,
            "playtime_forever": self.playtime_forever,
            "playtime_2weeks": self.playtime_2weeks,
            "rtime_last_played": self.rtime_last_played,
            "achievements_unlocked": self.achievements_unlocked,
            "achievements_total": self.achievements_total,
        }


@dataclass(frozen=True)
class LibrarySyncResult:
    status: str
    source: str
    steam_id: str
    total_games: int
    added_games: int
    updated_games: int
    added_user_games: int
    updated_user_games: int
    duration_ms: int
    games: list[LibraryGameRow]

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "source": self.source,
            "steam_id": self.steam_id,
            "total_games": self.total_games,
            "added_games": self.added_games,
            "updated_games": self.updated_games,
            "added_user_games": self.added_user_games,
            "updated_user_games": self.updated_user_games,
            "duration_ms": self.duration_ms,
            "games": [game.as_dict() for game in self.games],
        }


@dataclass(frozen=True)
class AchievementsSyncResult:
    steam_id: str
    processed: int
    skipped_fresh: int
    unlocked_games: int
    duration_ms: int

    def as_dict(self) -> dict:
        return {
            "steam_id": self.steam_id,
            "processed": self.processed,
            "skipped_fresh": self.skipped_fresh,
            "unlocked_games": self.unlocked_games,
            "duration_ms": self.duration_ms,
        }


def _utc_now() -> datetime:
    """Текущее время UTC (SQLModel хранит его как naive UTC в SQLite)."""
    return datetime.now(UTC)


def _chunks(items: list[int], size: int = CHUNK_SIZE) -> Iterator[list[int]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _load_games(session: Session, appids: list[int]) -> dict[int, Game]:
    games: dict[int, Game] = {}
    for chunk in _chunks(appids):
        for game in session.exec(select(Game).where(Game.appid.in_(chunk))).all():
            games[game.appid] = game
    return games


def _load_user_games(
    session: Session, steam_id: str, appids: list[int]
) -> dict[int, UserGame]:
    user_games: dict[int, UserGame] = {}
    for chunk in _chunks(appids):
        rows = session.exec(
            select(UserGame).where(
                UserGame.steam_id == steam_id,
                UserGame.appid.in_(chunk),
            )
        ).all()
        for row in rows:
            user_games[row.appid] = row
    return user_games


def _normalize_owned(owned: Iterable[dict]) -> list[dict]:
    """Приводит ответ Steam к плоским полям и убирает дубли appid."""
    normalized: list[dict] = []
    seen: set[int] = set()
    for raw in owned:
        try:
            appid = int(raw["appid"])
        except (KeyError, TypeError, ValueError):
            logger.warning("Пропущена игра без корректного appid: %r", raw)
            continue
        if appid in seen:
            continue
        seen.add(appid)
        normalized.append(
            {
                "appid": appid,
                "name": raw.get("name") or f"Игра {appid}",
                "playtime_forever": int(raw.get("playtime_forever") or 0),
                "playtime_2weeks": int(raw.get("playtime_2weeks") or 0),
                "rtime_last_played": int(raw.get("rtime_last_played") or 0),
            }
        )
    return normalized


def _rows_from_state(
    rows: list[dict],
    games: dict[int, Game],
    user_games: dict[int, UserGame],
) -> list[LibraryGameRow]:
    result: list[LibraryGameRow] = []
    for row in rows:
        game = games[row["appid"]]
        user_game = user_games[row["appid"]]
        result.append(
            LibraryGameRow(
                appid=row["appid"],
                name=game.name,
                header_image=game.header_image,
                playtime_forever=user_game.playtime_forever,
                playtime_2weeks=user_game.playtime_2weeks,
                rtime_last_played=user_game.rtime_last_played,
                achievements_unlocked=user_game.achievements_unlocked,
                achievements_total=user_game.achievements_total,
            )
        )
    return result


def _library_is_fresh(
    session: Session, steam_id: str, max_age_hours: float
) -> bool:
    last_update = session.exec(
        select(UserGame.updated_at)
        .where(UserGame.steam_id == steam_id)
        .order_by(UserGame.updated_at.desc())
        .limit(1)
    ).first()
    if last_update is None:
        return False
    if last_update.tzinfo is None:
        last_update = last_update.replace(tzinfo=UTC)
    return _utc_now() - last_update < timedelta(hours=max_age_hours)


def _result_from_db(
    session: Session,
    steam_id: str,
    started: float,
) -> LibrarySyncResult:
    user_games = session.exec(
        select(UserGame)
        .where(UserGame.steam_id == steam_id)
        .order_by(UserGame.playtime_forever.desc(), UserGame.appid)
    ).all()
    appids = [row.appid for row in user_games]
    games = _load_games(session, appids)

    rows = [
        LibraryGameRow(
            appid=user_game.appid,
            name=games[user_game.appid].name,
            header_image=games[user_game.appid].header_image,
            playtime_forever=user_game.playtime_forever,
            playtime_2weeks=user_game.playtime_2weeks,
            rtime_last_played=user_game.rtime_last_played,
            achievements_unlocked=user_game.achievements_unlocked,
            achievements_total=user_game.achievements_total,
        )
        for user_game in user_games
        if user_game.appid in games
    ]

    return LibrarySyncResult(
        status="success",
        source="db",
        steam_id=steam_id,
        total_games=len(rows),
        added_games=0,
        updated_games=0,
        added_user_games=0,
        updated_user_games=0,
        duration_ms=round((time.perf_counter() - started) * 1000),
        games=rows,
    )


def sync_fast(
    session: Session,
    profile_url: str,
    *,
    max_age_hours: float | None = None,
) -> LibrarySyncResult:
    """Быстрая синхронизация: ResolveVanityURL (при необходимости) + GetOwnedGames.

    Сетевые вызовы выполняются до записи, затем один commit на Game+UserGame.
    ``max_age_hours`` включает кэш: свежие данные отдаются из БД без сети.
    """
    started = time.perf_counter()
    http = create_http_session()
    try:
        steam_id = get_steam_id(profile_url, session=http)
        if not steam_id:
            raise InvalidProfileError("Неверная ссылка на профиль.")

        if max_age_hours is not None and _library_is_fresh(
            session, steam_id, max_age_hours
        ):
            result = _result_from_db(session, steam_id, started)
            logger.info(
                "Библиотека из кэша: steam_id=%s total=%s duration_ms=%s",
                steam_id,
                result.total_games,
                result.duration_ms,
            )
            return result

        try:
            owned = fetch_owned_games(steam_id, session=http)
        except SteamAuthError as exc:
            raise SteamCredentialsError(str(exc)) from exc
        except SteamError as exc:
            raise SteamUnavailableError(str(exc)) from exc

        if not owned:
            raise ProfileUnavailableError("Профиль закрыт или в библиотеке нет игр.")

        rows = _normalize_owned(owned)
        appids = [row["appid"] for row in rows]

        games = _load_games(session, appids)
        user_games = _load_user_games(session, steam_id, appids)

        now = _utc_now()
        added_games = 0
        updated_games = 0
        added_user_games = 0
        updated_user_games = 0

        for row in rows:
            appid = row["appid"]
            game = games.get(appid)
            if game is None:
                game = Game(appid=appid, name=row["name"])
                session.add(game)
                games[appid] = game
                added_games += 1
            else:
                if row["name"] and game.name != row["name"]:
                    game.name = row["name"]
                session.add(game)
                updated_games += 1

            user_game = user_games.get(appid)
            if user_game is None:
                user_game = UserGame(steam_id=steam_id, appid=appid)
                session.add(user_game)
                user_games[appid] = user_game
                added_user_games += 1
            else:
                updated_user_games += 1

            user_game.playtime_forever = row["playtime_forever"]
            user_game.playtime_2weeks = row["playtime_2weeks"]
            user_game.rtime_last_played = row["rtime_last_played"]
            user_game.updated_at = now
            session.add(user_game)

        # Новые Game должны существовать до вставки UserGame (FK).
        session.flush()
        # Строки собираем до commit: иначе expire_on_commit даст N+1 запросов.
        games_out = _rows_from_state(rows, games, user_games)
        session.commit()

        result = LibrarySyncResult(
            status="success",
            source="steam",
            steam_id=steam_id,
            total_games=len(rows),
            added_games=added_games,
            updated_games=updated_games,
            added_user_games=added_user_games,
            updated_user_games=updated_user_games,
            duration_ms=round((time.perf_counter() - started) * 1000),
            games=games_out,
        )
        logger.info(
            "Библиотека синхронизирована: steam_id=%s total=%s games+%s/~%s "
            "user_games+%s/~%s duration_ms=%s",
            steam_id,
            result.total_games,
            added_games,
            updated_games,
            added_user_games,
            updated_user_games,
            result.duration_ms,
        )
        return result
    finally:
        http.close()


def sync_achievements(
    session: Session,
    steam_id: str,
    *,
    limit: int = ACHIEVEMENTS_LIMIT,
    progress=None,
) -> AchievementsSyncResult:
    """Догружает достижения для топ-N игр по свежести игры.

    Сортировка: ``playtime_2weeks`` desc, затем ``rtime_last_played`` desc.
    Записи, обновлённые меньше 7 дней назад, пропускаются. Ошибки Steam не
    прерывают цикл: попытка всё равно отмечается в ``achievements_updated_at``.
    """
    started = time.perf_counter()
    cutoff = _utc_now() - timedelta(days=ACHIEVEMENTS_FRESH_DAYS)

    stale_filter = (
        UserGame.steam_id == steam_id,
        or_(
            UserGame.achievements_updated_at.is_(None),
            UserGame.achievements_updated_at < cutoff,
        ),
    )

    skipped_fresh = len(
        session.exec(
            select(UserGame.id).where(
                UserGame.steam_id == steam_id,
                UserGame.achievements_updated_at.is_not(None),
                UserGame.achievements_updated_at >= cutoff,
            )
        ).all()
    )

    selected = session.exec(
        select(UserGame)
        .where(*stale_filter)
        .order_by(
            UserGame.playtime_2weeks.desc(),
            UserGame.rtime_last_played.desc(),
        )
        .limit(limit)
    ).all()

    total = len(selected)
    if total == 0:
        logger.info(
            "Достижения: нечего обновлять, steam_id=%s skipped_fresh=%s",
            steam_id,
            skipped_fresh,
        )
        if progress is not None:
            progress(total=0, message="Все достижения актуальны")
        return AchievementsSyncResult(
            steam_id=steam_id,
            processed=0,
            skipped_fresh=skipped_fresh,
            unlocked_games=0,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )

    if progress is not None:
        progress(total=total, message="Запрашиваем достижения у Steam")

    # Сеть — вне транзакции записи: сначала собираем результаты, потом один commit.
    fetched: list[tuple[UserGame, int, int]] = []
    unlocked_games = 0
    http = create_http_session()
    try:
        for index, user_game in enumerate(selected, start=1):
            unlocked, achievements_total = fetch_player_achievements(
                steam_id, user_game.appid, session=http
            )
            fetched.append((user_game, unlocked, achievements_total))
            if unlocked > 0:
                unlocked_games += 1
            if progress is not None:
                progress(
                    progress=index,
                    total=total,
                    message=f"Достижения: {index}/{total}",
                )
    finally:
        http.close()

    stamped_at = _utc_now()
    for user_game, unlocked, achievements_total in fetched:
        user_game.achievements_unlocked = unlocked
        user_game.achievements_total = achievements_total
        user_game.achievements_updated_at = stamped_at
        session.add(user_game)
    session.commit()

    result = AchievementsSyncResult(
        steam_id=steam_id,
        processed=len(fetched),
        skipped_fresh=skipped_fresh,
        unlocked_games=unlocked_games,
        duration_ms=round((time.perf_counter() - started) * 1000),
    )
    logger.info(
        "Достижения обновлены: steam_id=%s processed=%s skipped_fresh=%s "
        "duration_ms=%s",
        steam_id,
        result.processed,
        result.skipped_fresh,
        result.duration_ms,
    )
    return result


def sync_achievements_task(
    steam_id: str,
    limit: int = ACHIEVEMENTS_LIMIT,
    progress=None,
) -> dict:
    """Job-обёртка над sync_achievements: своя сессия, свой commit."""
    with Session(engine) as session:
        result = sync_achievements(session, steam_id, limit=limit, progress=progress)

    if progress is not None:
        progress(
            progress=result.processed,
            total=result.processed,
            message=f"Достижения обновлены: {result.processed}",
        )
    return result.as_dict()
