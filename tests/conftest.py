import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL_DB = ROOT / "data" / "steam_prices.db"

# DATABASE_URL выставляется до любых импортов app.*: иначе engine успевает
# привязаться к реальной БД на этапе сбора тестов, и тесты пишут в неё.
TEMP_DIR = Path(tempfile.mkdtemp(prefix="steam_tracker_tests_"))
TEMP_DB = TEMP_DIR / "test.db"
_PREVIOUS_DATABASE_URL = os.environ.get("DATABASE_URL")
os.environ["DATABASE_URL"] = f"sqlite:///{TEMP_DB.as_posix()}"


def _copy_database(source: Path, target: Path) -> None:
    """Копия БД через sqlite3 backup API (учитывает WAL)."""
    source_conn = sqlite3.connect(source)
    try:
        target_conn = sqlite3.connect(target)
        try:
            source_conn.backup(target_conn)
        finally:
            target_conn.close()
    finally:
        source_conn.close()


@pytest.fixture(scope="session", autouse=True)
def temp_database():
    """Временная БД: копия реальной, созданная после подмены DATABASE_URL."""
    if REAL_DB.exists():
        _copy_database(REAL_DB, TEMP_DB)
    else:
        sqlite3.connect(TEMP_DB).close()

    yield TEMP_DB

    if _PREVIOUS_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREVIOUS_DATABASE_URL
    shutil.rmtree(TEMP_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Любой сетевой вызов через requests в тестах падает."""

    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is forbidden in tests")

    monkeypatch.setattr(requests.Session, "request", blocked)
    monkeypatch.setattr(requests, "get", blocked)
    monkeypatch.setattr(requests, "post", blocked)
    monkeypatch.setattr(requests, "request", blocked)
