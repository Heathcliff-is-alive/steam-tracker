import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
import requests
from sqlmodel import Session, SQLModel, delete

TEST_APPIDS = [9_900_001, 9_900_002, 9_900_003, 9_900_004]


def _session() -> Session:
    from app.db.session import engine

    return Session(engine)


@pytest.fixture()
def catalog_db(monkeypatch, temp_database):
    """Временная БД со схемой обогащения, без тестовых игр."""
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
            session.exec(delete(GameTag).where(GameTag.appid.in_(TEST_APPIDS)))
            session.exec(delete(Game).where(Game.appid.in_(TEST_APPIDS)))
            session.exec(delete(Job).where(Job.kind == "enrich"))
            session.commit()

    cleanup()
    yield
    cleanup()


def _add_game(**overrides):
    from app.db.models import Game

    values = {
        "appid": TEST_APPIDS[0],
        "name": "Test Game",
        "enrich_state": "new",
        "enrich_attempts": 0,
    }
    values.update(overrides)
    with _session() as session:
        session.add(Game(**values))
        session.commit()


def _get_game(appid: int):
    from app.db.models import Game

    with _session() as session:
        return session.get(Game, appid)


def test_migration_adds_enrich_columns_and_indexes(catalog_db):
    from app.config import settings

    db_path = settings.DATABASE_URL.replace("sqlite:///", "")
    conn = sqlite3.connect(db_path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(game)")}
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(game)")}
        gametag_indexes = {
            row[1] for row in conn.execute("PRAGMA index_list(gametag)")
        }
        versions = [row[0] for row in conn.execute("SELECT version FROM schema_version")]
    finally:
        conn.close()

    expected = {
        "enrich_state",
        "enrich_attempts",
        "enrich_next_at",
        "enrich_error",
        "enriched_at",
        "app_type",
    }
    assert expected <= columns
    assert "ix_game_enrich" in indexes
    assert "ix_gametag_tag" in gametag_indexes
    assert 4 in versions


def test_backfill_fills_image_and_state(catalog_db):
    from app.db.migrate import run_migrations

    _add_game(appid=TEST_APPIDS[0], tags="Action, Indie", header_image=None)

    run_migrations()

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "complete"
    assert game.header_image.endswith(f"/{TEST_APPIDS[0]}/header.jpg")


def test_rerun_migration_does_not_reset_blocked(catalog_db):
    from app.db.migrate import run_migrations
    from app.services import catalog

    now = catalog.utc_now()
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="blocked",
        enrich_attempts=2,
        enrich_next_at=now + timedelta(days=30),
        enrich_error="age_gate",
        enriched_at=now,
        genres="Action",
    )

    run_migrations()

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "blocked"
    assert game.enrich_attempts == 2
    assert game.enrich_error == "age_gate"
    assert game.enrich_next_at is not None


def test_selector_skips_blocked_and_future_partial(catalog_db):
    from app.services import catalog
    from app.workers.enrich_worker import select_due_games

    now = catalog.utc_now()
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="blocked",
        enrich_next_at=now + timedelta(days=30),
    )
    _add_game(
        appid=TEST_APPIDS[1],
        enrich_state="partial",
        enrich_next_at=now + timedelta(hours=1),
    )
    _add_game(
        appid=TEST_APPIDS[2],
        enrich_state="partial",
        enrich_next_at=now - timedelta(minutes=1),
    )
    _add_game(appid=TEST_APPIDS[3], enrich_state="new", enrich_next_at=None)

    with _session() as session:
        selected = select_due_games(
            session, limit=20_000, appids=TEST_APPIDS
        )

    selected_ids = {game.appid for game in selected}
    assert TEST_APPIDS[2] in selected_ids
    assert TEST_APPIDS[3] in selected_ids
    assert TEST_APPIDS[0] not in selected_ids
    assert TEST_APPIDS[1] not in selected_ids


