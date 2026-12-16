import sqlite3
import time
from pathlib import Path

import pytest
from sqlmodel import Session, SQLModel, delete, select

TEST_STEAM_ID = "76561198000000001"
PROFILE_URL = f"https://steamcommunity.com/profiles/{TEST_STEAM_ID}"
TEST_APPIDS = [990000001, 990000002]


def _session() -> Session:
    """Сессия после того, как conftest подменил DATABASE_URL на временную БД."""
    from app.db.session import engine

    return Session(engine)


def _owned(playtimes: dict[int, int] | None = None) -> list[dict]:
    playtimes = playtimes or {}
    return [
        {
            "appid": appid,
            "name": f"Test Game {appid}",
            "playtime_forever": playtimes.get(appid, 120),
            "playtime_2weeks": 60 if appid == TEST_APPIDS[0] else 0,
            "rtime_last_played": 1700000000 + index,
        }
        for index, appid in enumerate(TEST_APPIDS)
    ]


@pytest.fixture()
def library_db(monkeypatch, temp_database):
    """Временная БД со схемой библиотеки, без тестового пользователя."""
    import app.db.models  # noqa: F401 - регистрирует таблицы в metadata
    from app.config import settings
    from app.db.migrate import run_migrations
    from app.db.models import Game, Job, UserGame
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
                delete(UserGame).where(UserGame.steam_id == TEST_STEAM_ID)
            )
            session.exec(delete(Game).where(Game.appid.in_(TEST_APPIDS)))
            session.exec(
                delete(Job).where(
                    Job.kind == "library-achievements",
                    Job.key == TEST_STEAM_ID,
                )
            )
            session.commit()

    cleanup()
    yield
    cleanup()


def _latest_job_id() -> str:
    from app.services import jobs

    info = jobs.latest("library-achievements", TEST_STEAM_ID)
    assert info is not None
    return info.id


def _wait_job(job_id: str, timeout: float = 10.0):
    from app.services import jobs

    deadline = time.time() + timeout
    while time.time() < deadline:
        info = jobs.get(job_id)
        if info is not None and info.state in ("done", "error", "interrupted"):
            return info
        time.sleep(0.02)
    pytest.fail("Задача достижений не завершилась")


def test_migration_adds_achievements_column(library_db):
    from app.config import settings

    db_path = settings.DATABASE_URL.replace("sqlite:///", "")
    conn = sqlite3.connect(db_path)
    try:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(usergame)")
        }
    finally:
        conn.close()

    assert "achievements_updated_at" in columns


def test_sync_fast_is_idempotent_and_keeps_no_duplicates(library_db, monkeypatch):
    from app.services import library

    owned = _owned()
    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )
    monkeypatch.setattr(
        library, "fetch_owned_games", lambda steam_id, session=None: owned
    )

    with _session() as session:
        first = library.sync_fast(session, PROFILE_URL)
        assert first.status == "success"
        assert first.source == "steam"
        assert first.total_games == 2
        assert first.added_games == 2
        assert first.updated_games == 0
        assert first.added_user_games == 2
        assert first.updated_user_games == 0
        assert {game.appid for game in first.games} == set(TEST_APPIDS)

        second = library.sync_fast(session, PROFILE_URL)
        assert second.added_games == 0
        assert second.updated_games == 2
        assert second.added_user_games == 0
        assert second.updated_user_games == 2

        rows = session.exec(
            select(library.UserGame).where(
                library.UserGame.steam_id == TEST_STEAM_ID
            )
        ).all()

    assert len(rows) == 2
    assert len({row.appid for row in rows}) == 2


def test_sync_fast_updates_playtime(library_db, monkeypatch):
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )
    monkeypatch.setattr(
        library, "fetch_owned_games", lambda steam_id, session=None: _owned()
    )

    with _session() as session:
        library.sync_fast(session, PROFILE_URL)

    monkeypatch.setattr(
        library,
        "fetch_owned_games",
        lambda steam_id, session=None: _owned({TEST_APPIDS[0]: 999}),
    )

    with _session() as session:
        result = library.sync_fast(session, PROFILE_URL)
        row = session.exec(
            select(library.UserGame).where(
                library.UserGame.steam_id == TEST_STEAM_ID,
                library.UserGame.appid == TEST_APPIDS[0],
            )
        ).one()

    assert row.playtime_forever == 999
    assert any(game.playtime_forever == 999 for game in result.games)


def test_sync_fast_invalid_profile(library_db, monkeypatch):
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: None
    )

    with _session() as session, pytest.raises(library.InvalidProfileError):
        library.sync_fast(session, "https://example.com/nope")


def test_achievements_updates_timestamp_and_skips_fresh(library_db, monkeypatch):
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )
    monkeypatch.setattr(
        library, "fetch_owned_games", lambda steam_id, session=None: _owned()
    )

    calls: list[int] = []

    def fake_achievements(steam_id, appid, session=None):
        calls.append(appid)
        return 7, 12

    monkeypatch.setattr(library, "fetch_player_achievements", fake_achievements)

    with _session() as session:
        library.sync_fast(session, PROFILE_URL)

        first = library.sync_achievements(session, TEST_STEAM_ID)
        assert first.processed == 2
        assert first.skipped_fresh == 0
        assert len(calls) == 2

        rows = session.exec(
            select(library.UserGame).where(
                library.UserGame.steam_id == TEST_STEAM_ID
            )
        ).all()
        assert all(row.achievements_updated_at is not None for row in rows)
        assert all(row.achievements_unlocked == 7 for row in rows)
        assert all(row.achievements_total == 12 for row in rows)

        second = library.sync_achievements(session, TEST_STEAM_ID)

    assert second.processed == 0
    assert second.skipped_fresh == 2
    assert len(calls) == 2


