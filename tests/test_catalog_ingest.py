import time
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, delete, select

TEST_APPIDS = [9_910_001, 9_910_002, 9_910_003, 9_910_004]
CATALOG_RANGE = (9_910_000, 9_920_000)


def _session() -> Session:
    from app.db.session import engine

    return Session(engine)


@pytest.fixture()
def catalog_db(monkeypatch, temp_database):
    import app.db.models  # noqa: F401 - регистрирует таблицы
    from app.config import settings
    from app.db.migrate import run_migrations
    from app.db.models import Game, GameTag, Job
    from app.db.session import engine

    db_file = settings.DATABASE_URL.replace("sqlite:///", "")
    real_db = Path(__file__).resolve().parents[1] / "data" / "steam_prices.db"
    assert Path(db_file).resolve() != real_db.resolve(), (
        "Тесты обязаны использовать временную БД из tests/conftest.py"
    )

    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr("app.db.migrate._backup_database", lambda path: None)
    run_migrations()

    def cleanup():
        with Session(engine) as session:
            session.exec(
                delete(GameTag).where(
                    GameTag.appid >= CATALOG_RANGE[0],
                    GameTag.appid < CATALOG_RANGE[1],
                )
            )
            session.exec(
                delete(Game).where(
                    Game.appid >= CATALOG_RANGE[0],
                    Game.appid < CATALOG_RANGE[1],
                )
            )
            session.exec(delete(Job).where(Job.kind == "enrich"))
            session.commit()

    cleanup()
    yield
    cleanup()


def _row(appid: int, name: str | None = None, **overrides) -> dict:
    row = {
        "appid": appid,
        "name": name or f"Catalog Game {appid}",
        "header_image": None,
        "release_year": 2020,
        "review_score_desc": "Very Positive",
        "total_positive": 100,
        "total_negative": 10,
    }
    row.update(overrides)
    return row


def _count(appids: list[int]) -> int:
    from app.db.models import Game

    with _session() as session:
        return len(
            session.exec(select(Game).where(Game.appid.in_(appids))).all()
        )


def test_ingest_skeleton_is_idempotent(catalog_db):
    from app.services import catalog

    rows = [_row(appid) for appid in TEST_APPIDS[:3]]

    with _session() as session:
        first = catalog.ingest_skeleton(session, rows)
    with _session() as session:
        second = catalog.ingest_skeleton(session, rows)

    assert first.added == 3
    assert second.added == 0
    assert first.total == second.total
    assert _count(TEST_APPIDS[:3]) == 3


def test_ingest_does_not_overwrite_complete(catalog_db):
    from app.db.models import Game
    from app.services import catalog

    with _session() as session:
        session.add(
            Game(
                appid=TEST_APPIDS[0],
                name="Original Name",
                tags="Action",
                header_image="https://example.com/header.jpg",
                enrich_state="complete",
            )
        )
        session.commit()

    with _session() as session:
        result = catalog.ingest_skeleton(
            session, [_row(TEST_APPIDS[0], "Changed Name")]
        )

    with _session() as session:
        game = session.get(Game, TEST_APPIDS[0])

    assert result.skipped_complete == 1
    assert result.added == 0
    assert game.name == "Original Name"
    assert game.enrich_state == "complete"


def test_stats_reports_states_and_coverage(catalog_db):
    from app.db.models import Game
    from app.services import catalog

    with _session() as session:
        session.add(
            Game(
                appid=TEST_APPIDS[0],
                name="Complete",
                tags="Action",
                enrich_state="complete",
            )
        )
        session.add(
            Game(
                appid=TEST_APPIDS[1],
                name="Partial",
                developers="Studio",
                enrich_state="partial",
            )
        )
        session.add(
            Game(appid=TEST_APPIDS[2], name="New", enrich_state="new")
        )
        session.add(
            Game(
                appid=TEST_APPIDS[3],
                name="Blocked",
                genres="RPG",
                enrich_state="blocked",
                enrich_error="not_found",
            )
        )
        session.commit()

    with _session() as session:
        result = catalog.stats(session)

    assert result.total >= 4
    assert result.states.get("complete", 0) >= 1
    assert result.states.get("partial", 0) >= 1
    assert result.states.get("blocked", 0) >= 1
    assert result.scorable >= 2
    assert 0.0 <= result.scorable_coverage <= 1.0
    assert result.overdue_blocked == 0
    assert "unknown" in result.by_type


def test_ingest_catalog_uses_multiple_sources(catalog_db, monkeypatch):
    from app.core.steam_api import CatalogPage
    from app.services import catalog

    with _session() as session:
        before = catalog.stats(session).total

    target = before + 150
    counter = {"requests": 0}

    def fake_page(region, start, count, sort_by, genre, session):
        counter["requests"] += 1
        base = 9_910_000 + counter["requests"] * 100
        rows = [
            _row(base + index, f"Catalog {base + index}")
            for index in range(count)
        ]
        return CatalogPage(
            rows=rows, total_count=10_000, start=start, error=None
        )

    monkeypatch.setattr(catalog, "fetch_catalog_page", fake_page)

    with _session() as session:
        result = catalog.ingest_catalog(
            session, target=target, max_requests=10
        )

    assert result.requests >= 2
    assert result.pages >= 2
    assert result.added >= 150
    assert result.total >= target
    assert result.errors == {}


def test_backfill_images_and_reset_state(catalog_db):
    from app.db.models import Game
    from app.services import catalog

    with _session() as session:
        session.add(
            Game(
                appid=TEST_APPIDS[0],
                name="Backfill",
                tags="Action",
                header_image="",
                enrich_state="blocked",
                enrich_attempts=4,
            )
        )
        session.commit()

    with _session() as session:
        filled = catalog.backfill_header_images(session)
    assert filled >= 1

    with _session() as session:
        reset = catalog.reset_state(session)
    assert reset >= 1

    with _session() as session:
        game = session.get(Game, TEST_APPIDS[0])

    assert game.header_image.endswith(f"/{TEST_APPIDS[0]}/header.jpg")
    assert game.enrich_state == "complete"
    assert game.enrich_attempts == 0
    assert game.enrich_next_at is None
    assert game.enrich_error is None


def test_catalog_stats_api_and_enrich_job(catalog_db, monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.jobs as jobs_api
    from app.main import app
    from app.services import jobs

    def fake_task(limit, priority, progress=None):
        if progress is not None:
            progress(total=1, progress=1, message="ok")
        return {"selected": 0, "processed": 0}

    monkeypatch.setattr(jobs_api, "run_enrichment_task", fake_task)
    client = TestClient(app)

    stats = client.get("/api/catalog/stats")
    assert stats.status_code == 200
    body = stats.json()
    assert "total" in body
    assert "scorable_coverage" in body
    assert "by_type" in body

    started = client.post(
        "/api/jobs/enrich", json={"limit": 10, "priority": 0}
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]

    deadline = time.time() + 5
    info = None
    while time.time() < deadline:
        info = jobs.get(job_id)
        if info is not None and info.state in ("done", "error", "interrupted"):
            break
        time.sleep(0.02)

    assert info is not None
    assert info.state == "done"
