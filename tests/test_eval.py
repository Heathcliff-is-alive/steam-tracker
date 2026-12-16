"""Тесты офлайн-оценки рекомендаций.

Метрики проверяются на игрушечном наборе, ml_engine — на временной БД:
exclude_appids не должен менять поведение при None.
"""

import math

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session, SQLModel

from app.core.ml_engine import get_recommendations
from app.db.models import Game, GameTag, PriceHistory, UserGame
from scripts.eval_recs import (
    GameRow,
    _aggregate_queries,
    _popularity_baseline,
    _random_baseline,
    intra_list_diversity,
    is_junk,
    jaccard,
    ndcg_at_k,
    recall_at_k,
    split_train_test,
    tags_of,
)


def test_recall_at_k():
    assert recall_at_k([1, 2, 3], [3, 4]) == pytest.approx(0.5)
    assert recall_at_k([1, 2], []) == 0.0
    assert recall_at_k([], [1]) == 0.0
    assert recall_at_k([5], [5, 6, 7]) == pytest.approx(1 / 3)


def test_ndcg_at_k():
    # Идеальный порядок — 1.0.
    assert ndcg_at_k([3, 4], [3, 4]) == pytest.approx(1.0)
    # Один релевантный на второй позиции.
    expected = (1 / math.log2(3)) / 1.0
    assert ndcg_at_k([9, 3], [3]) == pytest.approx(expected)
    # Нет попаданий и пустой тест.
    assert ndcg_at_k([1, 2], [3]) == 0.0
    assert ndcg_at_k([1], []) == 0.0
    # Больше релевантных, чем помещается в K: IDCG ограничен K.
    assert ndcg_at_k([1, 2], [1, 2, 3, 4], k=2) == pytest.approx(1.0)


def test_jaccard_and_diversity():
    assert jaccard(set(), set()) == 0.0
    assert jaccard({"a"}, {"a"}) == 1.0
    assert jaccard({"a"}, {"b"}) == 0.0
    assert jaccard({"a", "b"}, {"b", "c"}) == pytest.approx(1 / 3)

    assert intra_list_diversity([]) == 0.0
    assert intra_list_diversity([{"a", "b"}]) == 0.0
    assert intra_list_diversity([{"a"}, {"a"}]) == pytest.approx(0.0)
    assert intra_list_diversity([{"a"}, {"b"}]) == pytest.approx(1.0)
    # Три набора: пары (0), (1), (0) -> средний Jaccard 1/3, diversity 2/3.
    assert intra_list_diversity([{"a"}, {"b"}, {"a"}]) == pytest.approx(2 / 3)


def test_junk_detection():
    assert is_junk("Some Game", "game") is False
    assert is_junk("Some Game", None) is False
    assert is_junk("Some Game", "dlc") is True
    assert is_junk("Some Game Demo") is True
    assert is_junk("Beta Test Server") is True
    assert is_junk("Original Soundtrack") is True


def test_tags_of():
    assert tags_of("Action, Indie, RPG") == {"Action", "Indie", "RPG"}
    assert tags_of("A, B, C, D, E, F", limit=2) == {"A", "B"}
    assert tags_of(None) == set()


def test_split_train_test_uses_recent_games():
    played = [(appid, appid * 100) for appid in range(1, 11)]
    train, test = split_train_test(played)
    assert test == [6, 7, 8, 9, 10]  # 20% от 10 = 2, но минимум 5
    assert train == [1, 2, 3, 4, 5]


def test_split_train_test_clamps_and_keeps_profile():
    # 56 сыгранных -> 11 тестовых, 45 в профиле.
    played = [(appid, appid) for appid in range(1, 57)]
    train, test = split_train_test(played)
    assert len(test) == 11
    assert len(train) == 45
    assert test == list(range(46, 57))

    # Мало игр: тест не должен съесть весь профиль.
    train, test = split_train_test([(1, 1), (2, 2)])
    assert train == [1] and test == [2]

    # Одна игра — теста нет.
    assert split_train_test([(1, 1)]) == ([1], [])


