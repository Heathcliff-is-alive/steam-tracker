import logging
import time
from dataclasses import dataclass

from sqlalchemy import delete
from sqlmodel import Session, select

from app.core.steam_api import fetch_top_snapshot, header_image_rank
from app.db.models import Game, PriceHistory, TopSeller
from app.db.session import cache_invalidate_prefix, engine

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TopRefreshResult:
    region: str
    total: int
    priced: int
    free: int
    coming_soon: int
    unavailable: int
    duration_ms: int


def refresh_top(session: Session, region: str, limit: int = 100) -> TopRefreshResult:
    """Обновляет топ региона одним снапшотом search/results.

    Одна транзакция: upsert Game, замена PriceHistory и TopSeller для региона.
    Сетевой вызов выполняется до открытия записи.
    """
    started = time.perf_counter()

    snapshot = fetch_top_snapshot(region, limit)
    if not snapshot:
        duration_ms = round((time.perf_counter() - started) * 1000)
        logger.warning("Топ не получен: region=%s", region)
        return TopRefreshResult(region, 0, 0, 0, 0, 0, duration_ms)

    # Защита от дублей appid: unique-индексы topseller не допускают повторов.
    unique: list[dict] = []
    seen: set[int] = set()
    for item in snapshot:
        if item["appid"] in seen:
            continue
        seen.add(item["appid"])
        unique.append(item)

    appids = [item["appid"] for item in unique]
    existing = {
        game.appid: game
        for game in session.exec(select(Game).where(Game.appid.in_(appids))).all()
    }

    for item in unique:
        game = existing.get(item["appid"])
        if game is None:
            session.add(
                Game(
                    appid=item["appid"],
                    name=item["name"],
                    header_image=item.get("header_image"),
                )
            )
        else:
            game.name = item["name"] or game.name
            # search/results отдаёт только мелкую капсулу 231x87. Не затираем
            # крупную обложку, полученную из appdetails (обогащение).
            incoming = item.get("header_image")
            if incoming and header_image_rank(incoming) >= header_image_rank(
                game.header_image
            ):
                game.header_image = incoming

    # Сначала фиксируем игры в рамках транзакции — на них ссылается FK.
    session.flush()

    session.exec(delete(PriceHistory).where(PriceHistory.region == region))
    session.exec(delete(TopSeller).where(TopSeller.region == region))

    for position, item in enumerate(unique, start=1):
        session.add(
            PriceHistory(
                appid=item["appid"],
                region=region,
                initial_price=item["initial_price"],
                final_price=item["final_price"],
                discount_percent=item["discount_percent"],
            )
        )
        session.add(
            TopSeller(
                appid=item["appid"],
                region=region,
                position=position,
            )
        )

    session.commit()

    # Кэш чтения региона устарел: /saved и /last-update должны увидеть новые
    # цены сразу, а не через 30 секунд TTL.
    cache_invalidate_prefix(f"prices:{region}:")

    statuses = [item["status"] for item in unique]
    duration_ms = round((time.perf_counter() - started) * 1000)
    result = TopRefreshResult(
        region=region,
        total=len(unique),
        priced=statuses.count("priced"),
        free=statuses.count("free"),
        coming_soon=statuses.count("coming_soon"),
        unavailable=statuses.count("unavailable"),
        duration_ms=duration_ms,
    )
    logger.info(
        "Топ обновлён: region=%s total=%s priced=%s free=%s "
        "coming_soon=%s unavailable=%s duration_ms=%s",
        result.region,
        result.total,
        result.priced,
        result.free,
        result.coming_soon,
        result.unavailable,
        result.duration_ms,
    )
    return result


def refresh_top_task(progress, region: str) -> dict:
    """Job-обёртка над refresh_top: открывает собственную сессию.

    Выполняется в потоке пула задач, поэтому не использует request-scoped
    сессию FastAPI.
    """
    progress(message=f"Запрашиваем топ региона {region}")
    with Session(engine) as session:
        result = refresh_top(session, region)

    if result.total == 0:
        raise RuntimeError("Не удалось получить топ Steam")

    progress(
        progress=result.total,
        total=result.total,
        message=f"Обновлено игр: {result.total}",
    )
    return {
        "region": result.region,
        "total": result.total,
        "priced": result.priced,
        "free": result.free,
        "coming_soon": result.coming_soon,
        "unavailable": result.unavailable,
        "duration_ms": result.duration_ms,
    }
