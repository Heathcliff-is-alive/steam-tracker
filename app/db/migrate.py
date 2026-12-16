import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

# Версия схемы, которую ожидает код; увеличивается при изменении схемы.
SCHEMA_VERSION = 5

# Таблица фоновых задач.
JOB_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS job ("
    "id VARCHAR NOT NULL PRIMARY KEY, "
    "kind VARCHAR NOT NULL, "
    '"key" VARCHAR NOT NULL, '
    "state VARCHAR NOT NULL, "
    "progress INTEGER NOT NULL DEFAULT 0, "
    "total INTEGER NOT NULL DEFAULT 0, "
    "message VARCHAR, "
    "created_at DATETIME NOT NULL, "
    "updated_at DATETIME NOT NULL)"
)

BACKUP_DIR = Path("data/backup")

# Лог событий рекомендаций.
RECOMMENDATION_EVENT_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS recommendationevent ("
    "id INTEGER NOT NULL PRIMARY KEY, "
    "steam_id VARCHAR, "
    "appid INTEGER NOT NULL, "
    "event_type VARCHAR NOT NULL, "
    "rank INTEGER, "
    "query_key VARCHAR, "
    "created_at DATETIME NOT NULL, "
    "FOREIGN KEY(appid) REFERENCES game (appid))"
)

# Колонки каталога: теги, разработчики, рейтинг и т.п.
NEW_GAME_COLUMNS = {
    "genres": "VARCHAR",
    "tags": "VARCHAR",
    "developers": "VARCHAR",
    "publishers": "VARCHAR",
    "categories": "VARCHAR",
    "release_year": "INTEGER",
    "review_score_desc": "VARCHAR",
    "total_positive": "INTEGER",
    "total_negative": "INTEGER",
}

# Колонки фоновой синхронизации достижений в usergame.
NEW_USERGAME_COLUMNS = {
    "achievements_updated_at": "DATETIME",
}

# Колонки состояния обогащения каталога.
NEW_GAME_ENRICH_COLUMNS = {
    "enrich_state": "TEXT DEFAULT 'new'",
    "enrich_attempts": "INTEGER DEFAULT 0",
    "enrich_next_at": "DATETIME",
    "enrich_error": "TEXT",
    "enriched_at": "DATETIME",
    "app_type": "TEXT",
}


# Индексы схемы: имя -> (таблица, DDL).
REQUIRED_INDEXES = {
    "ix_pricehistory_appid_region": (
        "pricehistory",
        (
            "CREATE INDEX IF NOT EXISTS ix_pricehistory_appid_region "
            "ON pricehistory(appid, region)"
        ),
    ),
    "ix_topseller_region": (
        "topseller",
        "CREATE INDEX IF NOT EXISTS ix_topseller_region ON topseller(region)",
    ),
    "ix_topseller_appid": (
        "topseller",
        "CREATE INDEX IF NOT EXISTS ix_topseller_appid ON topseller(appid)",
    ),
    "ux_usergame_steam_appid": (
        "usergame",
        (
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_usergame_steam_appid "
            "ON usergame(steam_id, appid)"
        ),
    ),
    "ux_topseller_region_appid": (
        "topseller",
        (
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_topseller_region_appid "
            "ON topseller(region, appid)"
        ),
    ),
    "ux_topseller_region_position": (
        "topseller",
        (
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_topseller_region_position "
            "ON topseller(region, position)"
        ),
    ),
    "ix_job_kind_key": (
        "job",
        "CREATE INDEX IF NOT EXISTS ix_job_kind_key ON job(kind, key)",
    ),
    "ix_job_state": (
        "job",
        "CREATE INDEX IF NOT EXISTS ix_job_state ON job(state)",
    ),
    "ix_game_enrich": (
        "game",
        (
            "CREATE INDEX IF NOT EXISTS ix_game_enrich "
            "ON game(enrich_state, enrich_next_at)"
        ),
    ),
    "ix_gametag_tag": (
        "gametag",
        "CREATE INDEX IF NOT EXISTS ix_gametag_tag ON gametag(tag)",
    ),
    "ix_recommendationevent_steam_created": (
        "recommendationevent",
        (
            "CREATE INDEX IF NOT EXISTS ix_recommendationevent_steam_created "
            "ON recommendationevent(steam_id, created_at)"
        ),
    ),
    "ix_recommendationevent_type_created": (
        "recommendationevent",
        (
            "CREATE INDEX IF NOT EXISTS ix_recommendationevent_type_created "
            "ON recommendationevent(event_type, created_at)"
        ),
    ),
    "ix_recommendationevent_appid": (
        "recommendationevent",
        (
            "CREATE INDEX IF NOT EXISTS ix_recommendationevent_appid "
            "ON recommendationevent(appid)"
        ),
    ),
}

