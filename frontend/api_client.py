"""
Единая точка HTTP-вызовов к FastAPI.
Все функции возвращают dict. При ошибке — {"_error": "сообщение"}.
"""
import logging
import os
import time

import requests

logger = logging.getLogger(__name__)

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000/api")

def _request(method: str, path: str, retries: int = 3, backoff: float = 1.5, **kwargs):
    """HTTP-запрос с retry на 429 и 5xx. Возвращает dict или {"_error": ...}."""
    url = f"{API_URL}{path}"
    timeout = kwargs.pop("timeout", 15)
    last_err = None

    for attempt in range(retries):
        try:
            resp = requests.request(method, url, timeout=timeout, **kwargs)

            # Retry на 429 (rate limit) и 5xx (Steam/FastAPI сбой)
            if (resp.status_code == 429 or 500 <= resp.status_code < 600) and attempt < retries - 1:
                time.sleep(backoff ** attempt)
                continue

            resp.raise_for_status()
            return resp.json()

        except requests.exceptions.Timeout:
            last_err = "Сервер не ответил вовремя."
        except requests.exceptions.ConnectionError:
            last_err = "Нет соединения с сервером. Проверьте, запущен ли FastAPI."
        except requests.exceptions.HTTPError as e:
            try:
                last_err = e.response.json().get("detail", "Ошибка сервера.")
            except ValueError:
                last_err = f"Ошибка сервера: {e.response.status_code}."
        except requests.exceptions.RequestException as e:
            logger.exception("API request error")
            last_err = f"Ошибка запроса: {type(e).__name__}"
        except (ValueError, TypeError) as e:
            logger.exception("Unexpected API response")
            last_err = f"Некорректный ответ сервера: {type(e).__name__}"

    return {"_error": last_err}


# User

def sync_library(profile_url: str):
    """Загружает список игр и плейтайм (Game + UserGame) одним сценарием."""
    return _request(
        "POST",
        "/user/library/sync",
        json={"profile_url": profile_url, "mode": "fast"},
        timeout=30,
    )

def get_library_tags(appids: list[int]):
    return _request("POST", "/user/library-tags", json={"appids": appids})


# Prices

def get_saved_top(region: str):
    return _request("GET", f"/prices/saved/{region}")

def get_last_update(region: str):
    return _request("GET", f"/prices/last-update/{region}")

def fetch_top_from_steam(region: str):
    return _request("GET", f"/prices/top/{region}", timeout=20)

def save_top(region: str, games: list[dict]):
    return _request("POST", f"/prices/top/{region}/save", json=games, timeout=30)

def refresh_top(region: str):
    """Обновляет топ региона одним запросом на бэкенде."""
    return _request("POST", f"/prices/top/{region}/refresh")

def fetch_price(appid: int, region: str):
    return _request("GET", f"/prices/fetch/{appid}", params={"region": region})


# ML

def recommend(selected_appids: list[int], selected_tags: list[str], region: str, steam_id: str | None = None, mode: str = "selected"):
    return _request("POST", "/prices/recommend", json={
        "selected_appids": selected_appids,
        "selected_tags": selected_tags,
        "region": region,
        "steam_id": steam_id,
        "mode": mode,
    }, timeout=30)

# Jobs

def start_top_refresh_job(region: str):
    """Ставит обновление топа в очередь на бэкенде."""
    return _request("POST", "/jobs/top-refresh", json={"region": region}, timeout=10)

def start_library_achievements_job(steam_id: str, limit: int = 50):
    """Ставит догрузку достижений в очередь; страница при этом не блокируется."""
    return _request(
        "POST",
        "/jobs/library-achievements",
        json={"steam_id": steam_id, "limit": limit},
        timeout=10,
    )

def get_job(job_id: str):
    return _request("GET", f"/jobs/{job_id}", timeout=10)

def get_jobs(kind: str | None = None, key: str | None = None):
    params = {}
    if kind:
        params["kind"] = kind
    if key:
        params["key"] = key
    return _request("GET", "/jobs", params=params, timeout=10)