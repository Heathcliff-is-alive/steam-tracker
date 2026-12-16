import sqlite3

import pytest
import requests
from fastapi.testclient import TestClient

EXPECTED_TABLES = {"game", "pricehistory", "topseller", "gametag", "usergame"}


def test_app_imports_and_health():
    from app.main import app

    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body["counts"]) == EXPECTED_TABLES
    assert all(isinstance(value, int) for value in body["counts"].values())
    assert isinstance(body["topseller_last_update"], dict)


def test_schema_is_created(tmp_path):
    from sqlmodel import SQLModel, create_engine

    import app.db.models  # noqa: F401 - регистрирует таблицы в metadata

    db_path = tmp_path / "fresh.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    SQLModel.metadata.create_all(engine)

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

    assert EXPECTED_TABLES <= tables


def test_network_is_forbidden():
    with pytest.raises(RuntimeError, match="Network access is forbidden"):
        requests.get("https://store.steampowered.com/")
