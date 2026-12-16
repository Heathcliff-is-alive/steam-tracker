import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, text
from sqlmodel import Session, select

from app.core.ml_engine import get_recommendations
from app.core.steam_api import create_http_session, fetch_steam_price, fetch_top_sellers
from app.db.models import Game, PriceHistory, RecommendationEvent, TopSeller
from app.db.session import (
    cache_get,
    cache_invalidate_prefix,
    cache_set,
    get_session,
)
from app.services.top import refresh_top

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/prices", tags=["Цены"])
SessionDep = Annotated[Session, Depends(get_session)]

# Один SQL: TopSeller ⋈ Game ⋈ последняя PriceHistory региона (ROW_NUMBER).
SAVED_TOP_QUERY = text("""
    SELECT
        t.position,
        g.appid,
        g.name,
        g.header_image,
        p.initial_price,
        p.final_price,
        p.discount_percent
    FROM topseller AS t
    JOIN game AS g ON g.appid = t.appid
    JOIN (
        SELECT
            appid,
            initial_price,
            final_price,
            discount_percent,
            ROW_NUMBER() OVER (
                PARTITION BY appid ORDER BY id DESC
            ) AS rn
        FROM pricehistory
        WHERE region = :region
    ) AS p ON p.appid = t.appid AND p.rn = 1
    WHERE t.region = :region AND p.final_price != -1
    ORDER BY t.position
""")


def _saved_cache_key(region: str) -> str:
    return f"prices:{region}:saved"


def _last_update_cache_key(region: str) -> str:
    return f"prices:{region}:last-update"


def _invalidate_region_cache(region: str) -> None:
    """Сбрасывает кэш чтения региона после записи цен/топа."""
    cache_invalidate_prefix(f"prices:{region}:")


# Догрузка цен в request path /recommend: 4 воркера и общий лимитер Steam
# (0,2 с) дают около 3 с на 12 отсутствующих цен; ошибки кэшируются на 10 минут.
PRICE_FETCH_TIMEOUT = 6.0
PRICE_FETCH_WORKERS = 4
PRICE_FAIL_TTL_SECONDS = 600.0


def _price_fail_key(appid: int, region: str) -> str:
    return f"price-fail:{region}:{appid}"


def _price_info_from_row(price_row: PriceHistory | None) -> dict | None:
    """``price_data`` из сохранённого наблюдения или None, если его нет."""
    if price_row is None:
        return None
    if price_row.final_price == -2:
        return {"status": "coming_soon", "message": "Скоро"}
    if price_row.final_price == -1:
        return {"status": "unavailable", "message": "Недоступно в регионе"}
    if price_row.final_price == 0:
        return {"status": "free", "message": "Бесплатно"}
    return {
        "status": "success",
        "initial": price_row.initial_price,
        "final": price_row.final_price,
        "discount": price_row.discount_percent,
    }


def _price_info_from_data(price_data: dict) -> dict:
    """price_data для ответа из результата appdetails."""
    status = price_data.get("status")
    if status == "success":
        return {
            "status": "success",
            "initial": price_data["initial"],
            "final": price_data["final"],
            "discount": price_data["discount"],
        }
    if status == "free":
        return {"status": "free", "message": "Бесплатно"}
    if status == "coming_soon":
        return {"status": "coming_soon", "message": "Скоро"}
    if status == "unavailable":
        return {"status": "unavailable", "message": "Недоступно в регионе"}
    if status == "error":
        # Детали ошибки Steam не показываются: клиенту важно только отсутствие цены.
        return {"status": "unknown", "message": "Цена временно недоступна"}
    return {
        "status": "unknown",
        "message": price_data.get("message") or "Цена временно недоступна",
    }


def _save_price_observation(
    session: Session,
    appid: int,
    region: str,
    price_data: dict,
) -> None:
    """Сохраняет последнее наблюдение цены для региона.

    Ошибки сети не сохраняются, иначе «нет цены» закрепилось бы в БД.
    """
    if price_data.get("status") == "error":
        return

    session.exec(
        delete(PriceHistory).where(
            PriceHistory.appid == appid,
            PriceHistory.region == region,
        )
    )

    db_game = session.get(Game, appid)
    header_image = price_data.get("header_image")
    if db_game is None:
        db_game = Game(
            appid=appid,
            name=price_data.get("name") or f"Игра {appid}",
            header_image=header_image,
        )
    elif header_image and not db_game.header_image:
        db_game.header_image = header_image
    session.add(db_game)

    status = price_data.get("status")
    if status == "success":
        row = PriceHistory(
            appid=appid,
            region=region,
            initial_price=price_data["initial"],
            final_price=price_data["final"],
            discount_percent=price_data["discount"],
        )
    elif status == "free":
        row = PriceHistory(
            appid=appid, region=region,
            initial_price=0, final_price=0, discount_percent=0,
        )
    elif status == "coming_soon":
        row = PriceHistory(
            appid=appid, region=region,
            initial_price=0, final_price=-2, discount_percent=0,
        )
    else:  # unavailable
        row = PriceHistory(
            appid=appid, region=region,
            initial_price=-1, final_price=-1, discount_percent=0,
        )
    session.add(row)


