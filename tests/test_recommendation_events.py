"""Лог событий рекомендаций (показ/клик/скрытие).

Ранкер события не читает; они нужны для будущей оценки и онлайн-обучения.
"""

from sqlmodel import Session, select

from app.db.models import Game, RecommendationEvent


def test_recommendation_event_endpoint():
    from fastapi.testclient import TestClient

    from app.db.migrate import run_migrations
    from app.db.session import engine
    from app.main import app

    run_migrations()
    with Session(engine) as session:
        appid = session.exec(select(Game.appid).limit(1)).first()

    client = TestClient(app)
    response = client.post(
        "/api/prices/recommend/event",
        json={
            "steam_id": "u1",
            "appid": appid,
            "event_type": "click",
            "rank": 1,
            "query_key": "test",
        },
    )
    assert response.status_code == 200
    event_id = response.json()["id"]
    assert isinstance(event_id, int)

    with Session(engine) as session:
        event = session.get(RecommendationEvent, event_id)
        assert event is not None
        assert event.event_type == "click"
        assert event.appid == appid

    assert (
        client.post(
            "/api/prices/recommend/event",
            json={"appid": appid, "event_type": "purchase"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/prices/recommend/event",
            json={"appid": 999_999_999, "event_type": "show"},
        ).status_code
        == 404
    )


def test_recommendation_event_table_created_by_migration():
    from app.db.migrate import run_migrations
    from app.db.session import engine

    run_migrations()
    with engine.connect() as conn:
        tables = {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        indexes = {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
    assert "recommendationevent" in tables
    assert "ix_recommendationevent_steam_created" in indexes