def test_baselines_are_deterministic():
    pool = list(range(100, 160))
    first = _random_baseline(pool, seed=42)
    second = _random_baseline(pool, seed=42)
    assert first == second
    assert len(first) == 12
    assert set(first).issubset(pool)

    games = {
        appid: Game(
            appid=appid,
            name=f"Game {appid}",
            total_positive=appid % 7,
        )
        for appid in pool
    }
    popularity = _popularity_baseline(pool, games)
    assert len(popularity) == 12
    # Порядок убывания обзоров, при равенстве — по appid.
    values = [(games[appid].total_positive or 0, -appid) for appid in popularity]
    assert values == sorted(values, reverse=True)


@pytest.fixture()
def toy_session(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'toy.db').as_posix()}")
    SQLModel.metadata.create_all(engine)

    games = [
        Game(
            appid=1,
            name="Library Action",
            tags="Action, Indie",
            developers="DevA",
            total_positive=100,
            total_negative=10,
            app_type="game",
        ),
        Game(
            appid=2,
            name="Library Indie",
            tags="Indie, RPG",
            developers="DevB",
            total_positive=50,
            total_negative=5,
            app_type="game",
        ),
        Game(
            appid=3,
            name="Library Puzzle",
            tags="Puzzle",
            developers="DevC",
            total_positive=20,
            total_negative=2,
            app_type="game",
        ),
        Game(
            appid=4,
            name="Candidate Action",
            tags="Action, Indie",
            developers="DevA",
            total_positive=200,
            total_negative=10,
            app_type="game",
        ),
        Game(
            appid=5,
            name="Candidate Indie",
            tags="Indie, RPG",
            developers="DevB",
            total_positive=80,
            total_negative=4,
            app_type="game",
        ),
        Game(
            appid=6,
            name="Candidate Puzzle",
            tags="Puzzle",
            developers="DevC",
            total_positive=30,
            total_negative=3,
            app_type="game",
        ),
    ]
    tags = [
        GameTag(appid=1, tag="Action"),
        GameTag(appid=1, tag="Indie"),
        GameTag(appid=2, tag="Indie"),
        GameTag(appid=2, tag="RPG"),
        GameTag(appid=3, tag="Puzzle"),
        GameTag(appid=4, tag="Action"),
        GameTag(appid=4, tag="Indie"),
        GameTag(appid=5, tag="Indie"),
        GameTag(appid=5, tag="RPG"),
        GameTag(appid=6, tag="Puzzle"),
    ]
    user_games = [
        UserGame(
            steam_id="u1",
            appid=appid,
            playtime_forever=600,
            rtime_last_played=1_700_000_000 + appid,
        )
        for appid in (1, 2, 3)
    ]
    prices = [
        PriceHistory(
            appid=appid,
            region="ru",
            initial_price=1000,
            final_price=1000,
            discount_percent=0,
        )
        for appid in range(1, 7)
    ]

    with Session(engine) as session:
        session.add_all(games)
        session.add_all(tags)
        session.add_all(user_games)
        session.add_all(prices)
        session.commit()
        yield session


def _as_pairs(recs):
    return [(game.appid, score) for game, score in recs]


def test_exclude_appids_is_additive_and_none_is_identical(toy_session):
    kwargs = {
        "session": toy_session,
        "steam_id": "u1",
        "selected_appids": [1, 2],
        "selected_tags": [],
        "region": "ru",
        "mode": "selected",
        "limit": 3,
    }
    # Эталон legacy-ранкера: поведение зафиксировано для сравнения.
    legacy = get_recommendations(**kwargs, version="legacy")
    assert legacy, "игрушечный набор должен давать рекомендации"
    assert _as_pairs(legacy) == [(4, 100), (5, 100)]

    baseline = get_recommendations(**kwargs, version="v1")
    assert baseline, "v1 тоже должен давать рекомендации"
    assert _as_pairs(
        get_recommendations(**kwargs, exclude_appids=None, version="v1")
    ) == _as_pairs(baseline)

    excluded = get_recommendations(
        **kwargs, exclude_appids=[4], version="v1"
    )
    assert 4 not in [game.appid for game, _ in excluded]
    assert [game.appid for game, _ in excluded] == [
        appid for appid, _ in _as_pairs(baseline) if appid != 4
    ]


