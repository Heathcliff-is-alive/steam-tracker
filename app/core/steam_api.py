import json
import logging
import re
import threading
import time
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


class SteamError(Exception):
    """Доменная ошибка клиента Steam (сеть, 429, неожиданный ответ)."""


class SteamAuthError(SteamError):
    """Steam отклонил API-ключ (HTTP 401/403): ключ отозван или неверен."""


class SteamRateLimiter:
    """Глобальный ограничитель темпа запросов к Steam (защита от бана по IP)."""

    def __init__(self, min_interval: float = 0.35, cooldown: float = 60.0):
        self.min_interval = min_interval
        self.cooldown = cooldown
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self):
        with self._lock:
            now = time.time()
            if now < self._next_allowed:
                time.sleep(self._next_allowed - now)
                now = time.time()
            self._next_allowed = max(now, self._next_allowed) + self.min_interval

    def backoff(self, seconds: float = 0.0):
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.time() + (seconds or self.cooldown))


_store_limiter = SteamRateLimiter(min_interval=0.2)
# WebAPI (GetOwnedGames, достижения, отзывы): общий лимитер 4 req/s.
_webapi_limiter = SteamRateLimiter(min_interval=0.25)

# Признаки страницы возрастного ограничения в HTML магазина.
AGE_GATE_MARKERS = ("agecheck", "age_gate", "app_agegate", "age gate")


