import html
import logging
import re
import time
from datetime import UTC, datetime, timedelta

import api_client as api
import plotly.graph_objects as go
import streamlit as st
from regions_data import REGIONS
from streamlit_extras.scroll_to_element import scroll_to_element
from streamlit_theme import st_theme

logger = logging.getLogger(__name__)

# Константы и настройки
CACHE_HOURS = 12
MACRO_REGIONS = ["usd_cis", "usd_latam", "usd_mena", "usd_sasia", "eu"]

st.set_page_config(page_title="Steam Tracker", page_icon="🎮", layout="wide")

# Стили (CSS)
if "theme" not in st.session_state:
    theme_info = st_theme()
    if theme_info:
        st.session_state.theme = "Светлая" if theme_info.get("base") == "light" else "Тёмная"
    else:
        st.session_state.theme = "Тёмная"

st.markdown("""
<style>
div.block-container { padding-top: 5rem !important; }

div[class*="st-key-theme_switcher"] {
    position: fixed !important; top: 10px !important; right: 20px !important;
    z-index: 99999 !important; width: auto !important; background-color: transparent !important;
}
div[class*="st-key-theme_switcher"] div[data-testid="stPills"] { background-color: transparent !important; padding: 4px; }
div[class*="st-key-theme_switcher"] button {
    border-radius: 20px !important; font-size: 12px !important;
    padding: 0px 15px !important; margin: 0 2px !important; transition: all 0.3s ease !important;
}

div[class*="st-key-top_nav_container"] {
    position: fixed !important; top: 10px !important; left: 20px !important;
    z-index: 99998 !important; width: auto !important; background-color: transparent !important; padding: 0 !important;
}
div[class*="st-key-top_nav_container"] button {
    background-color: transparent !important; border: none !important; box-shadow: none !important;
    color: inherit !important; font-size: 15px !important; font-weight: 600 !important;
    padding: 8px 16px !important; border-radius: 8px !important; margin: 0 4px !important;
    transition: all 0.2s ease !important;
}
div[class*="st-key-top_nav_container"] button[data-testid="baseButton-primary"] {
    background-color: #6e968d !important; color: white !important;
}

div[class*="st-key-scroll_controls"] {
    position: fixed !important; bottom: 30px !important; right: 30px !important; z-index: 99999 !important;
    display: flex !important; flex-direction: column !important; gap: 10px !important; width: auto !important;
}
div[class*="st-key-scroll_controls"] button {
    width: 50px !important; height: 50px !important; border-radius: 50% !important;
    font-size: 20px !important; padding: 0 !important;
    display: flex !important; align-items: center !important; justify-content: center !important;
    transition: transform 0.2s, box-shadow 0.2s !important;
}
div[class*="st-key-scroll_controls"] button:hover { transform: scale(1.05) !important; }

ul[data-testid="stSelectboxVirtualDropdown"], div[role="listbox"], div[data-baseweb="popover"] ul {
    scrollbar-width: none; -ms-overflow-style: none;
}
ul[data-testid="stSelectboxVirtualDropdown"]::-webkit-scrollbar,
div[role="listbox"]::-webkit-scrollbar,
div[data-baseweb="popover"] ul::-webkit-scrollbar { width: 0; }
ul[data-testid="stSelectboxVirtualDropdown"]:hover,
div[role="listbox"]:hover,
div[data-baseweb="popover"] ul:hover { scrollbar-width: thin; }
ul[data-testid="stSelectboxVirtualDropdown"]:hover::-webkit-scrollbar,
div[role="listbox"]:hover::-webkit-scrollbar,
div[data-baseweb="popover"] ul:hover::-webkit-scrollbar { width: 8px; }
ul[data-testid="stSelectboxVirtualDropdown"]:hover::-webkit-scrollbar-thumb,
div[role="listbox"]:hover::-webkit-scrollbar-thumb,
div[data-baseweb="popover"] ul:hover::-webkit-scrollbar-thumb { background-color: #888; border-radius: 4px; }
ul[data-testid="stSelectboxVirtualDropdown"]:hover::-webkit-scrollbar-track,
div[role="listbox"]:hover::-webkit-scrollbar-track,
div[data-baseweb="popover"] ul:hover::-webkit-scrollbar-track { background: transparent; }

::selection { background: transparent; }
::-moz-selection { background: transparent; }
</style>
""", unsafe_allow_html=True)

with st.container(key="theme_switcher"):
    theme_choice = st.pills(
        "Тема",
        options=["Тёмная", "Светлая"],
        default=st.session_state.theme,
        label_visibility="collapsed",
        key="theme_pills"
    )
    if theme_choice and theme_choice != st.session_state.theme:
        st.session_state.theme = theme_choice
        st.rerun()

