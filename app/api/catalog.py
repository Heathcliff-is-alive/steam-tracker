"""HTTP-эндпоинты каталога.

API-слой отдаёт статистику сервиса; наполнение и обогащение —
в app.services.catalog и app.workers.enrich_worker.
"""

from fastapi import APIRouter
from sqlmodel import Session

from app.db.session import engine
from app.services import catalog

router = APIRouter(prefix="/api/catalog", tags=["Каталог"])


@router.get("/stats")
def get_catalog_stats():
    """Counts по состояниям обогащения, типам и scorable_coverage."""
    with Session(engine) as session:
        return catalog.stats(session).as_dict()