def test_backoff_grows_and_failed_is_terminal(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid, data=None, error="network", reviews=None
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="partial",
        enrich_attempts=0,
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    expected_hours = (1, 6, 24)
    for attempt, hours in enumerate(expected_hours, start=1):
        now = catalog.utc_now()
        result = enrich_worker.update_game_data(
            appids=[TEST_APPIDS[0]], limit=10
        )
        assert result.processed == 1
        game = _get_game(TEST_APPIDS[0])
        assert game.enrich_state == "partial"
        assert game.enrich_attempts == attempt
        assert game.enrich_next_at is not None
        assert (
            now + timedelta(hours=hours) - timedelta(minutes=5)
            <= game.enrich_next_at
            <= now + timedelta(hours=hours, minutes=5)
        )

        # Сразу повторный прогон не должен выбирать игру (next_at в будущем).
        second = enrich_worker.update_game_data(
            appids=[TEST_APPIDS[0]], limit=10
        )
        assert second.selected == 0
        assert _get_game(TEST_APPIDS[0]).enrich_attempts == attempt

        with _session() as session:
            row = session.get(enrich_worker.Game, TEST_APPIDS[0])
            row.enrich_next_at = catalog.utc_now() - timedelta(minutes=1)
            session.add(row)
            session.commit()

    result = enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)
    assert result.failed == 1
    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "failed"
    assert game.enrich_attempts == 4
    assert game.enrich_next_at is None
    assert game.enrich_error == "network"


def test_http_429_does_not_burn_attempt(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid, data=None, error="http_429", reviews=None
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="partial",
        enrich_attempts=2,
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "partial"
    assert game.enrich_attempts == 2
    assert game.enrich_next_at is not None
    assert game.enrich_error == "http_429"


def test_age_gate_blocks_for_90_days(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid, data=None, error="age_gate", reviews=None
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="new",
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    now = catalog.utc_now()
    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "blocked"
    assert game.enrich_error == "age_gate"
    assert now + timedelta(days=89) <= game.enrich_next_at <= now + timedelta(days=91)


def test_tag_page_age_gate_with_genres_is_complete(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid,
            data={"name": "Mature", "genres": "Action", "tags": None},
            error="age_gate",
            reviews=None,
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="new",
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "complete"
    assert game.enrich_attempts == 0
    assert game.enrich_next_at is None
    assert game.enriched_at is not None


def test_tag_page_not_found_with_genres_is_complete(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid,
            data={"name": "No tags", "genres": "RPG", "tags": None},
            error="not_found",
            reviews=None,
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="new",
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "complete"
    assert game.enrich_error is None


def test_not_found_blocks_for_30_days(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid, data=None, error="not_found", reviews=None
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="new",
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    now = catalog.utc_now()
    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "blocked"
    assert game.enrich_error == "not_found"
    assert now + timedelta(days=29) <= game.enrich_next_at <= now + timedelta(days=31)


def test_success_marks_complete_and_resets_attempts(catalog_db, monkeypatch):
    from app.services import catalog
    from app.workers import enrich_worker

    def fake_fetch(appid, need_reviews):
        return enrich_worker.FetchResult(
            appid=appid,
            data={
                "name": "Enriched",
                "tags": "Action, Indie",
                "genres": "Action",
                "app_type": "game",
            },
            error=None,
            reviews=None,
        )

    monkeypatch.setattr(enrich_worker, "_fetch_one", fake_fetch)
    _add_game(
        appid=TEST_APPIDS[0],
        enrich_state="partial",
        enrich_attempts=3,
        enrich_next_at=catalog.utc_now() - timedelta(minutes=1),
    )

    enrich_worker.update_game_data(appids=[TEST_APPIDS[0]], limit=10)

    game = _get_game(TEST_APPIDS[0])
    assert game.enrich_state == "complete"
    assert game.enrich_attempts == 0
    assert game.enrich_next_at is None
    assert game.enrich_error is None
    assert game.tags == "Action, Indie"
    assert game.app_type == "game"


def test_empty_queue_does_not_touch_network(catalog_db, monkeypatch):
    from app.workers import enrich_worker

    def no_selection(*args, **kwargs):
        return []

    def forbidden_fetch(*args, **kwargs):
        raise AssertionError("Сеть не должна вызываться на пустой очереди")

    monkeypatch.setattr(enrich_worker, "count_due_games", lambda *a, **k: 0)
    monkeypatch.setattr(enrich_worker, "select_due_games", no_selection)
    monkeypatch.setattr(enrich_worker, "_fetch_one", forbidden_fetch)

    result = enrich_worker.update_game_data(limit=10)
    assert result.selected == 0
    assert result.processed == 0


def test_reviews_return_none_instead_of_sentinel():
    from app.core.steam_api import fetch_app_reviews

    class EmptyResponse:
        status_code = 200

        def json(self):
            return {"response": {}}

    class FakeSession:
        def get(self, *args, **kwargs):
            return EmptyResponse()

    assert fetch_app_reviews(1, session=FakeSession()) is None

    class BrokenSession:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("boom")

    assert fetch_app_reviews(1, session=BrokenSession()) is None
