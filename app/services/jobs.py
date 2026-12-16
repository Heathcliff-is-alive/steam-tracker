"""Сервис фоновых задач.

Задачи выполняются в ThreadPoolExecutor внутри процесса uvicorn, состояние
хранится в таблице job. Это позволяет переживать перезагрузку страницы, а
single-flight по (kind, key) не дублирует одну и ту же работу.

Контракт функции задачи:

    def task(progress, **kwargs) -> None:
        progress(total=100)
        progress(progress=50, message="половина")

progress — keyword-only callback, который пишет прогресс в БД.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.db.models import Job
from app.db.session import engine

logger = logging.getLogger(__name__)

ACTIVE_STATES = ("queued", "running")
FINISHED_STATES = ("done", "error", "interrupted")
MAX_WORKERS = 2
MAX_MESSAGE_LENGTH = 500

ProgressCallback = Callable[..., None]

_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="job")
_submit_lock = threading.Lock()


@dataclass(frozen=True)
class JobInfo:
    id: str
    kind: str
    key: str
    state: str
    progress: int
    total: int
    message: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, job: Job) -> JobInfo:
        return cls(
            id=job.id,
            kind=job.kind,
            key=job.key,
            state=job.state,
            progress=job.progress,
            total=job.total,
            message=job.message,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "key": self.key,
            "state": self.state,
            "progress": self.progress,
            "total": self.total,
            "message": self.message,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


def submit(kind: str, key: str, fn: Callable[..., object], **kwargs) -> JobInfo:
    """Ставит задачу в очередь. Если активная задача с тем же (kind, key) уже
    есть — возвращает её вместо создания новой."""
    with _submit_lock, Session(engine) as session:
        active = session.exec(
            select(Job)
            .where(
                Job.kind == kind,
                Job.key == key,
                Job.state.in_(ACTIVE_STATES),
            )
            .order_by(Job.created_at.desc())
        ).first()
        if active is not None:
            logger.info(
                "Задача уже выполняется: kind=%s key=%s job_id=%s state=%s",
                kind,
                key,
                active.id,
                active.state,
            )
            return JobInfo.from_row(active)

        job = Job(id=uuid.uuid4().hex, kind=kind, key=key, state="queued")
        session.add(job)
        session.commit()
        session.refresh(job)
        info = JobInfo.from_row(job)

    try:
        _executor.submit(_run_job, info.id, fn, kwargs)
    except RuntimeError as exc:
        logger.exception("Не удалось поставить задачу в очередь: job_id=%s", info.id)
        _update_job(
            info.id,
            state="error",
            message=f"Очередь задач недоступна: {exc}",
        )
        raise

    logger.info("Задача поставлена: kind=%s key=%s job_id=%s", kind, key, info.id)
    return info


def get(job_id: str) -> JobInfo | None:
    with Session(engine) as session:
        job = session.get(Job, job_id)
        return JobInfo.from_row(job) if job is not None else None


def latest(kind: str, key: str) -> JobInfo | None:
    with Session(engine) as session:
        job = session.exec(
            select(Job)
            .where(Job.kind == kind, Job.key == key)
            .order_by(Job.created_at.desc())
        ).first()
        return JobInfo.from_row(job) if job is not None else None


def list_jobs(
    kind: str | None = None,
    key: str | None = None,
    limit: int = 20,
) -> list[JobInfo]:
    stmt = select(Job)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    if key:
        stmt = stmt.where(Job.key == key)
    stmt = stmt.order_by(Job.created_at.desc()).limit(limit)

    with Session(engine) as session:
        return [JobInfo.from_row(job) for job in session.exec(stmt).all()]


def mark_interrupted() -> int:
    """Помечает задачи, оставшиеся активными после рестарта, как interrupted."""
    with Session(engine) as session:
        jobs = session.exec(
            select(Job).where(Job.state.in_(ACTIVE_STATES))
        ).all()
        if not jobs:
            return 0

        now = datetime.now(UTC)
        for job in jobs:
            job.state = "interrupted"
            job.message = job.message or "Прервано перезапуском сервера"
            job.updated_at = now
            session.add(job)
        session.commit()

    logger.warning("Незавершённые задачи помечены interrupted: %s", len(jobs))
    return len(jobs)


def _run_job(job_id: str, fn: Callable[..., object], kwargs: dict) -> None:
    _update_job(job_id, state="running")
    reporter = _make_reporter(job_id)
    try:
        fn(progress=reporter, **kwargs)
    except Exception as exc:
        logger.exception("Задача завершилась ошибкой: job_id=%s", job_id)
        _update_job(job_id, state="error", message=_error_message(exc))
        return

    _update_job(job_id, state="done")
    logger.info("Задача завершена: job_id=%s", job_id)


def _make_reporter(job_id: str) -> ProgressCallback:
    def report(
        *,
        progress: int | None = None,
        total: int | None = None,
        message: str | None = None,
    ) -> None:
        _update_job(job_id, progress=progress, total=total, message=message)

    return report


def _update_job(
    job_id: str,
    *,
    state: str | None = None,
    progress: int | None = None,
    total: int | None = None,
    message: str | None = None,
) -> None:
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None:
            logger.warning("Задача не найдена при обновлении: job_id=%s", job_id)
            return

        if state is not None:
            job.state = state
        if progress is not None:
            job.progress = max(0, int(progress))
        if total is not None:
            job.total = max(0, int(total))
        if message is not None:
            job.message = message
        job.updated_at = datetime.now(UTC)

        session.add(job)
        session.commit()


def _error_message(exc: Exception) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    return message[:MAX_MESSAGE_LENGTH]