# Уникальные ограничения: таблица -> набор колонок. Перед созданием индекса
# удаляются дубли (остаётся строка с MAX(id)).
UNIQUE_KEYS = {
    "usergame": [("steam_id", "appid")],
    "topseller": [("region", "appid"), ("region", "position")],
}


def _db_path() -> Path:
    return Path(settings.DATABASE_URL.replace("sqlite:///", ""))


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _has_duplicates(conn: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> bool:
    if not _table_exists(conn, table):
        return False
    cols = ", ".join(columns)
    row = conn.execute(
        f"SELECT 1 FROM {table} GROUP BY {cols} HAVING COUNT(*) > 1 LIMIT 1"
    ).fetchone()
    return row is not None


def _gametag_backfill_needed(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "gametag") or not _table_exists(conn, "game"):
        return False
    if conn.execute("SELECT COUNT(*) FROM gametag").fetchone()[0] > 0:
        return False
    row = conn.execute(
        "SELECT 1 FROM game WHERE tags IS NOT NULL AND tags != '' LIMIT 1"
    ).fetchone()
    return row is not None


def _pending_work(conn: sqlite3.Connection) -> bool:
    """True, если схему нужно менять (и, значит, нужен бэкап)."""
    if not _table_exists(conn, "schema_version"):
        return True
    if not _table_exists(conn, "game"):
        return False

    if not _table_exists(conn, "job"):
        return True
    if not _table_exists(conn, "recommendationevent"):
        return True

    columns = {info[1] for info in conn.execute("PRAGMA table_info(game)")}
    if any(col not in columns for col in NEW_GAME_COLUMNS):
        return True
    if any(col not in columns for col in NEW_GAME_ENRICH_COLUMNS):
        return True

    if _table_exists(conn, "usergame"):
        user_columns = {info[1] for info in conn.execute("PRAGMA table_info(usergame)")}
        if any(col not in user_columns for col in NEW_USERGAME_COLUMNS):
            return True

    if _gametag_backfill_needed(conn):
        return True

    existing_indexes = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
    }
    for name, (table, _) in REQUIRED_INDEXES.items():
        if _table_exists(conn, table) and name not in existing_indexes:
            return True

    for table, keys in UNIQUE_KEYS.items():
        for columns_ in keys:
            if _has_duplicates(conn, table, columns_):
                return True

    return False


def _backup_database(db_path: Path) -> Path | None:
    """Копия БД через sqlite3 backup API перед изменением схемы."""
    if not db_path.exists() or db_path.stat().st_size == 0:
        logger.info("Бэкап не нужен: БД %s отсутствует или пуста", db_path)
        return None

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    target = BACKUP_DIR / f"{db_path.stem}_{stamp}.db"

    source = sqlite3.connect(db_path)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()

    logger.info("Бэкап БД перед миграцией: %s", target)
    return target


def _ensure_schema_version_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, "
        "applied_at TEXT NOT NULL)"
    )


def _ensure_job_table(conn: sqlite3.Connection) -> bool:
    """Создаёт таблицу фоновых задач. True — если таблицы не было."""
    existed = _table_exists(conn, "job")
    conn.execute(JOB_TABLE_DDL)
    return not existed


def _ensure_recommendation_event_table(conn: sqlite3.Connection) -> bool:
    """Создаёт аддитивный лог событий. True — если таблицы не было."""
    existed = _table_exists(conn, "recommendationevent")
    conn.execute(RECOMMENDATION_EVENT_TABLE_DDL)
    return not existed


def _record_version(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO schema_version(version, applied_at) VALUES (?, ?)",
        (SCHEMA_VERSION, datetime.now(UTC).isoformat()),
    )


def _add_game_columns(conn: sqlite3.Connection) -> list[str]:
    if not _table_exists(conn, "game"):
        return []

    existing = {info[1] for info in conn.execute("PRAGMA table_info(game)")}
    added = []
    columns = {**NEW_GAME_COLUMNS, **NEW_GAME_ENRICH_COLUMNS}
    for column, column_type in columns.items():
        if column in existing:
            continue
        conn.execute(f"ALTER TABLE game ADD COLUMN {column} {column_type}")
        added.append(column)
    return added


def _backfill_header_images(conn: sqlite3.Connection) -> int:
    """Картинка собирается из appid без сети; закрывает все пустые значения."""
    if not _table_exists(conn, "game"):
        return 0
    cursor = conn.execute(
        "UPDATE game SET header_image = "
        "'https://cdn.akamai.steamstatic.com/steam/apps/' || appid || '/header.jpg' "
        "WHERE header_image IS NULL OR header_image = ''"
    )
    filled = cursor.rowcount
    if filled:
        logger.info("header_image заполнен без сети: %s строк", filled)
    return filled


