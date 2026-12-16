from types import SimpleNamespace

import pytest
from sqlmodel import Session, delete, select

APPIDS = [991000001, 991000002, 991000003]


@pytest.fixture()
def price_db(temp_database):
    """Временная БД с тремя играми без цен; кэши очищаются между тестами."""
    import app.db.models  # noqa: F401 - регистрирует таблицы
    from app.db.models import Game, PriceHistory
    from app.db.session import cache_clear, engine

    cache_clear()

    def cleanup():
        with Session(engine) as session:
            session.exec(delete(PriceHistory).where(PriceHistory.appid.in_(APPIDS)))
            session.exec(delete(Game).where(Game.appid.in_(APPIDS)))
            session.commit()

    cleanup()
    with Session(engine) as session:
        for appid in APPIDS:
            session.add(Game(appid=appid, name=f"Rec {appid}"))
        session.commit()

    yield

    cleanup()
    cache_clear()


def _fake_recommendations(**kwargs):
    return [
        (SimpleNamespace(appid=appid, name=f"Rec {appid}", header_image=None), 0.9, ["tag"])
        for appid in APPIDS
    ]


def _client(monkeypatch, fetch):
    from fastapi.testclient import TestClient

    import app.api.prices as prices_api
    from app.main import app

    monkeypatch.setattr(prices_api, "get_recommendations", _fake_recommendations)
    monkeypatch.setattr(prices_api, "fetch_steam_price", fetch)
    return TestClient(app)


def _recommend(client):
    response = client.post(
        "/api/prices/recommend",
        json={"selected_appids": [1], "selected_tags": ["Action"], "region": "ru"},
    )
    assert response.status_code == 200
    return response.json()["recommendations"]


def test_recommend_backfills_missing_price_and_persists(price_db, monkeypatch):
    from app.db.models import PriceHistory
    from app.db.session import engine

    calls: list[int] = []

    def fake_fetch(appid, region="ru", *, timeout=35, session=None):
        calls.append(appid)
        return {
            "status": "success",
            "name": f"Rec {appid}",
            "header_image": None,
            "initial": 1000_00,
            "final": 500_00,
            "discount": 50,
        }

    client = _client(monkeypatch, fake_fetch)

    recs = _recommend(client)
    assert sorted(calls) == sorted(APPIDS)
    assert all(rec["price_data"]["status"] == "success" for rec in recs)
    assert all(rec["price_data"]["final"] == 500_00 for rec in recs)

    with Session(engine) as session:
        rows = session.exec(
            select(PriceHistory).where(PriceHistory.appid.in_(APPIDS))
        ).all()
    assert len(rows) == len(APPIDS)

    # Второй запрос не должен снова ходить в Steam.
    calls.clear()
    recs_again = _recommend(client)
    assert calls == []
    assert all(rec["price_data"]["final"] == 500_00 for rec in recs_again)


def test_recommend_uses_saved_price_and_maps_unavailable(price_db, monkeypatch):
    from app.db.models import PriceHistory
    from app.db.session import engine

    with Session(engine) as session:
        session.add(
            PriceHistory(
                appid=APPIDS[0],
                region="ru",
                initial_price=2000_00,
                final_price=1000_00,
                discount_percent=50,
            )
        )
        session.add(
            PriceHistory(
                appid=APPIDS[1],
                region="ru",
                initial_price=-1,
                final_price=-1,
                discount_percent=0,
            )
        )
        session.commit()

    calls: list[int] = []

    def fake_fetch(appid, region="ru", *, timeout=35, session=None):
        calls.append(appid)
        return {"status": "error", "message": "Ошибка сети."}

    client = _client(monkeypatch, fake_fetch)
    recs = {rec["appid"]: rec for rec in _recommend(client)}

    # Сохранённая цена отдаётся без сети, -1 — «недоступно в регионе».
    assert recs[APPIDS[0]]["price_data"]["status"] == "success"
    assert recs[APPIDS[1]]["price_data"]["status"] == "unavailable"
    assert calls == [APPIDS[2]]


def test_recommend_price_failure_is_cached(price_db, monkeypatch):
    calls: list[int] = []

    def fake_fetch(appid, region="ru", *, timeout=35, session=None):
        calls.append(appid)
        return {"status": "error", "message": "Ошибка сети."}

    client = _client(monkeypatch, fake_fetch)

    recs = _recommend(client)
    assert all(rec["price_data"]["status"] == "unknown" for rec in recs)
    assert all("Цена" in rec["price_data"]["message"] for rec in recs)
    assert len(calls) == len(APPIDS)

    calls.clear()
    _recommend(client)
    assert calls == []