def _latest_price_rows(
    session: Session, appids: list[int], region: str
) -> dict[int, PriceHistory]:
    """Последнее наблюдение региона для каждого appid — одним запросом."""
    if not appids:
        return {}
    rows = session.exec(
        select(PriceHistory)
        .where(
            PriceHistory.appid.in_(appids),
            PriceHistory.region == region,
        )
        .order_by(PriceHistory.id.desc())
    ).all()

    latest: dict[int, PriceHistory] = {}
    for row in rows:
        latest.setdefault(row.appid, row)
    return latest


def _fetch_missing_prices(appids: list[int], region: str) -> dict[int, dict]:
    """Параллельно догружает цены из Steam с ограничением воркеров.

    Неудачные appid кэшируются на ``PRICE_FAIL_TTL_SECONDS``: повторный клик
    не должен снова ждать Steam.
    """
    wanted = [
        appid for appid in appids
        if cache_get(_price_fail_key(appid, region)) is None
    ]
    if not wanted:
        return {}

    results: dict[int, dict] = {}
    http = create_http_session(pool_maxsize=PRICE_FETCH_WORKERS)
    try:
        with ThreadPoolExecutor(max_workers=PRICE_FETCH_WORKERS) as pool:
            futures = {
                pool.submit(
                    fetch_steam_price,
                    appid,
                    region,
                    timeout=PRICE_FETCH_TIMEOUT,
                    session=http,
                ): appid
                for appid in wanted
            }
            for future in as_completed(futures):
                appid = futures[future]
                try:
                    price_data = future.result()
                except Exception:
                    logger.warning(
                        "Догрузка цены не удалась: appid=%s region=%s",
                        appid,
                        region,
                        exc_info=True,
                    )
                    cache_set(
                        _price_fail_key(appid, region),
                        True,
                        ttl=PRICE_FAIL_TTL_SECONDS,
                    )
                    continue
                if price_data.get("status") == "error":
                    cache_set(
                        _price_fail_key(appid, region),
                        True,
                        ttl=PRICE_FAIL_TTL_SECONDS,
                    )
                results[appid] = price_data
    finally:
        http.close()
    return results


# READ-эндпоинты (для фронтенда)

@router.get("/last-update/{region}")
def get_last_update_time(region: str, session: SessionDep):
    cache_key = _last_update_cache_key(region)
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    stmt = select(func.max(TopSeller.timestamp)).where(TopSeller.region == region)
    result = session.exec(stmt).first()
    payload = {"last_update": result.isoformat() if result else None}
    cache_set(cache_key, payload)
    return payload


@router.get("/saved/{region}")
def get_saved_top(region: str, session: SessionDep):
    cache_key = _saved_cache_key(region)
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    rows = session.execute(SAVED_TOP_QUERY, {"region": region}).mappings().all()
    payload = {"games": [dict(row) for row in rows]}
    cache_set(cache_key, payload)
    return payload


# WRITE-эндпоинты (парсинг и сохранение)

@router.get("/fetch/{appid}")
def fetch_and_save_price(appid: int, session: SessionDep, region: str = "ru"):
    price_data = fetch_steam_price(appid, region)

    if price_data["status"] == "error":
        raise HTTPException(status_code=400, detail=price_data["message"])

    _save_price_observation(session, appid, region, price_data)
    session.commit()
    _invalidate_region_cache(region)

    if price_data["status"] == "free":
        return {"status": "info", "message": "Бесплатно", "price": 0}
    if price_data["status"] == "coming_soon":
        return {"status": "info", "message": price_data["message"]}
    if price_data["status"] == "unavailable":
        return {"status": "warning", "message": price_data["message"]}
    return {"status": "success", "message": "Сохранено"}