def _backfill_enrich_states(conn: sqlite3.Connection) -> int:
    """Проставляет enrich_state по фактическому набору полей.

    Обрабатывает только строки с enrich_state="new" и enriched_at IS NULL,
    поэтому повторный прогон не сбрасывает blocked/failed/complete.
    """
    if not _table_exists(conn, "game"):
        return 0

    columns = {info[1] for info in conn.execute("PRAGMA table_info(game)")}
    if "enrich_state" not in columns:
        return 0

    cursor = conn.execute(
        "UPDATE game SET enrich_state = CASE "
        "WHEN (tags IS NOT NULL AND tags != '') "
        "  OR (genres IS NOT NULL AND genres != '') THEN 'complete' "
        "WHEN (developers IS NOT NULL AND developers != '') "
        "  OR (publishers IS NOT NULL AND publishers != '') "
        "  OR (categories IS NOT NULL AND categories != '') "
        "  OR (app_type IS NOT NULL AND app_type != '') THEN 'partial' "
        "ELSE 'new' END "
        "WHERE enrich_state = 'new' AND enriched_at IS NULL"
    )
    updated = cursor.rowcount
    if updated:
        logger.info("enrich_state проставлен по полям: %s строк", updated)
    return updated


def _add_usergame_columns(conn: sqlite3.Connection) -> list[str]:
    if not _table_exists(conn, "usergame"):
        return []

    existing = {info[1] for info in conn.execute("PRAGMA table_info(usergame)")}
    added = []
    for column, column_type in NEW_USERGAME_COLUMNS.items():
        if column in existing:
            continue
        conn.execute(f"ALTER TABLE usergame ADD COLUMN {column} {column_type}")
        added.append(column)
    return added


def _backfill_gametag(conn: sqlite3.Connection) -> int:
    if not _gametag_backfill_needed(conn):
        return 0

    rows = conn.execute(
        "SELECT appid, tags FROM game WHERE tags IS NOT NULL AND tags != ''"
    ).fetchall()
    inserted = 0
    for appid, tags_str in rows:
        tags = [tag.strip() for tag in tags_str.split(",") if tag.strip()]
        for tag in tags:
            conn.execute(
                "INSERT OR IGNORE INTO gametag (appid, tag) VALUES (?, ?)",
                (appid, tag),
            )
            inserted += 1
    logger.info("GameTag заполнен из game.tags: игр %s, тегов %s", len(rows), inserted)
    return inserted


def _delete_duplicates(conn: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> int:
    if not _has_duplicates(conn, table, columns):
        return 0
    cols = ", ".join(columns)
    cursor = conn.execute(
        f"DELETE FROM {table} WHERE id NOT IN "
        f"(SELECT MAX(id) FROM {table} GROUP BY {cols})"
    )
    removed = cursor.rowcount
    logger.info(
        "Удалены дубли %s(%s): %s строк", table, cols, removed
    )
    return removed


def _create_indexes(conn: sqlite3.Connection) -> list[str]:
    existing = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
    }
    created = []
    for name, (table, ddl) in REQUIRED_INDEXES.items():
        if name in existing or not _table_exists(conn, table):
            continue
        conn.execute(ddl)
        created.append(name)
    return created


def run_migrations() -> None:
    """Идемпотентно приводит схему к SCHEMA_VERSION. Перед изменениями — бэкап."""
    db_path = _db_path()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA foreign_keys=ON")

        pending = _pending_work(conn)
        if pending:
            _backup_database(db_path)

        _ensure_schema_version_table(conn)
        job_table_created = _ensure_job_table(conn)
        event_table_created = _ensure_recommendation_event_table(conn)

        added_columns = _add_game_columns(conn)
        added_user_columns = _add_usergame_columns(conn)
        backfilled_images = _backfill_header_images(conn)
        backfilled_states = _backfill_enrich_states(conn)
        backfilled_tags = _backfill_gametag(conn)

        removed_duplicates = 0
        for table, keys in UNIQUE_KEYS.items():
            for columns in keys:
                removed_duplicates += _delete_duplicates(conn, table, columns)

        created_indexes = _create_indexes(conn)

        if pending:
            _record_version(conn)

        conn.commit()

        if pending:
            logger.info(
                "Миграция завершена: version=%s, колонки=%s, usergame=%s, теги=%s, "
                "дубли=%s, индексы=%s, job_table=%s, event_table=%s, "
                "images=%s, states=%s",
                SCHEMA_VERSION,
                added_columns or "—",
                added_user_columns or "—",
                backfilled_tags,
                removed_duplicates,
                len(created_indexes),
                job_table_created,
                event_table_created,
                backfilled_images,
                backfilled_states,
            )
        else:
            logger.info("Схема актуальна: version=%s", SCHEMA_VERSION)
    finally:
        conn.close()
