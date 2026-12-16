import threading
import time

import pytest


def _wait_state(job_id: str, states: set[str], timeout: float = 10.0):
    from app.services import jobs

    deadline = time.time() + timeout
    while time.time() < deadline:
        info = jobs.get(job_id)
        if info is not None and info.state in states:
            return info
        time.sleep(0.02)

    info = jobs.get(job_id)
    pytest.fail(f"Задача не перешла в {states}: {info}")


@pytest.fixture()
def jobs_db(monkeypatch):
    """Схема job на временной БД (бэкап отключён — БД и так копия)."""
    from sqlalchemy import delete
    from sqlmodel import Session, SQLModel

    import app.db.models  # noqa: F401 - регистрирует таблицы в metadata
    from app.db.migrate import run_migrations
    from app.db.models import Job
    from app.db.session import engine

    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr("app.db.migrate._backup_database", lambda path: None)
    run_migrations()

    with Session(engine) as session:
        session.exec(delete(Job))
        session.commit()

    yield

    with Session(engine) as session:
        session.exec(delete(Job))
        session.commit()


def test_single_flight_returns_same_job(jobs_db):
    from app.services import jobs

    release = threading.Event()

    def task(progress):
        progress(progress=1, total=2)
        release.wait(10)
        progress(progress=2, total=2)

    first = jobs.submit("test", "single", task)
    second = jobs.submit("test", "single", task)
    assert first.id == second.id

    release.set()
    info = _wait_state(first.id, {"done", "error", "interrupted"})
    assert info.state == "done"
    assert info.progress == 2
    assert info.total == 2


def test_error_state_has_message(jobs_db):
    from app.services import jobs

    def task(progress):
        progress(progress=1, total=5)
        raise ValueError("boom")

    job = jobs.submit("test", "error", task)
    info = _wait_state(job.id, {"error"})
    assert info.state == "error"
    assert "boom" in (info.message or "")


def test_mark_interrupted_on_startup(jobs_db):
    from sqlmodel import Session

    from app.db.models import Job
    from app.db.session import engine
    from app.services import jobs

    with Session(engine) as session:
        session.add(
            Job(
                id="running-job",
                kind="test",
                key="interrupt",
                state="running",
                progress=3,
                total=10,
            )
        )
        session.commit()

    assert jobs.mark_interrupted() >= 1

    info = jobs.get("running-job")
    assert info is not None
    assert info.state == "interrupted"
    assert info.message


def test_api_single_flight(jobs_db, monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.jobs as jobs_api
    from app.main import app

    release = threading.Event()

    def slow_task(progress, region):
        progress(progress=0, total=1)
        release.wait(10)
        progress(progress=1, total=1)

    monkeypatch.setattr(jobs_api, "refresh_top_task", slow_task)
    client = TestClient(app)

    try:
        first = client.post("/api/jobs/top-refresh", json={"region": "xx"})
        second = client.post("/api/jobs/top-refresh", json={"region": "xx"})
        assert first.status_code == 202
        assert second.status_code == 202
        assert first.json()["job_id"] == second.json()["job_id"]
    finally:
        release.set()

    info = _wait_state(first.json()["job_id"], {"done"})
    assert info.state == "done"


def test_job_api_reports_error_without_network(jobs_db):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    response = client.post("/api/jobs/top-refresh", json={"region": "zz"})
    assert response.status_code == 202
    job_id = response.json()["job_id"]

    # Сеть в тестах запрещена: задача обязана завершиться ошибкой с сообщением.
    info = _wait_state(job_id, {"error", "done"}, timeout=15)
    assert info.state == "error"
    assert info.message

    detail = client.get(f"/api/jobs/{job_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["id"] == job_id
    assert set(body) == {
        "id",
        "kind",
        "key",
        "state",
        "progress",
        "total",
        "message",
        "created_at",
        "updated_at",
    }


def _route_paths(routes) -> set[str]:
    paths: set[str] = set()
    for route in routes:
        path = getattr(route, "path", None)
        if path:
            paths.add(path)
        original = getattr(route, "original_router", None)
        if original is not None:
            paths |= _route_paths(original.routes)
    return paths


def test_jobs_router_and_sync_refresh_are_registered():
    from app.main import app

    paths = _route_paths(app.routes)
    assert "/api/jobs/top-refresh" in paths
    assert "/api/jobs/{job_id}" in paths
    assert "/api/prices/top/{region}/refresh" in paths


def test_enrich_loop_starts_once(monkeypatch):
    from app.workers import enrich_worker

    monkeypatch.setattr(enrich_worker, "_enrich_loop_started", False)
    started_threads = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            started_threads.append(name)

        def start(self):
            pass

    monkeypatch.setattr(enrich_worker.threading, "Thread", FakeThread)

    assert enrich_worker.start_enrichment_loop(interval=999) is True
    assert enrich_worker.start_enrichment_loop(interval=999) is False
    assert started_threads == ["enrich-loop"]
