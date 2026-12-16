"""HTTP-эндпоинты фоновых задач.

API-слой только валидирует запрос и маппит результат сервиса в HTTP.
Вся оркестрация — в app.services.jobs и app.services.top.
"""

import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services import jobs
from app.services.library import sync_achievements_task
from app.services.top import refresh_top_task
from app.workers.enrich_worker import run_enrichment_task

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/jobs", tags=["Задачи"])


class TopRefreshRequest(BaseModel):
    region: str = Field(default="ru", min_length=1, max_length=8)


class LibraryAchievementsRequest(BaseModel):
    steam_id: str = Field(..., pattern=r"^\d{1,20}$")
    limit: int = Field(default=50, ge=1, le=500)


class EnrichRequest(BaseModel):
    limit: int = Field(default=500, ge=1, le=10_000)
    priority: int | None = Field(default=None, ge=0, le=2)


@router.post("/top-refresh", status_code=202)
def start_top_refresh(payload: TopRefreshRequest):
    """Ставит обновление топа в очередь. Повторный вызов вернёт тот же job_id."""
    job = jobs.submit(
        "top-refresh",
        payload.region,
        refresh_top_task,
        region=payload.region,
    )
    return {
        "job_id": job.id,
        "kind": job.kind,
        "key": job.key,
        "state": job.state,
    }


@router.post("/library-achievements", status_code=202)
def start_library_achievements(payload: LibraryAchievementsRequest):
    """Ставит в очередь догрузку достижений. Повторный вызов вернёт тот же job_id."""
    job = jobs.submit(
        "library-achievements",
        payload.steam_id,
        sync_achievements_task,
        steam_id=payload.steam_id,
        limit=payload.limit,
    )
    return {
        "job_id": job.id,
        "kind": job.kind,
        "key": job.key,
        "state": job.state,
    }


@router.post("/enrich", status_code=202)
def start_enrich(payload: EnrichRequest):
    """Ставит обогащение каталога в очередь. Повторный вызов вернёт тот же job_id."""
    job = jobs.submit(
        "enrich",
        "global",
        run_enrichment_task,
        limit=payload.limit,
        priority=payload.priority,
    )
    return {
        "job_id": job.id,
        "kind": job.kind,
        "key": job.key,
        "state": job.state,
    }


@router.get("")
def list_jobs(
    kind: str | None = Query(default=None),
    key: str | None = Query(default=None),
):
    items = jobs.list_jobs(kind=kind, key=key)
    return {"jobs": [item.as_dict() for item in items]}


@router.get("/{job_id}")
def get_job(job_id: str):
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return job.as_dict()
