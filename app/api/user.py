import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app.core.steam_user import fetch_user_library
from app.db.models import Game
from app.db.session import get_session
from app.services import jobs
from app.services.library import (
    LibraryError,
    sync_achievements_task,
    sync_fast,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/user", tags=["Пользователь"])
SessionDep = Annotated[Session, Depends(get_session)]

CACHE_TTL_HOURS = 24


def _enrich_missing_tags(appids: list[int], session: Session):
    """Ставит фоновое обогащение игр без тегов (метаданные для ML)."""
    if not appids:
        return

    tagged = set(session.exec(
        select(Game.appid).where(
            Game.appid.in_(appids),
            Game.tags.is_not(None),
            Game.tags != "",
        )
    ).all())

    missing = [appid for appid in appids if appid not in tagged]
    if not missing:
        return

    # Один воркер обогащения на процесс: ключ global, чтобы не дублировать цикл.
    from app.workers.enrich_worker import run_enrichment_once

    jobs.submit("enrich", "global", run_enrichment_once, appids=missing)


def _http_error(exc: LibraryError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


# Модели

class LibraryGame(BaseModel):
    appid: int
    name: str

class LibraryRegisterRequest(BaseModel):
    games: list[LibraryGame] = Field(..., max_length=10000)

class AppidsRequest(BaseModel):
    appids: list[int] = Field(..., max_length=10000)

class LibrarySyncRequest(BaseModel):
    profile_url: str = Field(..., min_length=1, max_length=2048)
    mode: str = Field(default="fast", pattern="^fast$")


# Эндпоинты библиотеки

@router.get("/library")
def get_library(profile_url: str, session: SessionDep):
    result = fetch_user_library(profile_url)
    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])
    
    # Обогащаем игры картинками из БД, если они там есть
    if result.get("games"):
        appids = [g["appid"] for g in result["games"]]
        db_games = session.exec(select(Game).where(Game.appid.in_(appids))).all()
        image_map = {g.appid: g.header_image for g in db_games if g.header_image}
        
        for game in result["games"]:
            game["header_image"] = image_map.get(game["appid"])
             
    return result

@router.post("/register-library")
def register_library(request: LibraryRegisterRequest, session: SessionDep):
    """
    Заносит игры из библиотеки пользователя в таблицу Game (без тегов).
    Идемпотентно: уже существующие игры не дублируются.
    """
    if not request.games:
        return {"added": 0, "already_in_db": 0, "total": 0}

    appids = [g.appid for g in request.games]
    existing = set(session.exec(select(Game.appid).where(Game.appid.in_(appids))).all())

    added = 0
    for g in request.games:
        if g.appid not in existing:
            session.add(Game(appid=g.appid, name=g.name))
            added += 1

    session.commit()
    return {
        "added": added,
        "already_in_db": len(existing),
        "total": len(request.games),
    }

@router.post("/library-tags")
def get_library_tags(request: AppidsRequest, session: SessionDep):
    """
    Возвращает {appid: "tag1, tag2, ..."} для игр, у которых уже есть теги в БД.
    """
    if not request.appids:
        return {}

    rows = session.exec(
        select(Game.appid, Game.tags).where(Game.appid.in_(request.appids))
    ).all()
    return {str(appid): tags for appid, tags in rows if tags}


# Быстрая синхронизация библиотеки

@router.post("/library/sync")
def sync_library(request: LibrarySyncRequest, session: SessionDep):
    """Загружает список игр и плейтайм одним сценарием (Game + UserGame)."""
    try:
        result = sync_fast(session, request.profile_url)
    except LibraryError as exc:
        raise _http_error(exc) from exc

    appids = [game.appid for game in result.games]
    _enrich_missing_tags(appids, session)

    logger.info(
        "Библиотека синхронизирована через API: steam_id=%s total=%s "
        "duration_ms=%s",
        result.steam_id,
        result.total_games,
        result.duration_ms,
    )
    return result.as_dict()


# Совместимость: синхронизация плейтайма

@router.get("/sync-playtime", deprecated=True)
def sync_playtime(profile_url: str, session: SessionDep):
    """Устаревший эндпоинт: вызывает sync_fast и ставит задачу достижений."""
    try:
        result = sync_fast(session, profile_url, max_age_hours=CACHE_TTL_HOURS)
    except LibraryError as exc:
        raise _http_error(exc) from exc

    _enrich_missing_tags([game.appid for game in result.games], session)

    if result.steam_id:
        jobs.submit(
            "library-achievements",
            result.steam_id,
            sync_achievements_task,
            steam_id=result.steam_id,
        )

    return {
        "status": "success",
        "source": result.source,
        "total_games": result.total_games,
    }