def test_achievements_keeps_going_on_api_error(library_db, monkeypatch):
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )
    monkeypatch.setattr(
        library, "fetch_owned_games", lambda steam_id, session=None: _owned()
    )

    def failing_achievements(steam_id, appid, session=None):
        return 0, 0

    monkeypatch.setattr(
        library, "fetch_player_achievements", failing_achievements
    )

    with _session() as session:
        library.sync_fast(session, PROFILE_URL)
        result = library.sync_achievements(session, TEST_STEAM_ID)

        rows = session.exec(
            select(library.UserGame).where(
                library.UserGame.steam_id == TEST_STEAM_ID
            )
        ).all()

    assert result.processed == 2
    assert result.unlocked_games == 0
    assert all(row.achievements_updated_at is not None for row in rows)


def test_library_sync_api_returns_games_and_queues_achievements(
    library_db, monkeypatch
):
    from fastapi.testclient import TestClient

    import app.api.jobs as jobs_api
    import app.api.user as user_api
    from app.main import app
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )
    monkeypatch.setattr(
        library, "fetch_owned_games", lambda steam_id, session=None: _owned()
    )
    monkeypatch.setattr(user_api, "_enrich_missing_tags", lambda appids, session: None)

    task_calls: list[dict] = []

    def fake_task(steam_id, limit=50, progress=None):
        task_calls.append({"steam_id": steam_id, "limit": limit})
        if progress is not None:
            progress(total=1, message="ok")
        return {"steam_id": steam_id, "processed": 1}

    monkeypatch.setattr(jobs_api, "sync_achievements_task", fake_task)
    client = TestClient(app)

    response = client.post(
        "/api/user/library/sync",
        json={"profile_url": PROFILE_URL, "mode": "fast"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["steam_id"] == TEST_STEAM_ID
    assert body["total_games"] == 2
    assert len(body["games"]) == 2

    started = client.post(
        "/api/jobs/library-achievements", json={"steam_id": TEST_STEAM_ID}
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]

    info = _wait_job(job_id)
    assert info.state == "done"
    assert task_calls == [{"steam_id": TEST_STEAM_ID, "limit": 50}]


def test_library_sync_api_invalid_profile_returns_400(library_db, monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.user as user_api
    from app.main import app
    from app.services import library as library_service

    monkeypatch.setattr(user_api, "_enrich_missing_tags", lambda appids, session: None)
    monkeypatch.setattr(
        library_service, "get_steam_id", lambda profile_url, session=None: None
    )
    client = TestClient(app)

    response = client.post(
        "/api/user/library/sync",
        json={"profile_url": "https://steamcommunity.com/id/nobody-here"},
    )
    assert response.status_code == 400


def test_sync_playtime_deprecated_uses_cache_and_queues_job(
    library_db, monkeypatch
):
    from fastapi.testclient import TestClient

    import app.api.user as user_api
    from app.main import app
    from app.services import library

    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )

    fetch_calls: list[str] = []

    def fake_owned(steam_id, session=None):
        fetch_calls.append(steam_id)
        return _owned()

    monkeypatch.setattr(library, "fetch_owned_games", fake_owned)
    monkeypatch.setattr(user_api, "_enrich_missing_tags", lambda appids, session: None)

    task_calls: list[str] = []

    def fake_task(steam_id, limit=50, progress=None):
        task_calls.append(steam_id)
        return {"steam_id": steam_id, "processed": 0}

    monkeypatch.setattr(user_api, "sync_achievements_task", fake_task)
    client = TestClient(app)

    first = client.get(
        "/api/user/sync-playtime", params={"profile_url": PROFILE_URL}
    )
    assert first.status_code == 200
    assert first.json()["source"] == "steam"

    # Дожидаемся первой задачи, иначе второй submit схлопнется single-flight'ом.
    _wait_job(_latest_job_id(), timeout=5)

    second = client.get(
        "/api/user/sync-playtime", params={"profile_url": PROFILE_URL}
    )
    assert second.status_code == 200
    assert second.json()["source"] == "db"

    assert fetch_calls == [TEST_STEAM_ID]

    _wait_job(_latest_job_id(), timeout=5)
    assert task_calls == [TEST_STEAM_ID, TEST_STEAM_ID]


def test_fetch_owned_games_401_raises_auth_error(monkeypatch):
    from app.core import steam_user
    from app.core.steam_api import SteamAuthError

    class FakeResponse:
        status_code = 401
        text = "<html>Unauthorized: verify your key=</html>"

    class FakeHTTP:
        def get(self, url, timeout=None):
            return FakeResponse()

    monkeypatch.setattr(steam_user, "webapi_wait", lambda: None)

    with pytest.raises(SteamAuthError) as excinfo:
        steam_user.fetch_owned_games(TEST_STEAM_ID, session=FakeHTTP())

    assert "STEAM_API_KEY" in str(excinfo.value)


def test_library_sync_api_invalid_key_returns_actionable_503(
    library_db, monkeypatch
):
    from fastapi.testclient import TestClient

    import app.api.user as user_api
    from app.core.steam_api import SteamAuthError
    from app.main import app
    from app.services import library

    monkeypatch.setattr(user_api, "_enrich_missing_tags", lambda appids, session: None)
    monkeypatch.setattr(
        library, "get_steam_id", lambda profile_url, session=None: TEST_STEAM_ID
    )

    def fake_owned(steam_id, session=None):
        raise SteamAuthError(
            "Steam отклонил ключ API (HTTP 401). Обновите STEAM_API_KEY в .env"
        )

    monkeypatch.setattr(library, "fetch_owned_games", fake_owned)

    client = TestClient(app)
    response = client.post(
        "/api/user/library/sync", json={"profile_url": PROFILE_URL}
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "401" in detail
    assert "STEAM_API_KEY" in detail
