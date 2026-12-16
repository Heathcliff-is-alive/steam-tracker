import sqlite3
import threading
import time

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from app.config import settings

# In-process TTL-кэш чтения: один воркер uvicorn, поэтому отдельный Redis
# не нужен. Значения неизменяемы на стороне читателей.
CACHE_TTL_SECONDS = 30.0

_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, object]] = {}


def cache_get(key: str) -> object | None:
    """Возвращает значение из кэша или None, если его нет/истёк TTL."""
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= now:
            _cache.pop(key, None)
            return None
        return value


def cache_set(key: str, value: object, ttl: float = CACHE_TTL_SECONDS) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic() + ttl, value)


def cache_invalidate(*keys: str) -> None:
    with _cache_lock:
        for key in keys:
            _cache.pop(key, None)


def cache_invalidate_prefix(prefix: str) -> None:
    with _cache_lock:
        for key in [key for key in _cache if key.startswith(prefix)]:
            _cache.pop(key, None)


def cache_clear() -> None:
    """Полная очистка — для тестов и ручной диагностики."""
    with _cache_lock:
        _cache.clear()

# Основной движок для FastAPI и Streamlit
engine = create_engine(
    settings.DATABASE_URL, 
    connect_args={"check_same_thread": False, "timeout": 15}
)

@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

def get_session():
    with Session(engine) as session:
        yield session

# Отдельный движок для фоновых задач (скриптов)
worker_engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 30},
    poolclass=NullPool,
)

@event.listens_for(worker_engine, "connect")
def set_worker_pragma(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()