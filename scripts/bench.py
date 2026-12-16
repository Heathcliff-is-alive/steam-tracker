"""Офлайн-бенчмарк ключевых операций Steam Tracker.

Сеть запрещена: клиенты Steam заменяются детерминированными заглушками,
requests блокируется. БД — копия реальной (data/bench.db).

Запуск:
    python scripts/bench.py
    python scripts/bench.py --label baseline
"""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL_DB = ROOT / "data" / "steam_prices.db"
BENCH_DB = ROOT / "data" / "bench.db"
MEASUREMENTS = ROOT / "docs" / "measurements.md"

RUNS = 5
TOP_LIMIT = 100


def _copy_database() -> None:
    if not REAL_DB.exists():
        raise SystemExit(f"Нет исходной БД: {REAL_DB}")

    BENCH_DB.parent.mkdir(parents=True, exist_ok=True)
    BENCH_DB.unlink(missing_ok=True)

    source = sqlite3.connect(REAL_DB)
    try:
        target = sqlite3.connect(BENCH_DB)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _load_fixtures() -> tuple[list[int], str, list[int]]:
    conn = sqlite3.connect(BENCH_DB)
    try:
        top_appids = [
            row[0]
            for row in conn.execute(
                "SELECT appid FROM game ORDER BY appid LIMIT ?", (TOP_LIMIT,)
            )
        ]
        row = conn.execute(
            "SELECT steam_id, COUNT(*) AS games FROM usergame "
            "GROUP BY steam_id ORDER BY games DESC, steam_id LIMIT 1"
        ).fetchone()
        if not row:
            raise SystemExit("В usergame нет пользователей — нечего бенчмаркать.")

        steam_id = row[0]
        library_appids = [
            item[0]
            for item in conn.execute(
                "SELECT appid FROM usergame WHERE steam_id = ? ORDER BY appid",
                (steam_id,),
            )
        ]
    finally:
        conn.close()

    if not top_appids:
        raise SystemExit("В game нет игр — нечего бенчмаркать.")

    return top_appids, steam_id, library_appids


def _block_network() -> None:
    import requests

    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is forbidden in bench")

    requests.Session.request = blocked
    requests.get = blocked
    requests.post = blocked


def _install_steam_stubs(
    top_appids: list[int], library_appids: list[int]
) -> None:
    import app.api.prices as prices_api
    import app.api.user as user_api
    import app.services.library as library_service
    import app.services.top as top_service

    def fake_top_sellers(region: str = "us", limit: int = TOP_LIMIT):
        return [
            {"appid": appid, "name": f"Bench Game {index}"}
            for index, appid in enumerate(top_appids, start=1)
        ]

    def fake_top_snapshot(region: str = "us", limit: int = TOP_LIMIT):
        snapshot = []
        for index, appid in enumerate(top_appids, start=1):
            if index % 5 == 0:
                final_price, initial_price = 0, 0
                discount_percent, status = 0, "free"
            else:
                final_price, initial_price = 99900, 199900
                discount_percent, status = 50, "priced"
            snapshot.append(
                {
                    "appid": appid,
                    "name": f"Bench Game {index}",
                    "header_image": None,
                    "final_price": final_price,
                    "initial_price": initial_price,
                    "discount_percent": discount_percent,
                    "release_year": 2020,
                    "review_score_desc": "Very Positive",
                    "total_positive": 1000,
                    "total_negative": 100,
                    "status": status,
                }
            )
        return snapshot

    def fake_steam_price(appid: int, region: str = "ru"):
        return {
            "status": "success",
            "name": f"Bench Game {appid}",
            "header_image": None,
            "initial": 199900,
            "final": 99900,
            "discount": 50,
        }

    def fake_owned_games(steam_id: str, session=None):
        return [
            {
                "appid": appid,
                "name": f"Bench Game {appid}",
                "playtime_forever": 120,
                "playtime_2weeks": 0,
                "rtime_last_played": 0,
            }
            for appid in library_appids
        ]

    prices_api.fetch_top_sellers = fake_top_sellers
    prices_api.fetch_steam_price = fake_steam_price
    top_service.fetch_top_snapshot = fake_top_snapshot
    library_service.fetch_owned_games = fake_owned_games
    # Обогащение ходит в сеть — в бенчмарке не запускаем его из sync_fast.
    user_api._enrich_missing_tags = lambda appids, session: None


def _build_operations(client, steam_id: str, library_appids: list[int]):
    recommend_payload = {
        "selected_appids": [],
        "selected_tags": [],
        "region": "ru",
        "steam_id": steam_id,
        "mode": "library",
    }
    tags_payload = {"appids": library_appids}

    return {
        "GET /health": lambda: client.get("/health"),
        "GET /api/prices/saved/ru": lambda: client.get("/api/prices/saved/ru"),
        "POST /api/user/library-tags": lambda: client.post(
            "/api/user/library-tags", json=tags_payload
        ),
        "POST /api/user/library/sync": lambda: client.post(
            "/api/user/library/sync",
            json={"profile_url": steam_id, "mode": "fast"},
        ),
        "POST /api/prices/recommend": lambda: client.post(
            "/api/prices/recommend", json=recommend_payload
        ),
        "GET /api/prices/top/ru": lambda: client.get("/api/prices/top/ru"),
        # Регион bench, чтобы не менять данные ru, которые меряют другие операции.
        "POST /api/prices/top/bench/refresh": lambda: client.post(
            "/api/prices/top/bench/refresh"
        ),
    }


