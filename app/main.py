import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlmodel import SQLModel

from app.api import catalog, prices, user
from app.api import jobs as jobs_api
from app.config import settings
from app.db.migrate import run_migrations
from app.db.session import engine
from app.services import jobs
from app.workers.enrich_worker import start_enrichment_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("app.main")

# Таблицы, состояние которых отдаёт /health.
HEALTH_TABLES = ("game", "gametag", "usergame", "pricehistory", "topseller")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Создаём таблицы в базе данных")
    SQLModel.metadata.create_all(engine)

    logger.info("Запускаем миграции")
    run_migrations()

    # Задачи, оставшиеся активными после рестарта, больше никто не выполняет.
    interrupted = jobs.mark_interrupted()
    if interrupted:
        logger.warning("Помечено interrupted при старте: %s", interrupted)

    logger.info("Запускаем фоновое обогащение")
    start_enrichment_loop()

    yield
    logger.info("Сервер выключается")


app = FastAPI(
    title="Steam Tracker API",
    description="Бэкенд для отслеживания цен и ML-рекомендаций",
    version="1.0.0",
    lifespan=lifespan
)

app.include_router(prices.router)
app.include_router(user.router)
app.include_router(jobs_api.router)
app.include_router(catalog.router)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Логирует method, path, status и duration_ms для каждого запроса."""
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        # Только path, без query string: в нём могут быть ключи и токены.
        logger.info(
            "%s %s -> %s duration_ms=%s",
            request.method,
            request.url.path,
            status_code,
            duration_ms,
        )


@app.get("/health")
def health():
    """Проверка живости: SELECT 1, counts таблиц и последний timestamp топа."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

            counts = {}
            for table in HEALTH_TABLES:
                counts[table] = conn.execute(
                    text(f'SELECT COUNT(*) FROM "{table}"')
                ).scalar_one()

            rows = conn.execute(
                text("SELECT region, MAX(timestamp) FROM topseller GROUP BY region")
            ).all()
            topseller_last_update = {region: last for region, last in rows}
    except Exception as exc:
        logger.exception("Health check failed")
        return JSONResponse(
            status_code=503,
            content={"detail": f"Database health check failed: {exc}"},
        )

    return {
        "status": "ok",
        "database": "ok",
        "counts": counts,
        "topseller_last_update": topseller_last_update,
    }


@app.get("/")
def read_root():
    return {
        "status": "ok",
        "message": "API работает! Добро пожаловать в Steam Tracker.",
        "database": settings.DATABASE_URL
    }