if st.session_state.theme == "Тёмная":
    st.markdown("""
        <style>
        .stApp { background-color: #0e1117; color: #fafafa; }
        .stSidebar { background-color: #262730; }
        h1, h2, h3, h4, h5, h6 { color: #ffffff; }

        div[class*="st-key-top_nav_container"] button[data-testid="baseButton-primary"] {
            background-color: #ff4b4b !important; color: #ffffff !important;
        }
        div[class*="st-key-top_nav_container"] button:hover {
            background-color: #ff4b4b !important; color: #ffffff !important;
        }

        button[kind="primary"] {
            background-color: #ff4b4b !important; color: #ffffff !important; border: none !important;
        }
        hr { border-color: #ff4b4b !important; }
        div[data-testid="stWidgetLabel"] p, label { color: #fafafa !important; }

        div[data-testid="stTextInput"] > div > div,
        div[data-testid="stTextInput"] div[data-baseweb="input"],
        div[data-testid="stSelectbox"] .react-aria-ComboBox div[role="group"] {
            background-color: #262730 !important; border: 1px solid #ff4b4b !important;
            border-radius: 8px !important; color: #fafafa !important;
        }
        div[data-testid="stTextInput"] > div > div:focus-within,
        div[data-testid="stTextInput"] div[data-baseweb="input"]:focus-within,
        div[data-testid="stSelectbox"] .react-aria-ComboBox div[role="group"]:focus-within {
            border-color: #ff4b4b !important; box-shadow: 0 0 0 2px #ff4b4b !important; outline: none !important;
        }
        div[data-testid="stTextInput"] input,
        div[data-testid="stSelectbox"] .react-aria-ComboBox input,
        div[data-testid="stSelectbox"] .react-aria-ComboBox button {
            color: #fafafa !important; -webkit-text-fill-color: #fafafa !important;
            background-color: transparent !important; border: none !important;
        }
        div[data-testid="stSelectbox"] .react-aria-ComboBox svg { fill: #fafafa !important; color: #fafafa !important; }

        div[data-baseweb="popover"], div[data-rac][role="group"],
        div[class*="react-aria-Popover"], div[role="listbox"] {
            background-color: #262730 !important; border: 1px solid #ff4b4b !important;
            color: #fafafa !important; outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li, div[data-rac][role="group"] li,
        div[class*="react-aria-Popover"] li, div[role="option"] {
            background-color: transparent !important; color: #fafafa !important;
            outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li:hover, div[data-baseweb="popover"] li[data-focused],
        div[data-baseweb="popover"] li[aria-selected="true"],
        div[role="option"]:hover, div[role="option"][data-focused], div[role="option"][aria-selected="true"] {
            background-color: #ff4b4b !important; color: #ffffff !important;
            outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li *, div[role="option"] * {
            color: #fafafa !important; -webkit-text-fill-color: #fafafa !important;
        }
        div[data-baseweb="popover"] li:hover *, div[data-baseweb="popover"] li[data-focused] *,
        div[data-baseweb="popover"] li[aria-selected="true"] *,
        div[role="option"]:hover *, div[role="option"][data-focused] *, div[role="option"][aria-selected="true"] * {
            color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
        }

        div[class*="st-key-tag_pills"] button[data-variant="pills"] {
            background-color: transparent !important; color: #fafafa !important;
            border: 1px solid #ff4b4b !important;
        }
        div[class*="st-key-tag_pills"] button[data-variant="pills"]:hover {
            border-color: #ff4b4b !important; background-color: rgba(255, 75, 75, 0.1) !important;
        }
        div[class*="st-key-tag_pills"] button[kind="pillsActive"],
        div[class*="st-key-tag_pills"] button[data-testid="stBaseButton-pillsActive"],
        div[class*="st-key-tag_pills"] button[aria-pressed="true"] {
            background-color: #ff4b4b !important; color: #ffffff !important;
            border-color: #ff4b4b !important;
        }
        div[class*="st-key-tag_pills"] button[kind="pillsActive"] *,
        div[class*="st-key-tag_pills"] button[data-testid="stBaseButton-pillsActive"] *,
        div[class*="st-key-tag_pills"] button[aria-pressed="true"] * {
            color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
        }

        div[class*="st-key-theme_switcher"] button[aria-checked="true"] {
            background-color: #ff4b4b !important; color: #ffffff !important; border: none !important;
        }
        div[class*="st-key-theme_switcher"] button[aria-checked="false"] {
            background-color: #000000 !important; color: white !important;
            border: 2px solid #ff4b4b !important;
        }

        div[class*="st-key-scroll_controls"] button {
            background-color: #262730 !important; color: #fafafa !important;
            border: 1px solid #ff4b4b !important;
            box-shadow: 0 4px 10px rgba(0,0,0,0.5) !important;
        }
        div[class*="st-key-scroll_controls"] button:hover { background-color: #3d3d4a !important; }
        </style>
    """, unsafe_allow_html=True)

