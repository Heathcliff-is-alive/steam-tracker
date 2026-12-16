"""CLI каталога.

Примеры:
    python scripts/catalog.py --stats
    python scripts/catalog.py --backfill-images
    python scripts/catalog.py --ingest --target 10000
    python scripts/catalog.py --enrich 500 --priority 0
    python scripts/catalog.py --reset-state --yes

Скрипт не удаляет игры и не трогает историю цен. Перед ingest создаётся
копия БД в data/backup/.
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlmodel import Session

from app.config import settings
from app.db.migrate import run_migrations
from app.db.session import engine
from app.services import catalog
from app.workers.enrich_worker import update_game_data

logger = logging.getLogger("scripts.catalog")


def _db_path() -> Path:
    return Path(settings.DATABASE_URL.replace("sqlite:///", ""))


def _backup_database() -> Path | None:
    db_path = _db_path()
    if not db_path.exists() or db_path.stat().st_size == 0:
        return None

    backup_dir = ROOT / "data" / "backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    target = backup_dir / f"{db_path.stem}_{stamp}.db"

    source = sqlite3.connect(db_path)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()

    logger.info("Бэкап перед ingest: %s", target)
    return target


def _progress_printer():
    state = {"percent": -1}

    def report(**kwargs):
        total = kwargs.get("total") or 0
        done = kwargs.get("progress")
        message = kwargs.get("message") or ""

        if done is None or total <= 0:
            if message:
                print(message)
            return

        percent = int(done * 100 / total)
        if percent >= state["percent"] + 5 or done >= total:
            state["percent"] = percent
            print(f"{message} ({done}/{total}, {percent}%)")

    return report


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description="Каталог Steam Tracker")
    parser.add_argument(
        "--backfill-images",
        action="store_true",
        help="Заполнить пустые header_image по appid (без сети)",
    )
    parser.add_argument(
        "--ingest",
        action="store_true",
        help="Наполнить каталог скелетами из search/results",
    )
    parser.add_argument(
        "--target",
        type=int,
        default=catalog.CATALOG_TARGET,
        help="Целевой размер каталога для --ingest",
    )
    parser.add_argument(
        "--region",
        default="ru",
        help="Регион search/results для --ingest",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=catalog.MAX_PAGE_REQUESTS,
        help="Предохранитель по числу страниц для --ingest",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Показать counts по состояниям и scorable_coverage",
    )
    parser.add_argument(
        "--enrich",
        nargs="?",
        type=int,
        const=500,
        default=None,
        help="Обогатить N игр (по умолчанию 500)",
    )
    parser.add_argument(
        "--priority",
        type=int,
        choices=(0, 1, 2),
        default=None,
        help="Приоритет обогащения: 0 — библиотека, 1 — топ, 2 — остальные",
    )
    parser.add_argument(
        "--reset-state",
        action="store_true",
        help="Сбросить state/attempts/backoff и пересчитать по полям",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Подтверждение для --reset-state",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    if args.reset_state and not args.yes:
        parser.error("--reset-state требует --yes")
    if not any(
        (
            args.backfill_images,
            args.ingest,
            args.stats,
            args.enrich is not None,
            args.reset_state,
        )
    ):
        parser.print_help()
        return 0

    run_migrations()

    if args.backfill_images:
        with Session(engine) as session:
            filled = catalog.backfill_header_images(session)
        print(f"header_image заполнен: {filled}")

    if args.ingest:
        _backup_database()
        with Session(engine) as session:
            result = catalog.ingest_catalog(
                session,
                region=args.region,
                target=args.target,
                max_requests=args.max_requests,
                progress=_progress_printer(),
            )
        _print_json(result.as_dict())

    if args.enrich is not None:
        result = update_game_data(
            limit=args.enrich,
            priority=args.priority,
            progress=_progress_printer(),
        )
        _print_json(result.as_dict())

    if args.reset_state:
        with Session(engine) as session:
            reset = catalog.reset_state(session)
        print(f"Состояние сброшено: {reset} строк")

    if args.stats:
        with Session(engine) as session:
            _print_json(catalog.stats(session).as_dict())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
