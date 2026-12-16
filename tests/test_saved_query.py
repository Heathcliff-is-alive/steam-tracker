"""Сохранённые запросы: /saved одним SQL-запросом, эталонное сравнение и кэш."""

import json

from sqlalchemy import event
from sqlmodel import Session, select

from app.db.models import Game, PriceHistory, TopSeller
from app.db.session import cache_clear, engine


def _legacy_saved_top(session: Session, region: str) -> dict:
    """Прежняя реализация (N+1) — эталон ответа для сравнения."""
    top_rows = session.exec(
        select(TopSeller)
        .where(TopSeller.region == region)
        .order_by(TopSeller.position)
    ).all()

    if not top_rows:
        return {"games": []}

    result = []
    for row in top_rows:
        game = session.get(Game, row.appid)
        if not game:
            continue

        price = session.exec(
            select(PriceHistory)
            .where(
                PriceHistory.appid == row.appid,
                PriceHistory.region == region,
            )
            .order_by(PriceHistory.id.desc())
            .limit(1)
        ).first()

        if not price or price.final_price == -1:
            continue

        result.append(
            {
                "position": row.position,
                "appid": game.appid,
                "name": game.name,
                "header_image": game.header_image,
                "initial_price": price.initial_price,
                "final_price": price.final_price,
                "discount_percent": price.discount_percent,
            }
        )

    return {"games": result}


def _client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


def _count_queries(call) -> tuple[object, list[str]]:
    statements: list[str] = []

    def recorder(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", recorder)
    try:
        response = call()
    finally:
        event.remove(engine, "before_cursor_execute", recorder)

    return response, statements


def test_saved_matches_legacy_json():
    cache_clear()
    client = _client()

    response = client.get("/api/prices/saved/ru")
    assert response.status_code == 200

    with Session(engine) as session:
        legacy = _legacy_saved_top(session, "ru")

    # Ответ не изменился: сравнение без учёта порядка ключей.
    assert response.json() == legacy
    assert json.dumps(response.json(), sort_keys=True) == json.dumps(
        legacy, sort_keys=True
    )


def test_saved_uses_exactly_one_sql_query():
    cache_clear()
    client = _client()

    response, statements = _count_queries(
        lambda: client.get("/api/prices/saved/ru")
    )

    assert response.status_code == 200
    assert len(statements) == 1, statements
    assert "topseller" in statements[0].lower()
    assert "row_number()" in statements[0].lower()


def test_saved_cache_hit_skips_database():
    cache_clear()
    client = _client()

    first = client.get("/api/prices/saved/ru")
    assert first.status_code == 200

    second, statements = _count_queries(
        lambda: client.get("/api/prices/saved/ru")
    )

    assert second.status_code == 200
    assert statements == []
    assert second.json() == first.json()


def test_last_update_cache_hit_skips_database():
    cache_clear()
    client = _client()

    first = client.get("/api/prices/last-update/ru")
    assert first.status_code == 200

    second, statements = _count_queries(
        lambda: client.get("/api/prices/last-update/ru")
    )

    assert second.status_code == 200
    assert statements == []
    assert second.json() == first.json()


def test_refresh_top_keeps_large_header(monkeypatch):
    """search/results отдаёт капсулу 231x87 — она не должна затирать header.jpg."""
    region = "imgtest"
    appid = 987654
    big = (
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        "steam/apps/730/abc/header.jpg?t=1"
    )
    small = (
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        "steam/apps/730/def/capsule_231x87.jpg?t=1"
    )

    with Session(engine) as session:
        session.merge(Game(appid=appid, name="Image Test", header_image=big))
        session.commit()

    import app.services.top as top_service

    monkeypatch.setattr(
        top_service,
        "fetch_top_snapshot",
        lambda region, limit: [
            {
                "appid": appid,
                "name": "Image Test",
                "header_image": small,
                "initial_price": 0,
                "final_price": 0,
                "discount_percent": 0,
                "status": "free",
            }
        ],
    )
    with Session(engine) as session:
        top_service.refresh_top(session, region)

    with Session(engine) as session:
        game = session.get(Game, appid)
        assert game is not None
        assert game.header_image == big


def test_refresh_top_invalidates_saved_cache(monkeypatch):
    cache_clear()
    client = _client()
    region = "cachetest"

    def snapshot(final_price: int):
        return [
            {
                "appid": 730,
                "name": "Counter-Strike 2",
                "header_image": None,
                "initial_price": 199900,
                "final_price": final_price,
                "discount_percent": 0,
                "status": "priced",
            }
        ]

    import app.services.top as top_service

    monkeypatch.setattr(
        top_service, "fetch_top_snapshot", lambda region, limit: snapshot(99900)
    )
    with Session(engine) as session:
        top_service.refresh_top(session, region)

    first = client.get(f"/api/prices/saved/{region}")
    assert first.status_code == 200
    assert first.json()["games"][0]["final_price"] == 99900

    # Меняем цену в обход refresh_top — ответ должен остаться из кэша.
    with Session(engine) as session:
        price = session.exec(
            select(PriceHistory)
            .where(
                PriceHistory.appid == 730,
                PriceHistory.region == region,
            )
            .order_by(PriceHistory.id.desc())
            .limit(1)
        ).first()
        assert price is not None
        price.final_price = 55500
        session.add(price)
        session.commit()

    cached = client.get(f"/api/prices/saved/{region}")
    assert cached.json()["games"][0]["final_price"] == 99900

    # Обновление топа сбрасывает кэш: сразу видна новая цена.
    monkeypatch.setattr(
        top_service, "fetch_top_snapshot", lambda region, limit: snapshot(77700)
    )
    with Session(engine) as session:
        top_service.refresh_top(session, region)

    fresh = client.get(f"/api/prices/saved/{region}")
    assert fresh.json()["games"][0]["final_price"] == 77700