elif st.session_state.theme == "Светлая":
    st.markdown("""
        <style>
        .stApp { background-color: #ffffff; color: #31333f; }
        .stSidebar { background-color: #f0f2f6; }
        h1, h2, h3, h4, h5, h6 { color: #000000; }

        div[class*="st-key-top_nav_container"] button[data-testid="baseButton-primary"] {
            background-color: #6e968d !important; color: #ffffff !important;
        }
        div[class*="st-key-top_nav_container"] button:hover {
            background-color: #6e968d !important; color: #ffffff !important;
        }

        div[data-testid="stWidgetLabel"] p, label { color: #000000 !important; }

        div[data-testid="stTextInput"] > div > div,
        div[data-testid="stTextInput"] div[data-baseweb="input"],
        div[data-testid="stTextInput"] div[role="group"] {
            background-color: #e2e6ea !important;
            border: 1px solid #6e968d !important;
            border-radius: 8px !important;
        }
        div[data-testid="stTextInput"] > div > div:focus-within,
        div[data-testid="stTextInput"] div[data-baseweb="input"]:focus-within,
        div[data-testid="stTextInput"] div[role="group"]:focus-within {
            border-color: #6e968d !important; box-shadow: 0 0 0 1px #6e968d !important; outline: none !important;
        }
        div[data-testid="stTextInput"] input {
            background-color: transparent !important; color: #000000 !important;
            -webkit-text-fill-color: #000000 !important; border: none !important; box-shadow: none !important;
        }
        div[data-testid="stTextInput"] input::placeholder {
            color: #555555 !important; -webkit-text-fill-color: #555555 !important;
        }
        div[data-testid="stSelectbox"] .react-aria-ComboBox div[role="group"] {
            background-color: #e2e6ea !important; border: 1px solid #6e968d !important;
            border-radius: 8px !important; color: #000000 !important; -webkit-text-fill-color: #000000 !important;
        }
        div[data-testid="stSelectbox"] .react-aria-ComboBox div[role="group"]:focus-within {
            border-color: #6e968d !important; outline: 2px solid #6e968d !important;
            outline-offset: -2px !important; box-shadow: none !important; background-color: #e2e6ea !important;
        }
        div[data-testid="stSelectbox"] .react-aria-ComboBox input,
        div[data-testid="stSelectbox"] .react-aria-ComboBox button {
            color: #000000 !important; -webkit-text-fill-color: #000000 !important;
            background-color: transparent !important; border: none !important; outline: none !important;
        }
        div[data-testid="stSelectbox"] .react-aria-ComboBox svg { fill: #000000 !important; color: #000000 !important; }

        div[data-baseweb="popover"], div[data-rac][role="group"],
        div[class*="react-aria-Popover"], div[role="listbox"] {
            background-color: #e2e6ea !important; border: 1px solid #6e968d !important;
            color: #000000 !important; outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li, div[data-rac][role="group"] li,
        div[class*="react-aria-Popover"] li, div[role="option"] {
            background-color: transparent !important; color: #000000 !important;
            outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li:hover, div[data-baseweb="popover"] li[data-focused],
        div[data-baseweb="popover"] li[aria-selected="true"],
        div[role="option"]:hover, div[role="option"][data-focused], div[role="option"][aria-selected="true"] {
            background-color: #6e968d !important; color: #ffffff !important;
            outline: none !important; box-shadow: none !important;
        }
        div[data-baseweb="popover"] li *, div[role="option"] * {
            color: #000000 !important; -webkit-text-fill-color: #000000 !important;
        }
        div[data-baseweb="popover"] li:hover *, div[data-baseweb="popover"] li[data-focused] *,
        div[data-baseweb="popover"] li[aria-selected="true"] *,
        div[role="option"]:hover *, div[role="option"][data-focused] *, div[role="option"][aria-selected="true"] * {
            color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
        }

        div[class*="st-key-tag_pills"] button[data-variant="pills"] {
            background-color: transparent !important; color: #31333f !important;
            border: 1px solid #6e968d !important;
        }
        div[class*="st-key-tag_pills"] button[data-variant="pills"]:hover {
            border-color: #6e968d !important; background-color: rgba(160, 186, 180, 0.1) !important;
        }
        div[class*="st-key-tag_pills"] button[kind="pillsActive"],
        div[class*="st-key-tag_pills"] button[data-testid="stBaseButton-pillsActive"],
        div[class*="st-key-tag_pills"] button[aria-pressed="true"] {
            background-color: #6e968d !important; color: #ffffff !important;
            border-color: #6e968d !important;
        }
        div[class*="st-key-tag_pills"] button[kind="pillsActive"] *,
        div[class*="st-key-tag_pills"] button[data-testid="stBaseButton-pillsActive"] *,
        div[class*="st-key-tag_pills"] button[aria-pressed="true"] * {
            color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
        }

        button[kind="primary"] {
            background-color: #6e968d !important; color: #ffffff !important;
            border: 2px solid #6e968d !important; font-weight: bold !important;
        }
        button[kind="secondary"] {
            background-color: #6e968d !important; border: 2px solid #6e968d !important;
            color: #ffffff !important; font-weight: bold !important;
        }
        hr { border-color: #6e968d !important; }

        div[class*="st-key-theme_switcher"] button[aria-checked="true"] {
            background-color: #6e968d !important; color: #ffffff !important; border: none !important;
        }
        div[class*="st-key-theme_switcher"] button[aria-checked="false"] {
            background-color: #FFFFFF !important; color: #000000 !important;
            border: 2px solid #6e968d !important;
        }

        div[class*="st-key-scroll_controls"] button {
            background-color: #ffffff !important; color: #31333f !important;
            border: 1px solid #6e968d !important;
            box-shadow: 0 4px 10px rgba(0,0,0,0.1) !important;
        }
        div[class*="st-key-scroll_controls"] button:hover { background-color: #f0f2f6 !important; }
        </style>
    """, unsafe_allow_html=True)

st.markdown("""
<style>
div[class*="st-key-lib_card_"] {
    position: relative !important; padding: 10px;
    border: 2px solid transparent; border-radius: 8px;
    transition: border 0.2s ease-in-out; cursor: pointer;
}
div[class*="st-key-lib_card_"] div[data-testid="stMarkdownContainer"] { pointer-events: none !important; }
div[class*="st-key-lib_card_"] div[data-testid="stElementContainer"]:has(div[data-testid="stButton"]) {
    position: absolute !important; top: -10px !important; left: -10px !important;
    width: calc(100% + 20px) !important; height: calc(100% + 20px) !important;
    z-index: 999 !important; margin: 0 !important; padding: 0 !important;
}
div[class*="st-key-lib_card_"] div[data-testid="stButton"] {
    width: 100% !important; height: 100% !important;
    display: block !important; margin: 0 !important; padding: 0 !important;
}
div[class*="st-key-lib_card_"] div[data-testid="stButton"] button {
    width: 100% !important; height: 100% !important;
    position: absolute !important; top: 0 !important; left: 0 !important;
    opacity: 0 !important; cursor: pointer !important;
    border: none !important; background: transparent !important;
    padding: 0 !important; margin: 0 !important;
}
</style>
""", unsafe_allow_html=True)

# Кэш API-вызовов

@st.cache_data(ttl=300, show_spinner=False)
def cached_tags(appids_tuple: tuple):
    if not appids_tuple:
        return {}
    data = api.get_library_tags(list(appids_tuple))
    if "_error" in data:
        return {}
    return data

@st.cache_data(ttl=60, show_spinner=False)
def cached_last_update(region: str):
    data = api.get_last_update(region)
    if "_error" in data:
        return None
    ts = data.get("last_update")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None

# Вспомогательные функции

