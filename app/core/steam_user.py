import logging
import re

import requests

from app.config import settings
from app.core.steam_api import (
    SteamAuthError,
    SteamError,
    retry_after_seconds,
    webapi_backoff,
    webapi_wait,
)

logger = logging.getLogger(__name__)


def get_steam_id(profile_url: str, session: requests.Session | None = None):
    """Превращает ссылку на профиль в SteamID64."""
    # 1. Прямая ссылка с ID профиля (/profiles/76561198...)
    match_profile = re.search(r'steamcommunity\.com/profiles/(\d+)', profile_url)
    if match_profile:
        return match_profile.group(1)

    # 2. Красивая ссылка (/id/username)
    match_vanity = re.search(r'steamcommunity\.com/id/([^/]+)', profile_url)
    if match_vanity:
        vanity_url = match_vanity.group(1)
        url = (
            "https://api.steampowered.com/ISteamUser/ResolveVanityURL/v1/"
            f"?key={settings.STEAM_API_KEY}&vanityurl={vanity_url}"
        )
        http = session or requests
        webapi_wait()
        try:
            response = http.get(url, timeout=10)
        except requests.RequestException:
            logger.warning("ResolveVanityURL недоступен: vanity=%s", vanity_url)
            return None

        if response.status_code == 429:
            webapi_backoff(retry_after_seconds(response))
            logger.warning("ResolveVanityURL: 429 от Steam, vanity=%s", vanity_url)
            return None

        try:
            data = response.json()
        except ValueError:
            logger.warning("ResolveVanityURL: некорректный JSON, vanity=%s", vanity_url)
            return None

        if data.get("response", {}).get("success") == 1:
            return data["response"]["steamid"]

    # 3. Набор из 17 цифр — SteamID64
    if profile_url.isdigit() and len(profile_url) == 17:
        return profile_url

    return None


def fetch_owned_games(steam_id: str, session: requests.Session | None = None):
    """Возвращает список игр пользователя с плейтаймом (сырой ответ Steam).

    Сетевые ошибки и 429 бросаются как ``SteamError`` — сервис библиотеки
    маппит их в HTTP-коды.
    """
    url = (
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
        f"?key={settings.STEAM_API_KEY}&steamid={steam_id}"
        "&include_appinfo=1&include_played_free_games=1"
    )
    http = session or requests
    webapi_wait()
    try:
        response = http.get(url, timeout=15)
    except requests.RequestException as exc:
        raise SteamError(f"Steam WebAPI недоступен: {exc}") from exc

    if response.status_code == 429:
        webapi_backoff(retry_after_seconds(response))
        raise SteamError("Steam временно ограничил запросы (429)")

    if response.status_code in (401, 403):
        # Ключ отозван или неверен: Steam отвечает HTML «verify your key».
        # Тело короткое, без секретов; обрезаем для диагностики.
        logger.error(
            "GetOwnedGames: Steam отклонил ключ API (HTTP %s): %s",
            response.status_code,
            (response.text or "")[:160].replace("\n", " "),
        )
        raise SteamAuthError(
            f"Steam отклонил ключ API (HTTP {response.status_code}). "
            "Обновите STEAM_API_KEY в .env: https://steamcommunity.com/dev/apikey"
        )

    if response.status_code != 200:
        raise SteamError(f"Steam вернул HTTP {response.status_code}")

    try:
        data = response.json()
    except ValueError as exc:
        raise SteamError("Steam вернул некорректный JSON") from exc

    return data.get("response", {}).get("games", [])


def fetch_user_library(profile_url: str, session: requests.Session | None = None):
    """Запрашивает список игр пользователя через Steam API."""
    steam_id = get_steam_id(profile_url, session=session)

    if not steam_id:
        return {"status": "error", "message": "Неверный формат ссылки или профиль не найден."}

    try:
        games = fetch_owned_games(steam_id, session=session)
    except SteamError as exc:
        return {"status": "error", "message": f"Ошибка при запросе к Steam: {exc}"}

    if not games:
        return {"status": "warning", "message": "Профиль закрыт или в библиотеке нет игр.", "games": []}

    # Оставляем только нужные поля
    library = [
        {"appid": g["appid"], "name": g.get("name") or f"Игра {g['appid']}"}
        for g in games
    ]

    return {"status": "success", "steam_id": steam_id, "total_games": len(library), "games": library}