def _validate(name: str, response) -> None:
    if response.status_code != 200:
        raise RuntimeError(
            f"{name}: HTTP {response.status_code}: {response.text[:300]}"
        )

    body = response.json()
    if name == "GET /health" and body.get("status") != "ok":
        raise RuntimeError(f"{name}: status != ok: {body}")
    if name == "GET /api/prices/saved/ru" and not body.get("games"):
        raise RuntimeError(f"{name}: пустой список игр")
    if name == "POST /api/user/library-tags" and not body:
        raise RuntimeError(f"{name}: пустой ответ")
    if name == "POST /api/user/library/sync" and (
        body.get("status") != "success" or not body.get("games")
    ):
        raise RuntimeError(f"{name}: нет игр в ответе: {str(body)[:300]}")
    if name == "POST /api/prices/recommend" and "recommendations" not in body:
        raise RuntimeError(f"{name}: нет ключа recommendations")
    if name == "GET /api/prices/top/ru" and (
        body.get("status") != "success" or len(body.get("games", [])) != TOP_LIMIT
    ):
        raise RuntimeError(f"{name}: ожидалось {TOP_LIMIT} игр")
    if name == "POST /api/prices/top/bench/refresh" and (
        body.get("status") != "success" or body.get("total") != TOP_LIMIT
    ):
        raise RuntimeError(f"{name}: ожидалось total={TOP_LIMIT}: {body}")


def _percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _write_measurements(results: dict[str, list[float]], label: str) -> None:
    MEASUREMENTS.parent.mkdir(parents=True, exist_ok=True)
    is_new = not MEASUREMENTS.exists()

    lines = []
    if is_new:
        lines.extend([
            "# MEASUREMENTS — замеры производительности",
            "",
            (
                "Методика: `scripts/bench.py`, in-process TestClient, "
                f"{RUNS} прогонов на операцию после одного прогрева. "
                "Сеть запрещена, клиенты Steam — детерминированные заглушки. "
                "p50/p95 — линейная интерполяция по выборке "
                "(для 5 прогонов p95 ≈ максимум)."
            ),
            "",
        ])
    else:
        lines.append("")

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.extend([
        f"## {stamp} — {label}",
        "",
        "| Операция | p50, мс | p95, мс | min, мс | max, мс |",
        "|---|---:|---:|---:|---:|",
    ])
    for name, values in results.items():
        lines.append(
            f"| `{name}` | {_percentile(values, 0.50):.2f} | "
            f"{_percentile(values, 0.95):.2f} | {min(values):.2f} | "
            f"{max(values):.2f} |"
        )
    lines.extend(["", f"Прогонов: {RUNS}.", ""])

    with MEASUREMENTS.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description="Офлайн-бенчмарк Steam Tracker")
    parser.add_argument(
        "--label",
        default=None,
        help="Метка прогона в docs/measurements.md (по умолчанию baseline/run)",
    )
    args = parser.parse_args()

    _copy_database()
    top_appids, steam_id, library_appids = _load_fixtures()

    os.environ["DATABASE_URL"] = f"sqlite:///{BENCH_DB.as_posix()}"
    _block_network()
    _install_steam_stubs(top_appids, library_appids)

    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    # Логи приложения не нужны в выводе бенчмарка.
    logging.getLogger("app.main").setLevel(logging.WARNING)
    logging.getLogger("app.services.top").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)

    if "bench.db" not in str(settings.DATABASE_URL):
        raise SystemExit(
            f"Бенчмарк подключён не к bench.db: {settings.DATABASE_URL}"
        )

    client = TestClient(app)
    operations = _build_operations(client, steam_id, library_appids)

    # Прогрев: один проход без записи, чтобы исключить первый коннект и
    # компиляцию запросов из baseline.
    for name, call in operations.items():
        _validate(name, call())

    results: dict[str, list[float]] = {name: [] for name in operations}
    for _ in range(RUNS):
        for name, call in operations.items():
            started = time.perf_counter()
            response = call()
            elapsed_ms = (time.perf_counter() - started) * 1000
            _validate(name, response)
            results[name].append(elapsed_ms)

    label = args.label or ("baseline" if not MEASUREMENTS.exists() else "run")
    _write_measurements(results, label)

    print(f"DB: {BENCH_DB}")
    print(f"User: {steam_id}, library appids: {len(library_appids)}")
    print()
    print(f"{'operation':<32}{'p50_ms':>10}{'p95_ms':>10}{'min_ms':>10}{'max_ms':>10}")
    for name, values in results.items():
        print(
            f"{name:<32}{_percentile(values, 0.50):>10.2f}"
            f"{_percentile(values, 0.95):>10.2f}{min(values):>10.2f}"
            f"{max(values):>10.2f}"
        )
    print()
    print(f"Wrote {MEASUREMENTS} (label={label})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