def create_globe(selected_region=None):
    is_light = (st.session_state.theme == "Светлая")
    if is_light:
        ocean_color = "#f8f9fa"; land_color = "#e2e6ea"; country_border = "#ced4da"
        coastline_color = "#bbbbbb"; highlight_fill = "#6e968d"; highlight_border = "#ffffff"
    else:
        ocean_color = "#0e1117"; land_color = "#2b2d31"; country_border = "#555555"
        coastline_color = "#444444"; highlight_fill = "#ff4b4b"; highlight_border = "#000000"

    if selected_region and selected_region in REGIONS:
        region_data = REGIONS[selected_region]
        lat = region_data.get("lat", 20); lon = region_data.get("lon", 0); locations = region_data.get("iso", [])
    else:
        lat, lon, locations = 20, 0, []

    fig = go.Figure()
    if locations:
        fig.add_trace(go.Choropleth(locations=locations, z=[1]*len(locations),
            colorscale=[[0, highlight_fill], [1, highlight_fill]], showscale=False,
            marker_line_color=highlight_border, marker_line_width=1, geo="geo"))
    else:
        fig.add_trace(go.Scattergeo(locations=["USA"], locationmode='ISO-3',
            marker={"size": 0, "opacity": 0}, showlegend=False))

    fig.update_geos(projection_type="orthographic", showcoastlines=True,
        coastlinecolor=coastline_color, showland=True, landcolor=land_color,
        showocean=True, oceancolor=ocean_color, showcountries=True,
        countrycolor=country_border, showlakes=False, bgcolor="rgba(0,0,0,0)",
        center={"lat": lat, "lon": lon},
        projection_rotation={"lat": lat, "lon": lon})
    fig.update_layout(margin={"r":0,"t":0,"l":0,"b":0}, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)", height=650, dragmode=False)
    return fig


def _poll_job(job_id: str, status, timeout_s: int = 120) -> dict:
    """Опрашивает задачу раз в секунду и обновляет st.status."""
    started = time.time()
    data: dict = {}
    while True:
        data = api.get_job(job_id)
        if "_error" in data:
            return {"state": "error", "message": data["_error"]}

        state = data.get("state")
        progress = data.get("progress") or 0
        total = data.get("total") or 0
        if state in ("queued", "running"):
            label = (
                f"Обновление топа: {progress}/{total}"
                if total
                else "Обновление топа..."
            )
            status.update(label=label, state="running")

        if state in ("done", "error", "interrupted"):
            return data
        if time.time() - started > timeout_s:
            return data
        time.sleep(1)


def update_top_and_prices(region):
    started = api.start_top_refresh_job(region)
    if "_error" in started:
        st.error(f"Не удалось запустить обновление: {started['_error']}")
        return False

    with st.status("Обновляем топ...", expanded=True) as status:
        data = _poll_job(started["job_id"], status)
        state = data.get("state")
        if state == "done":
            status.update(label="Топ обновлён", state="complete")
        elif state == "interrupted":
            status.update(label="Обновление прервано", state="error")
        else:
            status.update(label="Ошибка обновления", state="error")

    if state == "done":
        cached_last_update.clear()
        st.success(
            data.get("message")
            or f"Топ обновлён: {data.get('total', 0)} игр."
        )
        return True

    st.error(
        f"Не удалось обновить топ: {data.get('message') or 'неизвестная ошибка'}"
    )
    return False


LIBRARY_IGNORE_KEYWORDS = (
    "test server", "experimental server", "dedicated server",
    "sdk", "demo", "beta", "soundtrack", "artbook",
    "tool", "editor", "benchmark",
)


def _clean_library_games(games: list[dict]) -> list[dict]:
    return [
        game
        for game in games
        if not any(
            keyword in (game.get("name") or "").lower()
            for keyword in LIBRARY_IGNORE_KEYWORDS
        )
    ]


# HTML-карточки

_CDN = "https://cdn.akamai.steamstatic.com/steam/apps"
# Капсула 231x87 на карточке 400+ px выглядит пиксельной — заменяем на header.jpg.
_LEGACY_CAPSULE = re.compile(r"/steam/apps/(\d+)/capsule_231x87\.jpg")


def _safe(value) -> str:
    return html.escape(str(value), quote=True)


def _header_src(appid: int, header_image: str | None = None) -> str:
    """Крупная обложка: сохранённый URL или legacy header.jpg."""
    if header_image:
        # Для старых путей header.jpg лежит рядом и отдаётся в 460x215.
        # Для новых store_item_assets путь содержит хеш и не изменяется.
        return _LEGACY_CAPSULE.sub(r"/steam/apps/\1/header.jpg", header_image)
    return f"{_CDN}/{appid}/header.jpg"


def _img_html(appid: int, header_image: str | None) -> str:
    src = _safe(_header_src(appid, header_image))
    return (
        '<div style="width:100%;aspect-ratio:460/215;overflow:hidden;'
        "border-radius:8px;margin-bottom:12px;"
        "background:linear-gradient(135deg,#2b2d31,#1b1c21);\">"
        f'<img src="{src}" loading="lazy" decoding="async" alt="" '
        f'style="width:100%;height:100%;object-fit:cover;display:block;">'
        "</div>"
    )


def _short_name(name: str, limit: int = 35) -> str:
    if len(name) > limit:
        return name[: limit - 3] + "..."
    return name


def _hidden_price(symbol: str) -> str:
    return (
        f"<span style='visibility:hidden;font-size:14px;'>0 {symbol}</span> "
        "<span style='visibility:hidden;padding:2px 6px;font-size:14px;'>-0%</span>"
    )