@router.get("/top/{region}")
def get_top_sellers(region: str = "ru"):
    games = fetch_top_sellers(region, limit=120)
    if not games:
        raise HTTPException(status_code=400, detail="Не удалось спарсить Топ Steam.")
    return {"status": "success", "games": games}


@router.post("/top/{region}/refresh")
def refresh_top_endpoint(region: str, session: SessionDep):
    """Синхронно обновляет топ региона одним снапшотом search/results."""
    result = refresh_top(session, region)
    if result.total == 0:
        raise HTTPException(
            status_code=502, detail="Не удалось получить топ Steam."
        )
    return {
        "status": "success",
        "region": result.region,
        "total": result.total,
        "priced": result.priced,
        "free": result.free,
        "coming_soon": result.coming_soon,
        "unavailable": result.unavailable,
        "duration_ms": result.duration_ms,
    }


@router.post("/top/{region}/save", deprecated=True)
def save_top_sellers(region: str, games_data: list[dict], session: SessionDep):
    """Устаревший эндпоинт; используйте POST /api/prices/top/{region}/refresh."""
    session.exec(delete(TopSeller).where(TopSeller.region == region))

    for index, game in enumerate(games_data):
        db_game = session.get(Game, game["appid"])
        if not db_game:
            db_game = Game(appid=game["appid"], name=game["name"])
            session.add(db_game)

        session.add(TopSeller(appid=game["appid"], region=region, position=index + 1))

    session.commit()
    _invalidate_region_cache(region)
    return {"status": "success", "message": f"Топ для {region} сохранен."}


# ML-рекомендации

class MLRequest(BaseModel):
    selected_appids: list[int]
    selected_tags: list[str]
    region: str = "ru"
    steam_id: str | None = None
    mode: str = "selected"


@router.post("/recommend")
def recommend_games(request: MLRequest, session: SessionDep):
    recs = get_recommendations(
        session=session,
        steam_id=request.steam_id,
        selected_appids=request.selected_appids,
        selected_tags=request.selected_tags,
        region=request.region,
        mode=request.mode,
        limit=12,
        with_reasons=True,
    )

    # legacy-ранкер возвращает пару, v1 — пару с причинами.
    pairs = [rec if len(rec) == 3 else (*rec, []) for rec in recs]
    appids = [game.appid for game, _score, _reasons in pairs]

    price_rows = _latest_price_rows(session, appids, request.region)
    missing = [appid for appid in dict.fromkeys(appids) if appid not in price_rows]
    fetched = _fetch_missing_prices(missing, request.region)

    if fetched:
        for appid, price_data in fetched.items():
            _save_price_observation(session, appid, request.region, price_data)

    result = []
    for game, score, reasons in pairs:
        price_info = _price_info_from_row(price_rows.get(game.appid))
        if price_info is None:
            price_info = _price_info_from_data(
                fetched.get(game.appid)
                or {"status": "error", "message": "Цена временно недоступна"}
            )

        result.append({
            "appid": game.appid,
            "name": game.name,
            "score": score,
            "reasons": reasons,
            "header_image": game.header_image,
            "price_data": price_info,
        })

    # Commit после сборки ответа: expire_on_commit иначе даст SELECT на каждую
    # Game при чтении name/header_image.
    if fetched:
        session.commit()
        _invalidate_region_cache(request.region)

    return {"recommendations": result}


class RecommendationEventRequest(BaseModel):
    steam_id: str | None = None
    appid: int
    event_type: str = "show"
    rank: int | None = None
    query_key: str | None = None


@router.post("/recommend/event")
def record_recommendation_event(
    request: RecommendationEventRequest,
    session: SessionDep,
):
    """Запись события показа/клика/скрытия рекомендации (ранкер события не читает)."""
    event_type = request.event_type.strip().lower()
    if event_type not in {"show", "click", "hide"}:
        raise HTTPException(
            status_code=400,
            detail="event_type должен быть show, click или hide",
        )
    if request.rank is not None and request.rank < 1:
        raise HTTPException(status_code=400, detail="rank должен быть >= 1")
    if session.get(Game, request.appid) is None:
        raise HTTPException(status_code=404, detail="Игра не найдена")

    event = RecommendationEvent(
        steam_id=request.steam_id,
        appid=request.appid,
        event_type=event_type,
        rank=request.rank,
        query_key=request.query_key,
    )
    session.add(event)
    session.commit()
    session.refresh(event)
    return {"status": "ok", "id": event.id}