def test_v1_reasons_and_score_are_absolute(toy_session):
    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1, 2],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=3,
        with_reasons=True,
        version="v1",
    )
    # В игрушечном наборе только две игры с ненулевым сходством (4 и 5).
    assert len(recs) == 2
    scores = [score for _, score, _ in recs]
    assert all(0 <= score <= 100 for score in scores)
    # Перцентиль по кандидатам: лучший 100, остальные ниже — не «всегда 100».
    assert scores[0] == 100
    assert min(scores) < 100
    for _, _, reasons in recs:
        assert reasons, "у каждой рекомендации должна быть причина"


def test_v1_drops_junk_and_duplicates(toy_session):
    toy_session.add(
        Game(
            appid=20,
            name="Candidate Demo",
            tags="Action, Indie",
            developers="DevA",
            total_positive=500,
            app_type="demo",
        )
    )
    # Дубль по нормализованному имени: остаётся запись с большим числом обзоров.
    toy_session.add(
        Game(
            appid=21,
            name="Candidate Action Deluxe Edition",
            tags="Action, Indie",
            developers="DevA",
            total_positive=500,
            app_type="game",
        )
    )
    toy_session.commit()

    appids = [
        game.appid
        for game, _ in get_recommendations(
            session=toy_session,
            steam_id="u1",
            selected_appids=[1, 2],
            selected_tags=[],
            region="ru",
            mode="selected",
            limit=12,
            version="v1",
        )
    ]
    assert 20 not in appids
    assert len({4, 21} & set(appids)) == 1


def test_v1_limits_franchise_to_two(toy_session):
    for index, appid in enumerate(range(30, 34)):
        toy_session.add(
            Game(
                appid=appid,
                name=f"Franchise Game {index}",
                tags="Action, Indie",
                developers="DevF",
                total_positive=500 - index,
                app_type="game",
            )
        )
    toy_session.commit()

    appids = [
        game.appid
        for game, _ in get_recommendations(
            session=toy_session,
            steam_id="u1",
            selected_appids=[1, 2],
            selected_tags=[],
            region="ru",
            mode="selected",
            limit=12,
            version="v1",
        )
    ]
    assert len([appid for appid in appids if 30 <= appid <= 33]) <= 2


def test_legacy_ignores_reasons_flag(toy_session):
    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1, 2],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=2,
        with_reasons=True,
        version="legacy",
    )
    assert all(len(rec) == 2 for rec in recs)


def test_exclude_appids_removes_only_requested_games(toy_session):
    # 3 уже куплен, 5 — кандидат. Исключаем только 5.
    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1, 2],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=3,
        exclude_appids=[5],
        version="v1",
    )
    appids = [game.appid for game, _ in recs]
    assert 5 not in appids
    assert 3 not in appids  # купленные исключены и без параметра
    assert 4 in appids


def test_aggregate_queries_counts_held_out_item_as_relevant_not_purchased():
    games = {
        1: GameRow(1, "Held out", "Action", 10, "game"),
        2: GameRow(2, "Owned", "Indie", 20, "game"),
        3: GameRow(3, "Candidate", "Action, Indie", 30, "game"),
    }
    row = _aggregate_queries(
        protocol="sampled",
        steam_id="u1",
        method="v1",
        per_query=[([1, 2, 3], 1)],
        library={1, 2},
        games=games,
    )
    assert row["recall"] == 1.0
    assert row["ndcg"] == 1.0
    # Удержанный позитив (1) не считается «уже купленным», остаётся только 2.
    assert row["purchased_share"] == pytest.approx(1 / 3)
    assert row["hits"] == 1
    assert row["queries"] == 1