def _top_card_html(game: dict, region_data: dict, accent: str) -> str:
    appid = game["appid"]
    symbol = region_data["symbol"]
    name = _safe(_short_name(game["name"]))

    final_price = game["final_price"]
    old_price = game["initial_price"] / 100
    discount = game["discount_percent"]

    if final_price == -2:
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;"
            "color:gray;'>Скоро</div>"
            f"{_hidden_price(symbol)}"
        )
    elif final_price == 0:
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;'>"
            "Free to Play</div>"
            f"{_hidden_price(symbol)}"
        )
    elif discount > 0:
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;'>"
            f"{final_price / 100:.0f} {symbol}</div>"
            "<span style='text-decoration:line-through;color:gray;font-size:14px;'>"
            f"{old_price:.0f} {symbol}</span> "
            "<span style='color:green;background-color:#d4edda;padding:2px 6px;"
            "border-radius:4px;font-weight:bold;font-size:14px;'>"
            f"-{discount}%</span>"
        )
    else:
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;'>"
            f"{final_price / 100:.0f} {symbol}</div>"
            f"{_hidden_price(symbol)}"
        )

    return (
        f"<div style='border:1px solid {accent};border-radius:10px;padding:12px;"
        "display:flex;flex-direction:column;height:100%;'>"
        f"{_img_html(appid, game.get('header_image'))}"
        "<div style='height:50px;overflow:hidden;font-weight:bold;font-size:18px;"
        f"line-height:1.3;'>{name}</div>"
        f"{price}"
        "<div style='font-size:13px;color:gray;margin-top:10px;'>"
        f"Место: #{game['position']}</div>"
        "</div>"
    )


def _recommendation_card_html(rec: dict, region_data: dict, accent: str) -> str:
    appid = rec["appid"]
    symbol = region_data["symbol"]
    name = _safe(_short_name(rec["name"]))
    price_data = rec.get("price_data", {})
    status = price_data.get("status")

    if status == "unavailable":
        price = (
            "<div style='font-size:16px;font-weight:bold;margin:0;padding:0;"
            "color:red;'>Недоступно в регионе</div>"
            f"{_hidden_price(symbol)}"
        )
    elif status == "coming_soon":
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;"
            "color:gray;'>Скоро</div>"
            f"{_hidden_price(symbol)}"
        )
    elif status == "free":
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;'>"
            "Free to Play</div>"
            f"{_hidden_price(symbol)}"
        )
    elif status == "success":
        final = price_data["final"] / 100
        initial = price_data["initial"] / 100
        discount = price_data["discount"]
        price = (
            "<div style='font-size:24px;font-weight:bold;margin:0;padding:0;'>"
            f"{final:.0f} {symbol}</div>"
        )
        if discount > 0:
            price += (
                "<div style='margin-top:2px;'>"
                "<span style='text-decoration:line-through;color:gray;font-size:14px;'>"
                f"{initial:.0f} {symbol}</span> "
                "<span style='color:green;background-color:#d4edda;padding:2px 6px;"
                "border-radius:4px;font-weight:bold;font-size:14px;'>"
                f"-{discount}%</span></div>"
            )
        else:
            price += _hidden_price(symbol)
    else:
        message = price_data.get("message") or "Цена временно недоступна"
        price = (
            "<div style='font-size:16px;font-weight:bold;margin:0;padding:0;"
            f"color:gray;'>{_safe(message)}</div>"
            f"{_hidden_price(symbol)}"
        )

    reasons = rec.get("reasons") or []
    reasons_html = ""
    if reasons:
        chips = "".join(
            "<span style='display:inline-block;background-color:#eef2f7;"
            "color:#334155;border-radius:4px;padding:1px 6px;margin:2px 4px 0 0;"
            f"font-size:12px;'>{_safe(str(reason))}</span>"
            for reason in reasons
        )
        reasons_html = (
            "<div style='min-height:24px;margin-top:6px;line-height:1.4;'>"
            f"{chips}</div>"
        )

    return (
        f"<div style='border:1px solid {accent};border-radius:10px;padding:12px;"
        "display:flex;flex-direction:column;height:100%;'>"
        f"{_img_html(appid, rec.get('header_image'))}"
        "<div style='height:50px;overflow:hidden;font-weight:bold;font-size:18px;"
        f"line-height:1.3;'>{name}</div>"
        f"{reasons_html}"
        "<div style='flex:1;'></div>"
        f"{price}"
        "<div style='font-size:13px;color:gray;margin-top:10px;'>"
        f"Индекс соответствия: {rec['score']}</div>"
        "</div>"
    )


def _render_html_grid(cards: list[str], columns: int = 0) -> None:
    """Сетка карточек: 4 в ряд на широком экране, меньше — на узком."""
    if columns:
        style = f"grid-template-columns:repeat({columns},minmax(0,1fr));"
        css = ""
    else:
        style = ""
        css = (
            "<style>"
            ".st-card-grid{"
            "grid-template-columns:1fr;}"
            "@media(min-width:640px){.st-card-grid{"
            "grid-template-columns:repeat(2,minmax(0,1fr));}}"
            "@media(min-width:1080px){.st-card-grid{"
            "grid-template-columns:repeat(3,minmax(0,1fr));}}"
            "@media(min-width:1360px){.st-card-grid{"
            "grid-template-columns:repeat(4,minmax(0,1fr));}}"
            "</style>"
        )
    st.markdown(
        f"{css}<div class='st-card-grid' style='display:grid;gap:16px;"
        f"align-items:stretch;{style}'>"
        + "".join(cards)
        + "</div>",
        unsafe_allow_html=True,
    )


def _accent_color() -> str:
    return "#6e968d" if st.session_state.get("theme") == "Светлая" else "#ff4b4b"


def _toggle_appid(appid: int) -> None:
    selected = st.session_state.selected_appids
    if appid in selected:
        selected.remove(appid)
    else:
        selected.append(appid)


def _show_more_games() -> None:
    st.session_state.display_limit += 30


def _reset_tags() -> None:
    cached_tags.clear()
    st.session_state.tags_fetched = False


