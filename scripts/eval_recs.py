"""Офлайн-оценка рекомендаций Steam Tracker.

Сеть запрещена (requests блокируется), БД — копия реальной (data/eval.db).
Протоколы: full-catalog (ранжирование всего каталога) и sampled negatives
(1 позитив + 99 негативов). Результаты: docs/eval.md и docs/eval.csv.

Запуск:
    python scripts/eval_recs.py
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import random
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL_DB = ROOT / "data" / "steam_prices.db"
EVAL_DB = ROOT / "data" / "eval.db"
EVAL_MD = ROOT / "docs" / "eval.md"
EVAL_CSV = ROOT / "docs" / "eval.csv"

K = 12
SEED = 20261121
MIN_LIBRARY = 20
TEST_RATIO = 0.2
MIN_TEST = 5
MAX_TEST = 50
NEGATIVES = 99
MAX_EVAL_ITEMS = int(os.environ.get("EVAL_MAX_ITEMS", "10"))

METHODS = ("random", "popularity", "v1")
PROTOCOLS = ("full", "sampled")

# Маркеры мусора; "pack" не включён из-за большого числа легитимных изданий.
JUNK_MARKERS = (
    "dlc", "demo", "beta", "server", "soundtrack", "expansion",
    "teaser", "prologue", "trial", "benchmark", "pts",
)
JUNK_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(marker) for marker in JUNK_MARKERS) + r")\b"
)


# Функции метрик


def recall_at_k(recommended: list[int], relevant: list[int], k: int = K) -> float:
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    hits = len(set(recommended[:k]) & relevant_set)
    return hits / len(relevant_set)


def ndcg_at_k(recommended: list[int], relevant: list[int], k: int = K) -> float:
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    dcg = sum(
        1.0 / math.log2(index + 2)
        for index, appid in enumerate(recommended[:k])
        if appid in relevant_set
    )
    ideal_hits = min(len(relevant_set), k)
    idcg = sum(1.0 / math.log2(index + 2) for index in range(ideal_hits))
    return dcg / idcg if idcg else 0.0


def jaccard(left: set[str], right: set[str]) -> float:
    """Jaccard; два пустых набора дают 0, а не 1 (нет данных ≠ похожесть)."""
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def intra_list_diversity(tag_lists: list[set[str]]) -> float:
    if len(tag_lists) < 2:
        return 0.0
    total = 0.0
    pairs = 0
    for i in range(len(tag_lists)):
        for j in range(i + 1, len(tag_lists)):
            total += jaccard(tag_lists[i], tag_lists[j])
            pairs += 1
    return 1.0 - total / pairs


def is_junk(name: str | None, app_type: str | None = None) -> bool:
    if app_type and app_type != "game":
        return True
    lowered = (name or "").lower()
    return bool(JUNK_PATTERN.search(lowered))


def split_train_test(
    played: list[tuple[int, int]],
    ratio: float = TEST_RATIO,
    min_test: int = MIN_TEST,
    max_test: int = MAX_TEST,
) -> tuple[list[int], list[int]]:
    """Делит игры на профиль и тест по убыванию ключа.

    played — пары (appid, ключ): rtime_last_played для strict-протокола
    или playtime_forever для fallback. Возвращает (train, test).
    Если игр слишком мало для непустого профиля, test пуст.
    """
    ordered = sorted(played, key=lambda item: (item[1], item[0]))
    if len(ordered) < 2:
        return [appid for appid, _ in ordered], []

    count = round(len(ordered) * ratio)
    count = min(max(count, min_test), max_test, len(ordered) - 1)
    if count < 1:
        return [appid for appid, _ in ordered], []

    train = ordered[:-count]
    test = ordered[-count:]
    return [appid for appid, _ in train], [appid for appid, _ in test]


def tags_of(raw_tags: str | None, limit: int = 5) -> set[str]:
    if not raw_tags:
        return set()
    return {tag.strip() for tag in raw_tags.split(",")[:limit] if tag.strip()}


# Подготовка окружения


def _copy_database(source: Path, target: Path) -> None:
    if not source.exists():
        raise SystemExit(f"Нет исходной БД: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    source_conn = sqlite3.connect(source)
    try:
        target_conn = sqlite3.connect(target)
        try:
            source_conn.backup(target_conn)
        finally:
            target_conn.close()
    finally:
        source_conn.close()


def _block_network() -> None:
    import requests

    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is forbidden in eval")

    requests.Session.request = blocked
    requests.get = blocked
    requests.post = blocked
    requests.request = blocked


@dataclass
class GameRow:
    appid: int
    name: str
    tags: str | None
    total_positive: int | None
    app_type: str | None


def _load_games(conn: sqlite3.Connection) -> dict[int, GameRow]:
    rows = conn.execute(
        "SELECT appid, name, tags, total_positive, app_type FROM game"
    ).fetchall()
    return {
        appid: GameRow(
            appid=appid,
            name=name or "",
            tags=tags,
            total_positive=total_positive,
            app_type=app_type,
        )
        for appid, name, tags, total_positive, app_type in rows
    }


def _load_users(conn: sqlite3.Connection, strict_rtime: bool) -> list[str]:
    if strict_rtime:
        rows = conn.execute(
            """
            SELECT steam_id,
                   COUNT(*) AS total,
                   SUM(CASE WHEN rtime_last_played > 0 THEN 1 ELSE 0 END) AS played
            FROM usergame
            GROUP BY steam_id
            ORDER BY total DESC, steam_id
            """
        ).fetchall()
        return [
            steam_id
            for steam_id, total, played in rows
            if total >= MIN_LIBRARY and played > 0
        ]

    rows = conn.execute(
        """
        SELECT steam_id
        FROM usergame
        GROUP BY steam_id
        HAVING COUNT(*) >= ?
        ORDER BY COUNT(*) DESC, steam_id
        """,
        (MIN_LIBRARY,),
    ).fetchall()
    return [row[0] for row in rows]


def _load_user_games(
    conn: sqlite3.Connection, steam_id: str
) -> list[tuple[int, int, int]]:
    return conn.execute(
        "SELECT appid, playtime_forever, rtime_last_played "
        "FROM usergame WHERE steam_id = ?",
        (steam_id,),
    ).fetchall()


def _metric_row(
    protocol: str,
    steam_id: str,
    method: str,
    recommended: list[int],
    relevant: list[int],
    library: set[int],
    games: dict[int, GameRow],
    queries: int = 1,
) -> dict[str, object]:
    recommended = recommended[:K]
    purchased = sum(1 for appid in recommended if appid in library)
    junk = sum(
        1 for appid in recommended if is_junk(games[appid].name, games[appid].app_type)
    )
    tag_lists = [tags_of(games[appid].tags) for appid in recommended if appid in games]
    return {
        "protocol": protocol,
        "user": steam_id,
        "method": method,
        "queries": queries,
        "recall": recall_at_k(recommended, relevant),
        "ndcg": ndcg_at_k(recommended, relevant),
        "diversity": intra_list_diversity(tag_lists),
        "purchased_share": purchased / len(recommended) if recommended else 0.0,
        "junk_share": junk / len(recommended) if recommended else 0.0,
        "hits": len(set(recommended) & set(relevant)),
        "recommendations": recommended,
    }


def _aggregate_queries(
    protocol: str,
    steam_id: str,
    method: str,
    per_query: list[tuple[list[int], int]],
    library: set[int],
    games: dict[int, GameRow],
) -> dict[str, object]:
    """Средние метрики по запросам «1 позитив + негативы»."""
    if not per_query:
        return {}
    recall = sum(recall_at_k(rec, [item]) for rec, item in per_query) / len(per_query)
    ndcg = sum(ndcg_at_k(rec, [item]) for rec, item in per_query) / len(per_query)
    diversity = sum(
        intra_list_diversity(
            [tags_of(games[appid].tags) for appid in rec if appid in games]
        )
        for rec, _ in per_query
    ) / len(per_query)
    purchased = sum(
        (
            sum(1 for appid in rec if appid in library and appid != item) / len(rec)
        )
        if rec
        else 0.0
        for rec, item in per_query
    ) / len(per_query)
    junk = sum(
        (
            sum(
                1
                for appid in rec
                if is_junk(games[appid].name, games[appid].app_type)
            )
            / len(rec)
        )
        if rec
        else 0.0
        for rec, _ in per_query
    ) / len(per_query)
    union: set[int] = set()
    for rec, _ in per_query:
        union.update(rec)
    return {
        "protocol": protocol,
        "user": steam_id,
        "method": method,
        "queries": len(per_query),
        "recall": recall,
        "ndcg": ndcg,
        "diversity": diversity,
        "purchased_share": purchased,
        "junk_share": junk,
        "hits": sum(1 for rec, item in per_query if item in rec[:K]),
        "recommendations": sorted(union),
    }


def _random_baseline(pool: list[int], seed: int) -> list[int]:
    if not pool:
        return []
    rng = random.Random(seed)
    return rng.sample(pool, min(K, len(pool)))


def _popularity_baseline(
    pool: list[int], games: dict[int, GameRow]
) -> list[int]:
    ordered = sorted(
        pool,
        key=lambda appid: (-(games[appid].total_positive or 0), appid),
    )
    return ordered[:K]


# Отчёт


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _summary(
    rows: list[dict[str, object]], protocol: str, method: str
) -> dict[str, float]:
    method_rows = [
        row
        for row in rows
        if row["method"] == method and row["protocol"] == protocol
    ]
    return {
        "recall": _mean([float(row["recall"]) for row in method_rows]),
        "ndcg": _mean([float(row["ndcg"]) for row in method_rows]),
        "diversity": _mean([float(row["diversity"]) for row in method_rows]),
        "purchased_share": _mean(
            [float(row["purchased_share"]) for row in method_rows]
        ),
        "junk_share": _mean([float(row["junk_share"]) for row in method_rows]),
    }


def _write_csv(rows: list[dict[str, object]]) -> None:
    EVAL_CSV.parent.mkdir(parents=True, exist_ok=True)
    with EVAL_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "protocol",
                "user",
                "method",
                "queries",
                "recall_at_12",
                "ndcg_at_12",
                "diversity",
                "purchased_share",
                "junk_share",
                "hits",
                "recommendations",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["protocol"],
                    row["user"],
                    row["method"],
                    row["queries"],
                    f"{float(row['recall']):.6f}",
                    f"{float(row['ndcg']):.6f}",
                    f"{float(row['diversity']):.6f}",
                    f"{float(row['purchased_share']):.6f}",
                    f"{float(row['junk_share']):.6f}",
                    row["hits"],
                    " ".join(str(appid) for appid in row["recommendations"]),
                ]
            )


def _write_markdown(
    rows: list[dict[str, object]],
    coverage: dict[str, float],
    strict_users: list[str],
    sampled_users: list[str],
    test_sizes: list[int],
    sampled_queries: int,
    elapsed_s: float,
) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    label = os.environ.get("EVAL_LABEL", "baseline")
    methodology = (
        "Методика: `scripts/eval_recs.py`, офлайн, БД — копия реальной. "
        "Протокол A (full-catalog): пользователи с `rtime_last_played > 0`, "
        "тест — последние 20% сыгранных игр (5–50), алгоритм ранжирует весь "
        "каталог. Протокол B (sampled negatives): fallback-сортировка по "
        "`playtime_forever`, на каждый тестовый appid — 1 позитив + 99 "
        "негативов вне библиотеки. Recall@12/NDCG@12 — бинарная релевантность; "
        "покрытие — доля каталога, попавшая в рекомендации; разнообразие — "
        "1 − средний Jaccard топ-5 тегов внутри top-12; доля купленных в "
        "протоколе B считается без удержанного позитива. `v1` — формульный "
        "ранкер: IDF-профиль, ограничение вклада тегов, качество, цена, "
        "content-gate top-50 с catalog-prior α=0,5 (`RECS_GATE_POOL` / "
        "`RECS_POP_ALPHA`), MMR."
    )
    limitation = (
        "> **Ограничение данных (2026-11-29).** В `usergame` 22 библиотеки с "
        "≥20 играми, но `rtime_last_played > 0` только у одной: Steam не "
        "отдаёт поле для остальных профилей (приватные «game details»), "
        "пересинхронизация 2026-11-29 это подтвердила — `playtime_forever` "
        "и `playtime_2weeks` приходят, `rtime_last_played` отсутствует. "
        "Поэтому протокол A даёт 1 пользователя и нулевые метрики, а "
        "протокол B использует fallback по плейтайму и 20 пользователей. "
        "Для сравнения версий используется протокол B."
    )
    strict_line = (
        f"- Протокол A (full-catalog, strict): пользователей "
        f"{len(strict_users)}; тестовых игр: "
        f"{', '.join(str(size) for size in test_sizes) or '—'}."
    )
    sampled_line = (
        f"- Протокол B (sampled negatives): пользователей {len(sampled_users)}, "
        f"запросов {sampled_queries} (1 позитив + {NEGATIVES} негативов), "
        f"до {MAX_EVAL_ITEMS} тестовых игр на пользователя."
    )
    lines = []
    if not EVAL_MD.exists():
        lines.extend(
            [
                "# EVAL — оценка рекомендаций",
                "",
                methodology,
                "",
                limitation,
                "",
            ]
        )
    else:
        lines.append("")
    lines.extend(
        [
            f"## {stamp} — {label}",
            "",
            strict_line,
            sampled_line,
            f"- K = {K}; seed = {SEED}; время выполнения: {elapsed_s:.1f} с.",
            "",
            "### A. Full-catalog (strict, `rtime_last_played`)",
            "",
            "| Метод | Recall@12 | NDCG@12 | Покрытие каталога | Разнообразие | Купленные | DLC/мусор |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for method in METHODS:
        summary = _summary(rows, "full", method)
        lines.append(
            f"| `{method}` | {summary['recall']:.3f} | {summary['ndcg']:.3f} | "
            f"{coverage.get(method, 0.0):.4f} | {summary['diversity']:.3f} | "
            f"{summary['purchased_share']:.3f} | {summary['junk_share']:.3f} |"
        )
    lines.extend(
        [
            "",
            "### B. Sampled negatives (основной протокол)",
            "",
            "| Метод | Recall@12 | NDCG@12 | Разнообразие | Купленные | DLC/мусор |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for method in METHODS:
        summary = _summary(rows, "sampled", method)
        lines.append(
            f"| `{method}` | {summary['recall']:.3f} | {summary['ndcg']:.3f} | "
            f"{summary['diversity']:.3f} | {summary['purchased_share']:.3f} | "
            f"{summary['junk_share']:.3f} |"
        )
    lines.extend(
        [
            "",
            "По пользователям (CSV: `docs/eval.csv`):",
            "",
            "| Протокол | Пользователь | Метод | Запросов | Recall@12 | NDCG@12 | Hits |",
            "|---|---|---|---:|---:|---:|---:|",
        ]
    )
    for row in rows:
        lines.append(
            f"| `{row['protocol']}` | `{row['user']}` | `{row['method']}` | "
            f"{row['queries']} | {float(row['recall']):.3f} | "
            f"{float(row['ndcg']):.3f} | {row['hits']} |"
        )
    lines.append("")

    EVAL_MD.parent.mkdir(parents=True, exist_ok=True)
    with EVAL_MD.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


# Основной сценарий


def _prepare_synthetic_user(session, steam_id: str, train: list[int]) -> str:
    """Копирует train-строки под синтетический steam_id для оценки.

    `get_recommendations` исключает все `all_user_appids`, поэтому
    тестовый appid нельзя держать в библиотеке исходного пользователя.
    """
    from sqlalchemy import delete

    from app.db.models import UserGame

    synthetic = f"eval_{steam_id}"
    session.exec(delete(UserGame).where(UserGame.steam_id == synthetic))
    rows = session.execute(
        UserGame.__table__.select().where(UserGame.steam_id == steam_id)
    ).mappings().all()
    for row in rows:
        if row["appid"] not in train:
            continue
        session.add(
            UserGame(
                steam_id=synthetic,
                appid=row["appid"],
                playtime_forever=row["playtime_forever"],
                playtime_2weeks=row["playtime_2weeks"],
                rtime_last_played=row["rtime_last_played"],
                achievements_unlocked=row["achievements_unlocked"],
                achievements_total=row["achievements_total"],
            )
        )
    session.commit()
    return synthetic


def evaluate() -> int:
    started = time.perf_counter()
    _copy_database(REAL_DB, EVAL_DB)
    _block_network()

    os.environ["DATABASE_URL"] = f"sqlite:///{EVAL_DB.as_posix()}"

    from sqlmodel import Session

    from app.config import settings
    from app.core.ml_engine import get_recommendations
    from app.db.session import engine

    if "eval.db" not in str(settings.DATABASE_URL):
        raise SystemExit(
            f"Оценка подключена не к eval.db: {settings.DATABASE_URL}"
        )

    conn = sqlite3.connect(EVAL_DB)
    try:
        games = _load_games(conn)
        strict_users = _load_users(conn, strict_rtime=True)
        sampled_users = _load_users(conn, strict_rtime=False)
        if os.environ.get("EVAL_SKIP_FULL") == "1":
            strict_users = []
        user_games = {
            steam_id: _load_user_games(conn, steam_id)
            for steam_id in set(strict_users) | set(sampled_users)
        }
    finally:
        conn.close()

    if not games:
        raise SystemExit("В game нет игр — оценивать нечего.")

    rows: list[dict[str, object]] = []
    coverage_sets: dict[str, set[int]] = {method: set() for method in METHODS}
    test_sizes: list[int] = []
    sampled_queries = 0
    sampled_evaluated: list[str] = []

    with Session(engine) as session:
        # A. Full-catalog: ранжирование всего каталога.
        for steam_id in strict_users:
            library = {appid for appid, _, _ in user_games[steam_id]}
            played = [
                (appid, rtime)
                for appid, _, rtime in user_games[steam_id]
                if (rtime or 0) > 0
            ]
            train_appids, test_appids = split_train_test(played)
            if not test_appids:
                continue
            test_sizes.append(len(test_appids))
            pool = sorted(appid for appid in games if appid not in library)
            v1_recs = [
                game.appid
                for game, _score in get_recommendations(
                    session=session,
                    steam_id=steam_id,
                    selected_appids=train_appids,
                    selected_tags=[],
                    region="ru",
                    mode="selected",
                    limit=K,
                    exclude_appids=test_appids,
                    version="v1",
                )
            ]
            recommendations = {
                "random": _random_baseline(pool, SEED),
                "popularity": _popularity_baseline(pool, games),
                "v1": v1_recs,
            }
            for method in METHODS:
                recommended = recommendations[method]
                coverage_sets[method].update(recommended)
                rows.append(
                    _metric_row(
                        "full",
                        steam_id,
                        method,
                        recommended,
                        test_appids,
                        library,
                        games,
                    )
                )

        # B. Sampled negatives: основной протокол.
        for index, steam_id in enumerate(sampled_users):
            library = {appid for appid, _, _ in user_games[steam_id]}
            played = [
                (appid, playtime)
                for appid, playtime, _ in user_games[steam_id]
                if (playtime or 0) > 0
            ]
            train_appids, test_appids = split_train_test(played)
            if not test_appids:
                continue
            sampled_evaluated.append(steam_id)
            synthetic = _prepare_synthetic_user(session, steam_id, set(train_appids))
            pool = sorted(appid for appid in games if appid not in library)
            rng = random.Random(SEED + index)
            items = test_appids[-MAX_EVAL_ITEMS:]
            per_query: dict[str, list[tuple[list[int], int]]] = {
                method: [] for method in METHODS
            }

            for test_item in items:
                negatives = rng.sample(pool, min(NEGATIVES, len(pool)))
                candidates = [test_item] + negatives
                candidate_set = set(candidates)
                excluded = [appid for appid in games if appid not in candidate_set]
                v1_recs = [
                    game.appid
                    for game, _score in get_recommendations(
                        session=session,
                        steam_id=synthetic,
                        selected_appids=train_appids,
                        selected_tags=[],
                        region="ru",
                        mode="selected",
                        limit=K,
                        exclude_appids=excluded,
                        version="v1",
                    )
                ]
                popularity = sorted(
                    candidates,
                    key=lambda appid: (-(games[appid].total_positive or 0), appid),
                )[:K]
                random_order = rng.sample(candidates, min(K, len(candidates)))
                per_query["random"].append((random_order, test_item))
                per_query["popularity"].append((popularity, test_item))
                per_query["v1"].append((v1_recs, test_item))

            sampled_queries += len(items)
            for method in METHODS:
                row = _aggregate_queries(
                    "sampled", steam_id, method, per_query[method], library, games
                )
                if row:
                    rows.append(row)

    coverage = {
        method: len(appids) / len(games) for method, appids in coverage_sets.items()
    }
    elapsed_s = time.perf_counter() - started

    if os.environ.get("EVAL_NO_WRITE") == "1":
        print("EVAL_NO_WRITE=1 — отчёты не записаны")
    else:
        _write_csv(rows)
        _write_markdown(
            rows,
            coverage,
            strict_users,
            sampled_evaluated,
            test_sizes,
            sampled_queries,
            elapsed_s,
        )

    print(f"DB: {EVAL_DB}")
    print(
        f"Catalog: {len(games)}; strict users: {len(strict_users)}; "
        f"sampled users: {len(sampled_evaluated)}; queries: {sampled_queries}"
    )
    print()
    for protocol in PROTOCOLS:
        print(f"[{protocol}]")
        print(
            f"{'method':<12}{'recall':>9}{'ndcg':>9}"
            f"{'diversity':>11}{'purchased':>11}{'junk':>8}"
        )
        for method in METHODS:
            summary = _summary(rows, protocol, method)
            print(
                f"{method:<12}{summary['recall']:>9.3f}{summary['ndcg']:>9.3f}"
                f"{summary['diversity']:>11.3f}"
                f"{summary['purchased_share']:>11.3f}"
                f"{summary['junk_share']:>8.3f}"
            )
        print()
    if os.environ.get("EVAL_NO_WRITE") != "1":
        print(f"Wrote {EVAL_MD}")
        print(f"Wrote {EVAL_CSV}")
    print(f"Elapsed: {elapsed_s:.1f} s")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Офлайн-оценка рекомендаций")
    parser.parse_args()
    return evaluate()


if __name__ == "__main__":
    raise SystemExit(main())