def test_default_version_is_v1(toy_session, monkeypatch):
    monkeypatch.delenv("RECS_VERSION", raising=False)
    kwargs = {
        "session": toy_session,
        "steam_id": "u1",
        "selected_appids": [1, 2],
        "selected_tags": [],
        "region": "ru",
        "mode": "selected",
        "limit": 3,
    }
    assert _as_pairs(get_recommendations(**kwargs)) == _as_pairs(
        get_recommendations(**kwargs, version="v1")
    )


def test_v1_scores_are_monotonic(toy_session):
    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1, 2],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=12,
        with_reasons=True,
        version="v1",
    )
    scores = [score for _game, score, _reasons in recs]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == 100


def test_v1_reasons_prefer_specific_tags(toy_session):
    # Action встречается в каталоге часто, Souls-like — только у двух игр.
    for appid in range(100, 120):
        toy_session.add(
            Game(
                appid=appid,
                name=f"Filler {appid}",
                tags="Action",
                total_positive=10,
                total_negative=1,
                app_type="game",
            )
        )
        toy_session.add(GameTag(appid=appid, tag="Action"))
    toy_session.get(Game, 1).tags = "Action, Souls-like"
    toy_session.add(GameTag(appid=1, tag="Souls-like"))
    toy_session.get(Game, 4).tags = "Action, Souls-like"
    toy_session.add(GameTag(appid=4, tag="Souls-like"))
    toy_session.commit()

    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=3,
        with_reasons=True,
        version="v1",
    )
    candidate = next(
        reasons for game, _score, reasons in recs if game.appid == 4
    )
    assert candidate[0] == "Souls-like"


def test_selected_franchise_consumes_one_slot(toy_session):
    toy_session.add(
        Game(
            appid=29,
            name="Franchise Game Selected",
            tags="Action, Indie",
            developers="DevF",
            total_positive=100,
            app_type="game",
        )
    )
    for index, appid in enumerate(range(30, 33)):
        toy_session.add(
            Game(
                appid=appid,
                name=f"Franchise Game {index}",
                tags="Action, Indie",
                developers="DevF",
                total_positive=500 - index,
                app_type="game",
            )
        )
    toy_session.commit()

    appids = [
        game.appid
        for game, _score in get_recommendations(
            session=toy_session,
            steam_id="u1",
            selected_appids=[29],
            selected_tags=[],
            region="ru",
            mode="selected",
            limit=12,
            version="v1",
        )
    ]
    # Выбранная игра уже занимает один слот франшизы, остаётся один.
    assert len([appid for appid in appids if 30 <= appid <= 32]) <= 1


def test_franchise_key_ignores_remaster_developer(toy_session):
    # Ремастер делала другая студия, но для выдачи это та же франшиза.
    toy_session.add(
        Game(
            appid=40,
            name="DARK SOULS III",
            tags="Action, Indie",
            developers="FromSoftware",
            total_positive=100,
            app_type="game",
        )
    )
    for appid, developer in ((41, "QLOC"), (42, "FromSoftware")):
        toy_session.add(
            Game(
                appid=appid,
                name="DARK SOULS: REMASTERED" if appid == 41 else "DARK SOULS II",
                tags="Action, Indie",
                developers=developer,
                total_positive=90,
                app_type="game",
            )
        )
    toy_session.commit()

    appids = [
        game.appid
        for game, _score in get_recommendations(
            session=toy_session,
            steam_id="u1",
            selected_appids=[40],
            selected_tags=[],
            region="ru",
            mode="selected",
            limit=12,
            version="v1",
        )
    ]
    assert len([appid for appid in appids if appid in (41, 42)]) <= 1


def test_v1_content_gate_limits_pool(toy_session, monkeypatch):
    monkeypatch.setenv("RECS_GATE_POOL", "1")
    monkeypatch.delenv("RECS_POP_ALPHA", raising=False)
    recs = get_recommendations(
        session=toy_session,
        steam_id="u1",
        selected_appids=[1, 2],
        selected_tags=[],
        region="ru",
        mode="selected",
        limit=12,
        version="v1",
    )
    assert len(recs) <= 1