def load_library(profile_url: str) -> bool:
    """Синхронизирует библиотеку и ставит фоновую задачу достижений."""
    profile_url = (profile_url or "").strip()
    if not profile_url:
        st.warning("Вставьте ссылку на профиль Steam.")
        return False

    with st.spinner("Загружаем библиотеку..."):
        data = api.sync_library(profile_url)

    if "_error" in data:
        st.error(data["_error"])
        return False

    games = _clean_library_games(data.get("games", []))
    st.session_state.steam_id = data.get("steam_id")
    st.session_state.library_games = games
    st.session_state.tags_fetched = False
    st.session_state.selected_appids = []
    st.session_state.selected_tags = []
    st.session_state.game_tags_map = {}
    st.session_state.all_tags_list = []
    st.session_state.tag_fetch_warning = None
    st.session_state.display_limit = 30
    st.session_state.ml_recommendations = []
    st.session_state.achievements_job_id = None
    if "tag_pills" in st.session_state:
        del st.session_state.tag_pills
    cached_tags.clear()

    steam_id = data.get("steam_id")
    if steam_id:
        started = api.start_library_achievements_job(steam_id)
        if "_error" in started:
            st.warning(f"Достижения не поставлены в очередь: {started['_error']}")
        else:
            st.session_state.achievements_job_id = started.get("job_id")

    st.success(
        f"Библиотека загружена: {len(games)} игр "
        f"за {data.get('duration_ms', 0)} мс."
    )
    return True


@st.fragment(run_every=2)
def _achievements_progress_fragment() -> None:
    """Опрос фоновой задачи достижений (только этот блок)."""
    job_id = st.session_state.get("achievements_job_id")
    if not job_id:
        return

    data = api.get_job(job_id)
    if "_error" in data:
        st.warning(f"Статус достижений недоступен: {data['_error']}")
        return

    state = data.get("state")
    progress = data.get("progress") or 0
    total = data.get("total") or 0

    if state in ("queued", "running"):
        text = (
            f"Достижения догружаются в фоне: {progress}/{total}."
            if total
            else "Достижения догружаются в фоне."
        )
        st.info(text + " Библиотекой можно пользоваться.")
        return

    st.session_state.achievements_job_id = None
    if state == "done":
        st.success("Достижения обновлены.")
    elif state == "interrupted":
        st.warning("Загрузка достижений прервана перезапуском сервера.")
    else:
        st.warning(
            "Не удалось загрузить достижения: "
            f"{data.get('message') or 'неизвестная ошибка'}"
        )
    st.rerun()


def render_library_achievements_job() -> None:
    if st.session_state.get("achievements_job_id"):
        _achievements_progress_fragment()


def render_active_job(region: str) -> None:
    """Показывает прогресс задачи после F5, не блокируя страницу."""
    data = api.get_jobs(kind="top-refresh", key=region)
    if "_error" in data:
        return

    items = data.get("jobs") or []
    if not items:
        return

    job = items[0]
    if job.get("state") not in ("queued", "running"):
        return

    progress = job.get("progress") or 0
    total = job.get("total") or 0
    text = (
        f"Обновление топа выполняется: {progress}/{total}."
        if total
        else "Обновление топа выполняется."
    )
    st.info(
        text
        + " Задача продолжится на сервере; нажмите «Проверить прогресс», "
        "чтобы обновить статус."
    )
    if st.button("Проверить прогресс", key=f"job_progress_{job['id']}"):
        st.rerun()


def render_stale_banner(region: str) -> None:
    """Баннер с кнопкой обновления: сеть запрашивается только по клику."""
    last_update = cached_last_update(region)
    now = datetime.now(UTC)
    if last_update is not None and now - last_update <= timedelta(hours=CACHE_HOURS):
        return

    col_msg, col_btn = st.columns([4, 1])
    with col_msg:
        st.warning(
            "Данные устарели. Показаны сохранённые цены — обновите топ, "
            "чтобы получить свежие."
        )
    with col_btn:
        if st.button(
            "🔄 Обновить", key="stale_refresh_btn", use_container_width=True
        ) and update_top_and_prices(region):
            st.rerun()


def render_library_load_controls(profile_url: str) -> None:
    """Блок загрузки библиотеки."""
    missing_tags = 0
    if st.session_state.library_games:
        missing_tags = len(st.session_state.library_games) - len(
            st.session_state.get("game_tags_map", {})
        )

    if missing_tags > 0:
        col_load, col_update = st.columns(2)
        with col_load:
            if st.button(
                "Загрузить библиотеку", type="primary", use_container_width=True
            ):
                load_library(profile_url)
        with col_update:
            st.button(
                "🔄 Обновить теги",
                use_container_width=True,
                on_click=_reset_tags,
            )
    elif st.button("Загрузить библиотеку", type="primary", use_container_width=True):
        load_library(profile_url)


def _on_tag_change() -> None:
    raw_pills = list(st.session_state.tag_pills)
    if "+" in raw_pills:
        raw_pills.remove("+")
        st.session_state.expand_tags = True
        st.session_state.tag_pills = raw_pills
    elif "-" in raw_pills:
        raw_pills.remove("-")
        st.session_state.expand_tags = False
        st.session_state.tag_pills = raw_pills
    st.session_state.selected_tags = raw_pills.copy()
    st.session_state.display_limit = 30