def retry_after_seconds(response, default: float = 60.0) -> float:
    """Retry-After из ответа Steam или значение по умолчанию."""
    raw = response.headers.get("Retry-After") if response is not None else None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def create_http_session(pool_maxsize: int = 16) -> requests.Session:
    """Session с переиспользованием соединений и общим User-Agent."""
    session = requests.Session()
    adapter = HTTPAdapter(
        pool_connections=pool_maxsize,
        pool_maxsize=pool_maxsize,
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.setdefault("User-Agent", DEFAULT_USER_AGENT)
    return session


def webapi_wait() -> None:
    """Единая точка ожидания лимита для WebAPI-вызовов."""
    _webapi_limiter.wait()


def webapi_backoff(seconds: float | None = None) -> None:
    _webapi_limiter.backoff(seconds or 0.0)


def fetch_steam_price(
    appid: int,
    region: str = "ru",
    *,
    timeout: float = 35,
    session: requests.Session | None = None,
):
    """Цена из appdetails. timeout уменьшают в request path рекомендаций."""
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&cc={region}"
    _store_limiter.wait()
    http = session or requests

    try:
        response = http.get(url, timeout=timeout)
        if response.status_code == 429:
            _store_limiter.backoff()
            return {"status": "error", "message": "Steam временно ограничил запросы (429). Попробуйте позже."}
        data = response.json()
    except (requests.RequestException, ValueError):
        logger.warning("Цена недоступна: appid=%s (ошибка сети/JSON)", appid)
        return {"status": "error", "message": "Ошибка сети."}

    if not data or str(appid) not in data:
        return {"status": "error", "message": "Ошибка соединения со Steam API."}

    if not data[str(appid)]["success"]:
        return {"status": "unavailable", "name": f"Игра (AppID {appid})", "message": "Недоступна"}

    game_data = data[str(appid)]["data"]

    # Принимаем только игры и DLC; серверы, SDK и софт отсекаются.
    if game_data.get("type") not in ["game", "dlc"]:
        return {
            "status": "unavailable",
            "name": game_data.get("name", "Неизвестно"),
            "message": f"Не является игрой (Тип: {game_data.get('type')})"
        }

    game_name = game_data.get("name", "Неизвестно")
    header_image = game_data.get("header_image", "")

    # 1. Платная игра или DLC с ценой
    if "price_overview" in game_data:
        price_info = game_data["price_overview"]
        return {
            "status": "success",
            "name": game_name,
            "header_image": header_image,
            "initial": price_info["initial"],
            "final": price_info["final"],
            "discount": price_info["discount_percent"]
        }

    # 2. Бесплатная игра
    if game_data.get("is_free"):
        return {
            "status": "free",
            "name": game_name,
            "header_image": header_image,
            "message": "Бесплатная игра"
        }

    # 3. Предзаказ (Coming Soon)
    release_date = game_data.get("release_date", {})
    if release_date.get("coming_soon"):
        return {
            "status": "coming_soon",
            "name": game_name,
            "header_image": header_image,
            "message": f"Игра еще не вышла. Ожидаемая дата: {release_date.get('date', 'неизвестна')}."
        }

    # 4. Недоступна в регионе
    return {
        "status": "unavailable",
        "name": game_name,
        "header_image": header_image,
        "message": "Недоступна в регионе"
    }


def _parse_review(summary) -> tuple[str | None, int | None, int | None]:
    """Возвращает (review_score_desc, total_positive, total_negative)."""
    if summary is None:
        return None, None, None

    tooltip = summary.get("data-tooltip-html") or ""
    desc = tooltip.split("<br>")[0].strip() or summary.get_text(" ", strip=True) or None

    match = re.search(r"(\d+)%\s+of\s+the\s+([\d,]+)\s+user reviews", tooltip)
    if not match:
        return desc, None, None

    percent = int(match.group(1))
    total = int(match.group(2).replace(",", ""))
    positive = round(total * percent / 100)
    return desc, positive, total - positive


def _parse_release_year(row) -> int | None:
    released = row.select_one(".search_released")
    if released is None:
        return None
    match = re.search(r"\b(19|20)\d{2}\b", released.get_text(" ", strip=True))
    return int(match.group(0)) if match else None


def _parse_row(row) -> dict | None:
    appid_raw = row.get("data-ds-appid")
    title = row.select_one("span.title")
    if not appid_raw or title is None:
        return None

    try:
        # У наборов data-ds-appid может быть списком — берём первый appid.
        appid = int(str(appid_raw).split(",")[0])
    except ValueError:
        return None

    name = title.get_text(" ", strip=True)
    if not name:
        return None

    image = row.select_one(".search_capsule img")
    header_image = image.get("src") if image else None

    # По умолчанию — «скоро выйдет» (нет блока цены).
    final_price = -2
    initial_price = 0
    discount_percent = 0
    status = "coming_soon"

    combined = row.select_one(".search_price_discount_combined")
    if combined is not None:
        final_label_el = row.select_one(".discount_final_price")
        final_label = (
            final_label_el.get_text(" ", strip=True) if final_label_el else ""
        )
        raw_final = combined.get("data-price-final")

        if final_label.lower() == "free":
            # У free-to-play игр может быть ненулевой data-price-final — текст «Free» важнее.
            final_price = 0
            status = "free"
        elif raw_final is None:
            final_price = -1
            status = "unavailable"
        else:
            try:
                final_price = int(raw_final)
            except ValueError:
                final_price = -1
                status = "unavailable"
            else:
                if final_price == 0:
                    status = "free"
                else:
                    status = "priced"
                    discount_block = row.select_one(".discount_block")
                    if discount_block is not None:
                        try:
                            discount_percent = int(
                                discount_block.get("data-discount") or 0
                            )
                        except ValueError:
                            discount_percent = 0
                    if 0 < discount_percent < 100:
                        initial_price = round(
                            final_price / (1 - discount_percent / 100)
                        )
                    else:
                        initial_price = final_price

    review_desc, total_positive, total_negative = _parse_review(
        row.select_one(".search_review_summary")
    )

    return {
        "appid": appid,
        "name": name,
        "header_image": header_image,
        "final_price": final_price,
        "initial_price": initial_price,
        "discount_percent": discount_percent,
        "release_year": _parse_release_year(row),
        "review_score_desc": review_desc,
        "total_positive": total_positive,
        "total_negative": total_negative,
        "status": status,
    }


def parse_top_snapshot_html(html: str) -> list[dict]:
    """Парсит results_html из search/results в снапшот топа."""
    soup = BeautifulSoup(html, "html.parser")
    snapshot = []
    for row in soup.select("a.search_result_row"):
        parsed = _parse_row(row)
        if parsed is not None:
            snapshot.append(parsed)
    return snapshot


def fetch_top_snapshot(region: str = "us", limit: int = 100) -> list[dict]:
    """Один запрос search/results: позиции, названия, картинки, цены, рейтинги."""
    url = (
        "https://store.steampowered.com/search/results/"
        f"?query&start=0&count={limit}&dynamic_data=&sort_by=_ASC"
        f"&snr=1_7_7_7000_7&filter=topsellers&infinite=1&cc={region}&l=english"
    )
    _store_limiter.wait()

    try:
        response = requests.get(url, timeout=35)
        if response.status_code == 429:
            _store_limiter.backoff()
            return []
        data = response.json()
    except Exception:
        logger.exception("Не удалось получить снапшот топа: region=%s", region)
        return []

    html = data.get("results_html", "")
    snapshot = parse_top_snapshot_html(html)
    logger.info(
        "top snapshot region=%s rows=%s parsed=%s",
        region,
        html.count("search_result_row"),
        len(snapshot),
    )
    return snapshot


def fetch_top_sellers(region: str = "us", limit: int = 100):
    """Тонкая обёртка над fetch_top_snapshot (только appid и name)."""
    return [
        {"appid": item["appid"], "name": item["name"]}
        for item in fetch_top_snapshot(region, limit)
    ]


@dataclass(frozen=True)
class CatalogPage:
    """Одна страница search/results для наполнения каталога."""

    rows: list[dict]
    total_count: int
    start: int
    error: str | None = None


def fetch_catalog_page(
    region: str = "ru",
    start: int = 0,
    count: int = 100,
    sort_by: str = "Released_DESC",
    genre: str | None = None,
    session: requests.Session | None = None,
) -> CatalogPage:
    """Страница каталога (только игры, category1=998).

    Ошибки не бросаются: возвращается CatalogPage с error из набора
    http_429|http_5xx|network|not_found. Лимитер общий с остальными
    запросами Store.
    """
    params = {
        "query": "",
        "start": max(0, start),
        "count": max(1, min(count, 100)),
        "dynamic_data": "",
        "sort_by": sort_by,
        "snr": "1_7_7_7000_7",
        "filter": "",
        "infinite": 1,
        "cc": region,
        "l": "english",
        "category1": 998,
    }
    if genre:
        params["genre"] = genre

    _store_limiter.wait()
    http = session or requests
    try:
        response = http.get(
            "https://store.steampowered.com/search/results/",
            params=params,
            timeout=35,
        )
    except requests.RequestException as exc:
        logger.warning(
            "Каталог недоступен: region=%s start=%s (%s)", region, start, exc
        )
        return CatalogPage([], 0, start, "network")

    if response.status_code == 429:
        _store_limiter.backoff(retry_after_seconds(response))
        logger.warning("Каталог: 429 от Steam, region=%s start=%s", region, start)
        return CatalogPage([], 0, start, "http_429")
    if response.status_code >= 500:
        return CatalogPage([], 0, start, "http_5xx")
    if response.status_code != 200:
        return CatalogPage([], 0, start, "not_found")

    try:
        data = response.json()
    except ValueError:
        logger.warning("Каталог: некорректный JSON, region=%s start=%s", region, start)
        return CatalogPage([], 0, start, "network")

    if not data.get("success", True):
        return CatalogPage([], 0, start, "not_found")

    rows = parse_top_snapshot_html(data.get("results_html", ""))
    total_count = int(data.get("total_count") or len(rows))
    return CatalogPage(rows, total_count, start, None)


def fetch_app_reviews(
    appid: int,
    session: requests.Session | None = None,
) -> dict | None:
    """Сводка отзывов через WebAPI или None.

    Нет данных — None; значения -1 и "Error" не возвращаются.
    """
    from app.config import settings

    url = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"

    query = {
        "key": settings.STEAM_API_KEY,
        "appid": appid,
        "filter": 1,
        "language": "all",
        "purchase_type": 1,
        "review_type": 0,
        "filter_offtopic_activity": False,
        "num_per_page": 1
    }

    http = session or requests
    webapi_wait()
    try:
        response = http.get(
            url,
            params={"input_json": json.dumps(query)},
            timeout=35
        )
    except requests.RequestException as exc:
        logger.warning("Отзывы недоступны: appid=%s (%s)", appid, exc)
        return None

    if response.status_code == 429:
        webapi_backoff(retry_after_seconds(response))
        logger.warning("Отзывы: 429 от Steam, appid=%s", appid)
        return None
    if response.status_code != 200:
        logger.warning("Отзывы: HTTP %s, appid=%s", response.status_code, appid)
        return None

    try:
        data = response.json()
    except ValueError:
        logger.warning("Отзывы: некорректный JSON, appid=%s", appid)
        return None

    summary = data.get("response", {}).get("query_summary", {})
    if not summary or "total_positive" not in summary:
        return None

    return {
        "review_score_desc": summary.get("review_score_desc") or "No reviews",
        "total_positive": summary.get("total_positive", 0),
        "total_negative": summary.get("total_negative", 0),
    }


def fetch_player_achievements(
    steam_id: str,
    appid: int,
    session: requests.Session | None = None,
):
    """Возвращает (разблокировано, всего) достижений.

    Ошибки сети и API не бросаются: возвращается (0, 0), чтобы сервис
    библиотеки мог отметить попытку.
    """
    from app.config import settings

    url = (
        "https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/"
        f"?key={settings.STEAM_API_KEY}&steamid={steam_id}&appid={appid}"
    )
    http = session or requests
    webapi_wait()
    try:
        response = http.get(url, timeout=35)
    except requests.RequestException:
        logger.warning(
            "Достижения недоступны: steam_id=%s appid=%s (сеть)", steam_id, appid
        )
        return 0, 0

    if response.status_code == 429:
        webapi_backoff(retry_after_seconds(response))
        logger.warning(
            "Достижения: 429 от Steam, steam_id=%s appid=%s", steam_id, appid
        )
        return 0, 0

    if response.status_code in (401, 403):
        logger.error(
            "Достижения: Steam отклонил ключ API (HTTP %s), steam_id=%s appid=%s",
            response.status_code,
            steam_id,
            appid,
        )
        return 0, 0

    if response.status_code != 200:
        logger.warning(
            "Достижения: HTTP %s, steam_id=%s appid=%s",
            response.status_code,
            steam_id,
            appid,
        )
        return 0, 0

    try:
        data = response.json()
    except ValueError:
        logger.warning(
            "Достижения: некорректный JSON, steam_id=%s appid=%s", steam_id, appid
        )
        return 0, 0

    achievements = data.get("playerstats", {}).get("achievements", [])
    if not achievements:
        return 0, 0

    unlocked = sum(1 for a in achievements if a.get("achieved") == 1)
    return unlocked, len(achievements)


def _fetch_appdetails(
    appid: int,
    http,
    region: str,
    language: str = "english",
) -> tuple[dict | None, str | None]:
    """Один appdetails-запрос с типизированной ошибкой."""
    url = (
        "https://store.steampowered.com/api/appdetails"
        f"?appids={appid}&l={language}&cc={region}"
    )
    _store_limiter.wait()
    try:
        response = http.get(url, timeout=35)
    except requests.RequestException as exc:
        logger.warning("Метаданные недоступны: appid=%s (%s)", appid, exc)
        return None, "network"

    if response.status_code == 429:
        _store_limiter.backoff(retry_after_seconds(response))
        return None, "http_429"
    if response.status_code >= 500:
        return None, "http_5xx"
    if response.status_code != 200:
        return None, "not_found"

    try:
        data = response.json()
    except ValueError:
        logger.warning("Метаданные: некорректный JSON, appid=%s", appid)
        return None, "network"

    if not data or str(appid) not in data:
        return None, "not_found"

    entry = data[str(appid)]
    if not entry.get("success"):
        if _is_age_gate(response.text):
            return None, "age_gate"
        return None, "not_found"
    return entry.get("data") or {}, None


def _is_age_gate(html: str) -> bool:
    lowered = html.lower()
    return any(marker in lowered for marker in AGE_GATE_MARKERS)


def _fetch_tags(
    appid: int,
    http,
    region: str,
    language: str = "english",
) -> tuple[list[str], str | None]:
    """Пользовательские теги со страницы магазина."""
    page_url = (
        f"https://store.steampowered.com/app/{appid}/"
        f"?cc={region}&l={language}"
    )
    _store_limiter.wait()
    try:
        page_response = http.get(page_url, timeout=35)
    except requests.RequestException as exc:
        logger.warning("Теги недоступны: appid=%s (%s)", appid, exc)
        return [], "network"

    if page_response.status_code == 429:
        _store_limiter.backoff(retry_after_seconds(page_response))
        return [], "http_429"
    if page_response.status_code >= 500:
        return [], "http_5xx"
    if page_response.status_code != 200:
        return [], "not_found"
    if _is_age_gate(page_response.text):
        return [], "age_gate"

    soup = BeautifulSoup(page_response.text, "html.parser")
    tags = [tag.text.strip() for tag in soup.find_all("a", class_="app_tag")]
    tags = [tag for tag in tags if tag]
    return tags, (None if tags else "no_tags")


_LARGE_IMAGE_MARKERS = (
    "header.jpg",
    "header_alt_assets",
    "capsule_616x353",
    "library_600x900",
    "library_hero",
    "page_bg_raw",
)


def header_image_rank(url: str | None) -> int:
    """Качество обложки: 0 — нет, 1 — мелкая капсула, 2 — крупная обложка."""
    if not url:
        return 0
    lowered = url.lower()
    if any(marker in lowered for marker in _LARGE_IMAGE_MARKERS):
        return 2
    return 1


def fetch_header_image(
    appid: int,
    session: requests.Session | None = None,
    region: str = "us",
) -> tuple[str | None, str | None]:
    """Крупная обложка из appdetails: ``(url, error)``."""
    data, error = _fetch_appdetails(appid, session or requests, region)
    if error is not None:
        return None, error
    return (data or {}).get("header_image"), None


def fetch_game_metadata(
    appid: int,
    session: requests.Session | None = None,
    region: str = "us",
) -> tuple[dict | None, str | None]:
    """Метаданные игры: (data, error).

    error ∈ {None, "not_found", "age_gate", "http_429", "http_5xx",
    "network", "no_tags"}. При возрастном ограничении запрос повторяется
    с cc=ru&l=russian.
    """
    http = session or requests

    game_data, error = _fetch_appdetails(appid, http, region)
    if error == "age_gate":
        game_data, error = _fetch_appdetails(appid, http, "ru", "russian")
    if error is not None:
        return None, error

    game_data = game_data or {}
    genres_list = [
        item.get("description")
        for item in game_data.get("genres", [])
        if item.get("description")
    ]
    categories_list = [
        item.get("description")
        for item in game_data.get("categories", [])
        if item.get("description")
    ]

    developers = ", ".join(game_data.get("developers", [])) or None
    publishers = ", ".join(game_data.get("publishers", [])) or None
    header_image = game_data.get("header_image")

    release_year = None
    release_date = game_data.get("release_date", {})
    if not release_date.get("coming_soon") and release_date.get("date"):
        match = re.search(r"\b(19|20)\d{2}\b", release_date["date"])
        if match:
            release_year = int(match.group(0))

    tags_list, tags_error = _fetch_tags(appid, http, region)
    if tags_error == "age_gate":
        tags_list, tags_error = _fetch_tags(appid, http, "ru", "russian")

    data = {
        "name": game_data.get("name"),
        "genres": ", ".join(genres_list) if genres_list else None,
        "tags": ", ".join(tags_list[:15]) if tags_list else None,
        "developers": developers,
        "publishers": publishers,
        "categories": ", ".join(categories_list) if categories_list else None,
        "release_year": release_year,
        "header_image": header_image,
        "app_type": game_data.get("type"),
    }
    return data, tags_error