@st.fragment
def render_library_grid() -> None:
    """Теги и сетка библиотеки: клики перерисовывают только этот фрагмент."""
    games = st.session_state.library_games
    if not games:
        st.info("В библиотеке нет игр.")
        return

    if not st.session_state.get("tags_fetched"):
        with st.spinner("Загружаем теги из базы..."):
            appids_tuple = tuple(game["appid"] for game in games)
            db_tags = cached_tags(appids_tuple)

            game_tags_map: dict[int, list[str]] = {}
            all_tags_count: dict[str, int] = {}
            for appid_str, tags_str in db_tags.items():
                appid = int(appid_str)
                tags_list = [tag.strip() for tag in tags_str.split(",") if tag.strip()]
                game_tags_map[appid] = tags_list
                for tag in tags_list:
                    all_tags_count[tag] = all_tags_count.get(tag, 0) + 1

            st.session_state.game_tags_map = game_tags_map
            sorted_tag_counts = sorted(
                all_tags_count.items(), key=lambda item: item[1], reverse=True
            )
            st.session_state.all_tags_list = [tag for tag, _ in sorted_tag_counts]
            st.session_state.tags_fetched = True

            missing = len(games) - len(game_tags_map)
            if missing > 0:
                st.session_state.tag_fetch_warning = (
                    f"Проанализировано {len(game_tags_map)} из {len(games)} игр. "
                    f"Теги для {missing} игр догрузятся фоновым парсером. "
                    "Нажмите «Обновить теги» позже."
                )

    if st.session_state.get("tag_fetch_warning"):
        st.warning(st.session_state.tag_fetch_warning)
        st.session_state.tag_fetch_warning = None

    all_tags = st.session_state.all_tags_list
    selected_tags = st.session_state.selected_tags
    sorted_tags = sorted(all_tags, key=lambda tag: tag in selected_tags, reverse=True)

    if st.session_state.expand_tags:
        display_tags = sorted_tags
        control_option = "-"
    else:
        display_tags = sorted_tags[: max(19, len(selected_tags))]
        control_option = "+"

    options = display_tags + [control_option]

    if "tag_pills" not in st.session_state:
        st.session_state.tag_pills = selected_tags.copy()

    st.pills(
        "Выберите теги:",
        options=options,
        selection_mode="multi",
        key="tag_pills",
        on_change=_on_tag_change,
    )

    accent = _accent_color()
    dynamic_css = ""
    for appid in st.session_state.selected_appids:
        dynamic_css += (
            f"div.st-key-lib_card_{appid} {{ border-color: {accent} !important; "
            f"box-shadow: 0 0 8px {accent}; }}\n"
        )
    if selected_tags:
        for game in games:
            if game["appid"] in st.session_state.selected_appids:
                continue
            game_tags = st.session_state.game_tags_map.get(game["appid"], [])
            if any(tag in game_tags for tag in selected_tags):
                dynamic_css += (
                    f"div.st-key-lib_card_{game['appid']} {{ "
                    "border-color: #00bfff !important; box-shadow: 0 0 5px #00bfff; }\n"
                )
    st.markdown(f"<style>{dynamic_css}</style>", unsafe_allow_html=True)

    if selected_tags:
        matching = [
            game
            for game in games
            if any(
                tag in st.session_state.game_tags_map.get(game["appid"], [])
                for tag in selected_tags
            )
        ]
        matching_ids = {game["appid"] for game in matching}
        sorted_games = matching + [
            game for game in games if game["appid"] not in matching_ids
        ]
        if matching:
            st.info(
                f"Найдено {len(matching)} игр с выбранными тегами. "
                "Они показаны первыми."
            )
    else:
        sorted_games = games

    games_to_render = sorted_games[: st.session_state.display_limit]
    if not games_to_render:
        st.info("В библиотеке нет игр.")
        return

    cols = st.columns(5)
    for idx, game in enumerate(games_to_render):
        with cols[idx % 5], st.container(key=f"lib_card_{game['appid']}"):
            st.markdown(
                _img_html(game["appid"], game.get("header_image")),
                unsafe_allow_html=True,
            )
            st.markdown(
                "<div style='height:35px;overflow:hidden;font-size:13px;"
                "font-weight:bold;text-align:center;'>"
                f"{_safe(_short_name(game['name'], 25))}</div>",
                unsafe_allow_html=True,
            )
            st.button(
                "Выбрать игру",
                key=f"btn_{game['appid']}",
                on_click=_toggle_appid,
                args=(game["appid"],),
            )

    if len(sorted_games) > st.session_state.display_limit:
        remaining = len(sorted_games) - st.session_state.display_limit
        st.button(
            f"⬇ Показать ещё (осталось {remaining})",
            use_container_width=True,
            on_click=_show_more_games,
        )


@st.fragment
def render_ml_section(region_code: str, region_data: dict) -> None:
    """Режим, кнопка и сетка рекомендаций внутри фрагмента."""

    def on_mode_change() -> None:
        st.session_state.ml_recommendations = []

    ml_mode = st.radio(
        "Выберите, что алгоритм рекомендаций будет брать за основу.",
        options=["selected", "tags", "library"],
        format_func=lambda value: {
            "selected": "По выбранным играм",
            "tags": "По выбранным тегам",
            "library": "На основе всей библиотеки",
        }[value],
        horizontal=True,
        on_change=on_mode_change,
    )

    if st.button("Получить рекомендацию", type="primary", use_container_width=True):
        if (
            not st.session_state.selected_appids
            and not st.session_state.selected_tags
            and ml_mode != "library"
        ):
            st.warning(
                "Выберите хотя бы одну игру или тег, либо переключитесь в режим "
                "'На основе всей библиотеки'."
            )
        else:
            games_with_tags = sum(
                1
                for appid in st.session_state.selected_appids
                if st.session_state.game_tags_map.get(appid)
            )
            games_without_tags = len(st.session_state.selected_appids) - games_with_tags

            if (
                games_without_tags > 0
                and games_with_tags == 0
                and not st.session_state.selected_tags
                and ml_mode == "selected"
            ):
                st.error(
                    f"У всех выбранных игр ({games_without_tags}) пока нет тегов "
                    "в базе. ML не может построить рекомендацию. Выберите игры "
                    "с синей обводкой (они уже проанализированы) или переключитесь "
                    "на другой режим."
                )
                st.stop()

            if games_without_tags > 0 and ml_mode == "selected":
                st.info(
                    f"ℹ{games_without_tags} из {len(st.session_state.selected_appids)} "
                    "игр пока без тегов и не участвуют в подборе."
                )

            with st.spinner("Подбирает игры..."):
                data = api.recommend(
                    st.session_state.selected_appids,
                    st.session_state.selected_tags,
                    region_code,
                    steam_id=st.session_state.get("steam_id"),
                    mode=ml_mode,
                )

            if "_error" in data:
                st.error(data["_error"])
            else:
                st.session_state.ml_recommendations = data.get("recommendations", [])
                st.session_state.last_ml_mode = ml_mode

    if st.session_state.ml_recommendations:
        st.divider()
        accent = _accent_color()
        cards = [
            _recommendation_card_html(rec, region_data, accent)
            for rec in st.session_state.ml_recommendations
        ]
        _render_html_grid(cards)


# Инициализация сессий
if "region" not in st.session_state: st.session_state.region = None
if "current_tab" not in st.session_state: st.session_state.current_tab = "top"
if "library_games" not in st.session_state: st.session_state.library_games = []
if "achievements_job_id" not in st.session_state: st.session_state.achievements_job_id = None
if "tags_fetched" not in st.session_state: st.session_state.tags_fetched = False
if "selected_appids" not in st.session_state: st.session_state.selected_appids = []
if "selected_tags" not in st.session_state: st.session_state.selected_tags = []
if "all_tags_list" not in st.session_state: st.session_state.all_tags_list = []
if "expand_tags" not in st.session_state: st.session_state.expand_tags = False
if "game_tags_map" not in st.session_state: st.session_state.game_tags_map = {}
if "tag_fetch_warning" not in st.session_state: st.session_state.tag_fetch_warning = None
if "display_limit" not in st.session_state: st.session_state.display_limit = 30
if "scroll_up_trigger" not in st.session_state: st.session_state.scroll_up_trigger = 0
if "scroll_down_trigger" not in st.session_state: st.session_state.scroll_down_trigger = 0
if "steam_id" not in st.session_state: st.session_state.steam_id = None
if "ml_recommendations" not in st.session_state: st.session_state.ml_recommendations = []
if "last_ml_mode" not in st.session_state: st.session_state.last_ml_mode = "selected"

# Восстановление региона из URL после перезагрузки страницы
if st.session_state.region is None:
    qp_region = st.query_params.get("region")
    if qp_region and qp_region in REGIONS:
        st.session_state.region = qp_region

# Экран выбора региона
if st.session_state.region is None:
    col1, col2 = st.columns([2, 1])
    with col1:
        temp_region = st.session_state.get("temp_region", None)
        st.plotly_chart(create_globe(temp_region), width="stretch", config={'displayModeBar': False})
    with col2:
        st.subheader("Выбор региона:", anchor=False)
        available_options = [k for k in REGIONS if k not in MACRO_REGIONS]
        available_options.sort(key=lambda x: REGIONS[x]["name"])
        selected = st.selectbox(
            "Регион", options=available_options, index=None,
            placeholder="Начните вводить...",
            format_func=lambda x: f"{REGIONS[x]['name']} ({REGIONS[x]['currency']})",
            key="temp_region", label_visibility="collapsed"
        )
        st.write("")
        if st.button("Подтвердить и войти", type="primary", width="stretch"):
            if selected is None:
                st.error("Пожалуйста, выберите регион.")
            else:
                st.session_state.region = selected
                st.query_params["region"] = selected
                st.rerun()

# Главная страница
else:
    region_code = st.session_state.region
    region_data = REGIONS[region_code]

    with st.container(key=f"anchor_top_{st.session_state.scroll_up_trigger}"):
        st.markdown("")

    with st.container(horizontal=True, key="top_nav_container"):
        if st.button("Лидеры продаж", key="nav_top",
                     type="primary" if st.session_state.current_tab == "top" else "secondary"):
            st.session_state.current_tab = "top"; st.rerun()
        if st.button("Получить рекомендацию", key="nav_ml",
                     type="primary" if st.session_state.current_tab == "ml" else "secondary"):
            st.session_state.current_tab = "ml"; st.rerun()
            
    if st.session_state.current_tab == "top":
        col_title, col_btn1, col_btn2 = st.columns([3, 1, 1])
        
        with col_title:
            st.title(f"Лидеры продаж в регионе {region_data['name']}", anchor=False)
            
        with col_btn1:
            if st.button(
                "Обновить Топ", use_container_width=True
            ) and update_top_and_prices(region_code):
                st.rerun()
                
        with col_btn2:
            if st.button("Сменить регион", type="primary", use_container_width=True):
                st.session_state.region = None
                st.query_params.clear()
                if "temp_region" in st.session_state: del st.session_state.temp_region
                st.rerun()

        st.write(f"Цены указаны в **{region_data['currency']} ({region_data['symbol']})**")

        render_active_job(region_code)

        render_stale_banner(region_code)

        st.divider()

        top_data = api.get_saved_top(region_code)
        if "_error" in top_data:
            st.error(top_data["_error"])
            games = []
        else:
            games = top_data.get("games", [])

        if not games:
            st.error("Игры не найдены.")
        else:
            accent = _accent_color()
            _render_html_grid(
                [_top_card_html(game, region_data, accent) for game in games]
            )

    elif st.session_state.current_tab == "ml":
        profile_url = st.text_input(
            "Ссылка на профиль Steam",
            placeholder="Ссылка на профиль Steam",
            label_visibility="collapsed",
        )
        render_library_load_controls(profile_url)
        render_library_achievements_job()

        if st.session_state.library_games:
            st.divider()
            render_ml_section(region_code, region_data)
            st.divider()
            render_library_grid()

    with st.container(key=f"anchor_bottom_{st.session_state.scroll_down_trigger}"):
        st.markdown("")

    with st.container(key="scroll_controls"):
        if st.button("⬆", key="scroll_up_btn"):
            scroll_to_element(f"anchor_top_{st.session_state.scroll_up_trigger}", scroll_mode="smooth")
            st.session_state.scroll_up_trigger += 1
            
        if st.button("⬇", key="scroll_down_btn"):
            scroll_to_element(f"anchor_bottom_{st.session_state.scroll_down_trigger}", scroll_mode="smooth")
            st.session_state.scroll_down_trigger += 1