import math
import os
import re
from datetime import UTC, datetime

from sqlmodel import Session, func, select

from app.db.models import Game, GameTag, PriceHistory, UserGame

# Версия ранкера: "v1" (по умолчанию) или "legacy" (замороженная версия).
# Переключается аргументом version или переменной RECS_VERSION.
RECS_VERSION_DEFAULT = "v1"

MMR_LAMBDA = 0.75
MMR_POOL = 300
FRANCHISE_LIMIT = 2
# В top-8 не больше двух игр одного издателя.
PUBLISHER_LIMIT = 2
PUBLISHER_WINDOW = 8
UNPLAYED_WEIGHT = 0.15
MAX_PROFILE_WEIGHT = 3.0
GENRE_WEIGHT = 0.5
FRESH_YEARS = 2
MMR_TAG_LIMIT = 5
# Content-gate и catalog-prior: top-N по контенту, затем
# (content/max) * (1 + log1p(reviews))^alpha. Отключается через
# RECS_GATE_POOL=0 / RECS_POP_ALPHA=0.
GATE_POOL_DEFAULT = 50
POP_ALPHA_DEFAULT = 0.5
# Служебные слова, которые не считаются частью названия франшизы.
NAME_STOPWORDS = frozenset({"the", "of", "a", "an", "and", "or", "in", "to", "s"})

# Юридические суффиксы и платформенные приписки в developers/publishers.
LEGAL_SUFFIXES = frozenset(
    {
        "inc", "ltd", "llc", "co", "corp", "corporation", "gmbh", "a/s",
        "s.a", "sa", "ab", "oy", "pty", "pte", "limited", "company", "ag",
        "sarl", "bv", "nv",
    }
)
# Порт-студии: их совпадение не означает жанрового сходства. Список узкий,
# чтобы не отбрасывать студии с собственными играми.
PORTING_STUDIOS = frozenset(
    {
        "feral interactive", "qloc", "aspyr", "nixxes", "virtual programming",
        "transgaming", "icculus", "dotemu", "panic button", "bluepoint games",
        "grove street games", "virtuos", "mass media", "high voltage software",
        "pipeworks software", "other ocean", "blind squirrel games",
        "double eleven", "iron galaxy",
    }
)
ENTITY_SYMBOL_RE = re.compile(r"[™®©]")
ENTITY_PLATFORM_RE = re.compile(
    r"\((?:mac|linux|windows|pc|mobile|ios|android|vr|console)\)",
    re.IGNORECASE,
)
# Зонтичные бренды: префикс (Tom Clancy, Star Wars) не склеивает разные серии.
FRANCHISE_UMBRELLAS = (
    "tom clancy", "star wars", "warhammer", "the lord of the rings", "middle earth",
)
ROMAN_NUMERALS = frozenset(
    {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}
)
# Аббревиатуры через точку (S.T.A.L.K.E.R.) схлопываются в одно слово.
DOTTED_ACRONYM_RE = re.compile(r"(?<![a-z0-9])(?:[a-z]\.){2,}")
DOTTED_ACRONYM_HEAD_RE = re.compile(r"^(?:[a-z]\.){2,}\s*\d*$")

# Сглаженная доля положительных отзывов: prior 40/50 и мягкий бонус за объём.
QUALITY_PRIOR_POS = 40.0
QUALITY_PRIOR_TOTAL = 50.0
QUALITY_CONFIDENCE_FLOOR = 0.85
QUALITY_CONFIDENCE_SCALE = 1000.0

# Ограничение вклада тегов: число тегов у игры не даёт преимущества.
MATCH_TAG_CAP = 8
# Мультиплеерные теги: при малой их доле в профиле кандидат с PvP/MOBA
# получает мягкий штраф.
MULTIPLAYER_MARKERS = (
    "Multiplayer",
    "MOBA",
    "eSports",
    "Massively Multiplayer",
    "PvP",
)
MP_SHARE_THRESHOLD = 0.25
MP_MISMATCH_PENALTY = 0.75

# Необязательные шаги ранкера (по умолчанию выключены), включаются через
# RECS_ENABLED_STEPS: 6 — жанровый fallback, 7 — свежесть, 10 — cap тегов,
# 11 — косинусная нормализация, 12 — штраф за мультиплеер, 51/52 — цена и скидки.
_DEFAULT_OFF_STEPS: frozenset[int] = frozenset({6, 7, 10, 11, 12, 51, 52})


def _parse_steps(name: str) -> frozenset[int]:
    return frozenset(
        int(part)
        for part in os.environ.get(name, "").replace(" ", "").split(",")
        if part.strip().isdigit()
    )


_DISABLED_STEPS = _parse_steps("RECS_DISABLED_STEPS")
_ENABLED_STEPS = _parse_steps("RECS_ENABLED_STEPS")


def _step(number: int) -> bool:
    """Проверяет, включён ли шаг ранкера (RECS_ENABLED_STEPS / RECS_DISABLED_STEPS)."""
    if number in _DISABLED_STEPS:
        return False
    return not (number in _DEFAULT_OFF_STEPS and number not in _ENABLED_STEPS)


def _mmr_lambda() -> float:
    """Коэффициент λ для MMR (RECS_MMR_LAMBDA)."""
    try:
        value = float(os.environ.get("RECS_MMR_LAMBDA", MMR_LAMBDA))
    except ValueError:
        return MMR_LAMBDA
    return min(1.0, max(0.0, value))


def _gate_pool() -> int:
    """Размер content-gate перед MMR; 0 — выключено."""
    try:
        return max(0, int(os.environ.get("RECS_GATE_POOL", str(GATE_POOL_DEFAULT))))
    except ValueError:
        return GATE_POOL_DEFAULT


def _pop_alpha() -> float:
    """Сила catalog-prior внутри content-gate; 0 — выключено."""
    try:
        return max(
            0.0, float(os.environ.get("RECS_POP_ALPHA", str(POP_ALPHA_DEFAULT)))
        )
    except ValueError:
        return POP_ALPHA_DEFAULT


def calculate_game_weight(
    playtime_forever: int,
    achievements_unlocked: int,
    achievements_total: int,
    rtime_last_played: int,
    is_multiplayer: bool,
):
    playtime_hours = playtime_forever / 60.0
    base_weight = math.log(1 + playtime_hours) if playtime_hours > 0 else 0.5

    ach_ratio = (
        (achievements_unlocked / achievements_total) if achievements_total > 0 else 0
    )
    ach_multiplier = 1 + ach_ratio

    now_ts = int(datetime.now(UTC).timestamp())
    days_since_played = (
        (now_ts - rtime_last_played) / (3600 * 24) if rtime_last_played > 0 else 999
    )

    if days_since_played <= 14:
        recency_mult = 1.5
    elif days_since_played <= 365:
        recency_mult = 1.0
    elif days_since_played <= 730:
        recency_mult = 0.7
    else:
        recency_mult = 0.4

    mp_penalty = 0.8 if is_multiplayer else 1.0

    raw_weight = base_weight * ach_multiplier * recency_mult * mp_penalty

    # Квадратный корень сглаживает разрыв между 200 и 30 часами.
    return math.sqrt(raw_weight)


# Вспомогательные функции

JUNK_MARKERS = (
    "dlc", "demo", "beta", "server", "soundtrack", "expansion",
    "teaser", "prologue", "trial", "benchmark", "pts",
)
# Границы слова обязательны: иначе demo внутри demon и server внутри observer
# считаются мусором.
JUNK_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(marker) for marker in JUNK_MARKERS) + r")\b"
)

EDITION_MARKERS = (
    "game of the year edition",
    "definitive edition",
    "complete edition",
    "deluxe edition",
    "ultimate edition",
    "enhanced edition",
    "gold edition",
    "remastered",
    "remake",
)


def _split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _normalize_entity(value: str) -> str:
    """Нижний регистр, без платформенных скобок и юридических суффиксов."""
    lowered = (value or "").lower()
    lowered = ENTITY_SYMBOL_RE.sub(" ", lowered)
    lowered = ENTITY_PLATFORM_RE.sub(" ", lowered)
    words = [
        word.strip(" .,") for word in lowered.split() if word.strip(" .,")
    ]
    while words and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def _display_entity(value: str) -> str:
    """Человекочитаемое имя без суффиксов, но с исходным регистром."""
    cleaned = ENTITY_SYMBOL_RE.sub(" ", value or "")
    cleaned = ENTITY_PLATFORM_RE.sub(" ", cleaned)
    words = [
        word.strip(" .,") for word in cleaned.split() if word.strip(" .,")
    ]
    while words and words[-1].lower() in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def _is_porting_studio(value: str) -> bool:
    name = _normalize_entity(value)
    return any(name == studio or name.startswith(studio + " ") for studio in PORTING_STUDIOS)


def _entity_set(value: str | None, *, drop_ports: bool = False) -> set[str]:
    entities = {_normalize_entity(part) for part in _split_csv(value)}
    entities.discard("")
    if drop_ports:
        entities = {entity for entity in entities if not _is_porting_studio(entity)}
    return entities


def _game_tokens(game: Game, limit: int = MMR_TAG_LIMIT) -> tuple[list[str], bool]:
    """Теги игры; при их отсутствии — жанры с половинным весом.

    Возвращает (tokens, is_genre_fallback).
    """
    tags = _split_csv(game.tags)
    if tags:
        return tags[:limit], False
    genres = _split_csv(game.genres)
    return genres[:limit], bool(genres)


def _normalize_name(name: str | None) -> str:
    """Нормализация для дедупа каталога: символы, издания, пунктуация."""
    lowered = (name or "").lower()
    for symbol in ("™", "®", "©"):
        lowered = lowered.replace(symbol, " ")
    # Хвостовые уточнения в скобках: "(2014)", "[Deluxe]" и т.п.
    while True:
        start = lowered.rfind("(")
        if start == -1 or lowered.rfind(")") < start:
            break
        lowered = lowered[:start] + " " + lowered[lowered.rfind(")") + 1 :]
    for marker in EDITION_MARKERS:
        lowered = lowered.replace(marker, " ")
    cleaned = "".join(ch if ch.isalnum() else " " for ch in lowered)
    return " ".join(cleaned.split())


def _franchise_key(game: Game) -> str:
    """Ключ франшизы по значимым словам названия.

    Разработчик не входит в ключ: ремастеры часто делают другие студии.
    Притяжательные срезаются, точечные аббревиатуры схлопываются,
    зонтичные префиксы (Tom Clancy, Star Wars, Warhammer) не считаются
    франшизой сами по себе; номера и римские цифры в ключ не входят.
    """
    raw = (game.name or "").lower()
    acronym_head = False
    if ":" in raw:
        head_raw = raw.split(":", 1)[0].strip()
        acronym_head = bool(DOTTED_ACRONYM_HEAD_RE.match(head_raw))
    raw = DOTTED_ACRONYM_RE.sub(lambda match: match.group(0).replace(".", ""), raw)
    raw = re.sub(r"'s\b", "", raw)
    raw = raw.replace("'", "").replace("’", "")

    if ":" in raw:
        head, _tail = raw.split(":", 1)
        head_words = [
            word
            for word in _normalize_name(head).split()
            if word not in NAME_STOPWORDS
        ]
        if len(head_words) >= 3 or (acronym_head and head_words):
            raw = head

    words = [
        word
        for word in _normalize_name(raw).split()
        if word not in NAME_STOPWORDS
        and not word.isdigit()
        and word not in ROMAN_NUMERALS
    ]

    text = " ".join(words)
    for umbrella in FRANCHISE_UMBRELLAS:
        if text == umbrella:
            return text
        if text.startswith(umbrella + " "):
            text = text[len(umbrella) + 1 :]
            break

    key = " ".join(text.split()[:2])
    return key or _normalize_name(game.name)


def _is_junk(game: Game) -> bool:
    if game.app_type and game.app_type != "game":
        return True
    lowered = (game.name or "").lower()
    return bool(JUNK_PATTERN.search(lowered))


def _jaccard(left: set[str], right: set[str]) -> float:
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def _percentile(values: list[int], percent: float) -> int | None:
    """Nearest-rank перцентиль; ``None`` для пустого списка."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(percent / 100.0 * len(ordered)) - 1
    return ordered[max(0, min(len(ordered) - 1, rank))]


def _price_multiplier(
    price: float, p75: float, p90: float
) -> float:
    if price <= 0:
        return 1.0
    if price <= p75:
        return 1.0
    if price <= p90:
        return 0.85
    if price <= 1.5 * p90:
        return 0.6
    return 0.35


def _quality(pos: int, neg: int) -> float:
    """Сглаженная доля положительных отзывов: prior задаёт нижнюю границу,
    объём выборки повышает уверенность.
    """
    total = pos + neg
    ratio = (pos + QUALITY_PRIOR_POS) / (total + QUALITY_PRIOR_TOTAL)
    confidence = QUALITY_CONFIDENCE_FLOOR + (
        1.0 - QUALITY_CONFIDENCE_FLOOR
    ) * min(1.0, math.log1p(total) / math.log1p(QUALITY_CONFIDENCE_SCALE))
    return ratio * confidence


def _reasons_for(
    matched_tags: list[tuple[str, float]],
    matched_dev: str | None,
    discount: int,
    tokens: list[str],
    tag_idf: dict[str, float] | None = None,
) -> list[str]:
    # Причины выбираются по редкости тега, а не по накопленному весу.
    ordered = sorted(
        matched_tags,
        key=lambda item: (tag_idf or {}).get(item[0], item[1]),
        reverse=True,
    )
    reasons = [tag for tag, _weight in ordered[:2]]
    if matched_dev:
        reasons.append(f"From {matched_dev}")
    if discount >= 50:
        reasons.append(f"−{discount}%")
    if not reasons:
        reasons.append(tokens[0] if tokens else "Popular pick")
    # Без повторов, порядок сохраняется.
    unique: list[str] = []
    for reason in reasons:
        if reason not in unique:
            unique.append(reason)
    return unique


def _match_score(value: float, best: float) -> int:
    """Индекс соответствия: 100 у лучшей игры, остальные — пропорционально скору."""
    if best <= 0:
        return 100
    return max(1, round(100 * value / best))


def _diversify_mmr(
    candidates: list[dict],
    limit: int,
    lambda_value: float,
    seed_games: tuple[Game, ...] = (),
) -> list[tuple[Game, float, dict]]:
    """MMR-диверсификация и лимиты франшизы и издателя.

    seed_games — уже выбранные игры: их франшизы сразу занимают слот лимита.
    """
    pool = list(candidates[:MMR_POOL])
    max_score = pool[0]["score"] if pool else 0.0
    franchise_counts: dict[str, int] = {}
    for game in seed_games:
        key = _franchise_key(game)
        franchise_counts[key] = max(franchise_counts.get(key, 0), 1)
    publisher_counts: dict[str, int] = {}
    final: list[tuple[Game, float, dict]] = []

    def _pick(ignore_publisher: bool) -> int:
        best_index = -1
        best_value = -math.inf
        for index, cand in enumerate(pool):
            key = _franchise_key(cand["game"])
            if franchise_counts.get(key, 0) >= FRANCHISE_LIMIT:
                continue
            if not ignore_publisher and len(final) < PUBLISHER_WINDOW:
                publishers = _entity_set(
                    cand["game"].publishers, drop_ports=True
                )
                if any(
                    publisher_counts.get(publisher, 0) >= PUBLISHER_LIMIT
                    for publisher in publishers
                ):
                    continue
            similarity = max(
                (
                    _jaccard(cand["tokens"], selected[2]["tokens"])
                    for selected in final
                ),
                default=0.0,
            )
            normalized = (cand["score"] / max_score) if max_score > 0 else 0.0
            value = lambda_value * normalized - (1 - lambda_value) * similarity
            if value > best_value:
                best_index = index
                best_value = value
        return best_index

    while pool and len(final) < limit:
        best_index = _pick(ignore_publisher=False)
        if best_index < 0:
            # Издательский лимит не должен оставлять список недозаполненным.
            best_index = _pick(ignore_publisher=True)
        if best_index < 0:
            break
        chosen = pool.pop(best_index)
        final.append((chosen["game"], chosen["score"], chosen))
        key = _franchise_key(chosen["game"])
        franchise_counts[key] = franchise_counts.get(key, 0) + 1
        if len(final) <= PUBLISHER_WINDOW:
            for publisher in _entity_set(
                chosen["game"].publishers, drop_ports=True
            ):
                publisher_counts[publisher] = publisher_counts.get(publisher, 0) + 1

    return final


def _legacy_recommendations(
    session: Session,
    steam_id: str,
    selected_appids: list[int],
    selected_tags: list[str],
    region: str,
    mode: str,
    limit: int,
    exclude_appids: list[int] | None,
):
    """Замороженная версия ранкера для сравнения и отката."""
    # 1. IDF
    tag_counts = session.exec(
        select(GameTag.tag, func.count(GameTag.appid)).group_by(GameTag.tag)
    ).all()
    idf_map = {tag: 1.0 / math.log(1 + count) for tag, count in tag_counts}

    # 2. Профиль
    user_profile_tags = {}
    user_devs = set()
    user_pubs = set()

    ug_records = session.exec(
        select(UserGame).where(UserGame.steam_id == steam_id)
    ).all()
    user_games_map = {ug.appid: ug for ug in ug_records}
    all_user_appids = list(user_games_map.keys())

    if mode == "tags" or not selected_appids and not all_user_appids:
        for t in selected_tags:
            user_profile_tags[t] = 5.0 * idf_map.get(t, 1.0)
    else:
        games_with_weights = []
        target_appids = (
            selected_appids
            if mode == "selected" and selected_appids
            else all_user_appids
        )

        for appid in target_appids:
            ug = user_games_map.get(appid)
            game = session.get(Game, appid)
            if not game:
                continue

            if ug:
                tags_str = game.tags or ""
                is_mp = any(
                    mp in tags_str
                    for mp in [
                        "Multiplayer",
                        "MOBA",
                        "eSports",
                        "Massively Multiplayer",
                    ]
                )
                weight = calculate_game_weight(
                    ug.playtime_forever,
                    ug.achievements_unlocked,
                    ug.achievements_total,
                    ug.rtime_last_played,
                    is_mp,
                )
            else:
                weight = 1.5  # вес игр без статистики

            games_with_weights.append((game, weight))

        games_with_weights.sort(key=lambda x: x[1], reverse=True)
        if mode == "library":
            games_with_weights = games_with_weights[:10]

        target_ids = [g.appid for g, w in games_with_weights]
        all_target_tags = session.exec(
            select(GameTag).where(GameTag.appid.in_(target_ids))
        ).all()
        tags_by_appid = {}
        for gt in all_target_tags:
            tags_by_appid.setdefault(gt.appid, []).append(gt.tag)

        for game, weight in games_with_weights:
            for t in tags_by_appid.get(game.appid, []):
                user_profile_tags[t] = user_profile_tags.get(t, 0) + (
                    weight * idf_map.get(t, 1.0)
                )

            if game.developers:
                for dev in game.developers.split(", "):
                    user_devs.add(dev.strip())
            if game.publishers:
                for pub in game.publishers.split(", "):
                    user_pubs.add(pub.strip())

    if mode != "tags":
        for t in selected_tags:
            user_profile_tags[t] = user_profile_tags.get(t, 0) + (
                5.0 * idf_map.get(t, 1.0)
            )

    # 3. Максимальная цена в библиотеке
    max_price_in_lib = 2000.0  # значение по умолчанию
    if all_user_appids:
        max_price_record = session.exec(
            select(func.max(PriceHistory.final_price)).where(
                PriceHistory.appid.in_(all_user_appids),
                PriceHistory.region == region,
                PriceHistory.final_price > 0,
            )
        ).first()

        if max_price_record:
            max_price_in_lib = max_price_record / 100.0

    # 4. Кандидаты (исключаем уже купленные, выбранные и явно заданные игры)
    exclude_ids = list(
        set(all_user_appids) | set(selected_appids) | set(exclude_appids or [])
    )
    candidates = session.exec(select(Game).where(Game.appid.notin_(exclude_ids))).all()

    candidate_ids = [c.appid for c in candidates]
    cand_tags = session.exec(
        select(GameTag).where(GameTag.appid.in_(candidate_ids))
    ).all()
    cand_tags_map = {}
    for gt in cand_tags:
        cand_tags_map.setdefault(gt.appid, []).append(gt.tag)

    prices_stmt = (
        select(PriceHistory.appid, PriceHistory.final_price)
        .where(
            PriceHistory.appid.in_(candidate_ids), PriceHistory.region == region
        )
        .order_by(PriceHistory.id.desc())
    )
    prices_raw = session.exec(prices_stmt).all()
    prices_map = {}
    for appid, price in prices_raw:
        if appid not in prices_map:
            prices_map[appid] = price

    scored_candidates = []

    for game in candidates:
        content_score = 0.0

        for t in cand_tags_map.get(game.appid, []):
            if t in user_profile_tags:
                content_score += user_profile_tags[t]

        if game.developers:
            for dev in game.developers.split(", "):
                if dev.strip() in user_devs:
                    content_score += 2.0

        if game.publishers:
            for pub in game.publishers.split(", "):
                if pub.strip() in user_pubs:
                    content_score += 1.1

        if content_score == 0:
            continue

        # Quality
        pos = (
            game.total_positive
            if game.total_positive and game.total_positive > 0
            else 0
        )
        neg = (
            game.total_negative
            if game.total_negative and game.total_negative > 0
            else 0
        )
        total_reviews = pos + neg

        if total_reviews > 0:
            ratio = pos / total_reviews
            quality_mult = 0.5 + (ratio / 2)
        else:
            quality_mult = 0.7

        # Price
        raw_price = prices_map.get(game.appid, 0)
        current_price = (raw_price / 100.0) if raw_price > 0 else 0.0

        if current_price == 0:
            price_mult = 1.0
        else:
            price_ratio = current_price / max_price_in_lib
            if price_ratio <= 1.0:
                price_mult = 1.0
            elif price_ratio <= 1.5:
                price_mult = 0.7
            else:
                price_mult = 0.4

        final_score = content_score * quality_mult * price_mult

        if final_score > 0:
            scored_candidates.append(
                {
                    "game": game,
                    "score": final_score,
                    "top_tags": set(
                        cand_tags_map.get(game.appid, [])[:5]
                    ),  # пять главных тегов для сравнения
                }
            )

    # Диверсификация: мягкие штрафы
    scored_candidates.sort(key=lambda x: x["score"], reverse=True)

    final_recommendations = []
    already_recommended_devs = set()
    already_recommended_tags = set()

    for cand in scored_candidates:
        if len(final_recommendations) >= limit:
            break

        game = cand["game"]
        score = cand["score"]
        top_tags = cand["top_tags"]

        penalty_mult = 1.0

        # Штраф за того же разработчика
        if game.developers:
            devs = {d.strip() for d in game.developers.split(", ")}
            common_devs = devs.intersection(already_recommended_devs)

            if common_devs:
                # Множитель 0.8, чтобы игра не улетала в конец списка.
                penalty_mult *= 0.8

        # Штраф за совпадение тегов
        if len(top_tags.intersection(already_recommended_tags)) >= 2:
            # Множитель 0.9 при совпадении двух и более главных тегов.
            penalty_mult *= 0.9

        adjusted_score = score * penalty_mult

        if adjusted_score > 0:
            final_recommendations.append((game, round(adjusted_score, 2)))

            # Запоминаем разработчиков и теги для следующих кандидатов.
            if game.developers:
                already_recommended_devs.update(
                    {d.strip() for d in game.developers.split(", ")}
                )
            already_recommended_tags.update(top_tags)

    # Если после штрафов список неполный, дозаполняем его.
    if len(final_recommendations) < limit:
        for cand in scored_candidates:
            if cand["game"].appid not in [
                r[0].appid for r in final_recommendations
            ]:
                final_recommendations.append(
                    (cand["game"], round(cand["score"], 2))
                )
                if len(final_recommendations) >= limit:
                    break

    # Cold-start: пустой профиль — рекомендации по популярности.
    if not final_recommendations:
        popular = session.exec(
            select(Game)
            .where(Game.appid.notin_(exclude_ids))
            .order_by(Game.total_positive.desc())
            .limit(limit)
        ).all()
        final_recommendations = [
            (g, float(g.total_positive or 0)) for g in popular
        ]

    # Нормировка баллов в 0–100 относительно максимума.
    final_recommendations.sort(key=lambda x: x[1], reverse=True)
    if final_recommendations:
        max_score = max(s for _, s in final_recommendations)
        if max_score > 0:
            final_recommendations = [
                (g, round(s / max_score * 100)) for g, s in final_recommendations
            ]
        else:
            final_recommendations = [
                (g, 100 - i) for i, (g, _) in enumerate(final_recommendations)
            ]
    return final_recommendations


def _recommend_v1(
    session: Session,
    steam_id: str,
    selected_appids: list[int],
    selected_tags: list[str],
    region: str,
    mode: str,
    limit: int,
    exclude_appids: list[int] | None,
    with_reasons: bool,
):
    now_year = datetime.now(UTC).year

    # 1. IDF по тегам каталога.
    tag_counts = session.exec(
        select(GameTag.tag, func.count(GameTag.appid)).group_by(GameTag.tag)
    ).all()
    idf_map = {tag: 1.0 / math.log(1 + count) for tag, count in tag_counts}

    # 2. Профиль пользователя.
    ug_records = session.exec(
        select(UserGame).where(UserGame.steam_id == steam_id)
    ).all()
    user_games_map = {ug.appid: ug for ug in ug_records}
    user_game_ids = list(user_games_map.keys())

    user_profile_tags: dict[str, float] = {}
    user_devs: set[str] = set()
    user_pubs: set[str] = set()

    if mode == "tags" or not selected_appids and not user_game_ids:
        for tag in selected_tags:
            user_profile_tags[tag] = 5.0 * idf_map.get(tag, 1.0)
    else:
        target_appids = (
            selected_appids
            if mode == "selected" and selected_appids
            else user_game_ids
        )
        games_with_weights: list[tuple[Game, float]] = []

        for appid in target_appids:
            ug = user_games_map.get(appid)
            game = session.get(Game, appid)
            if not game:
                continue

            if ug:
                tags_str = game.tags or ""
                is_mp = any(
                    marker in tags_str
                    for marker in (
                        "Multiplayer",
                        "MOBA",
                        "eSports",
                        "Massively Multiplayer",
                    )
                )
                weight = calculate_game_weight(
                    ug.playtime_forever,
                    ug.achievements_unlocked,
                    ug.achievements_total,
                    ug.rtime_last_played,
                    is_mp,
                )
            else:
                weight = 1.5

            never_played = (
                (ug.playtime_forever or 0) <= 0 and (ug.rtime_last_played or 0) <= 0
            ) if ug else False
            if _step(31) and never_played:
                weight = UNPLAYED_WEIGHT
            if _step(33):
                weight = min(weight, MAX_PROFILE_WEIGHT)

            if _step(7) and ug and (ug.playtime_2weeks or 0) > 0:
                weight *= 1.2

            games_with_weights.append((game, weight))

        # В режиме library профиль не обрезается до топ-10.
        if mode == "library" and not _step(32):
            games_with_weights = games_with_weights[:10]

        for game, weight in games_with_weights:
            tokens, is_genre = _game_tokens(game, limit=1000)
            if is_genre and not _step(6):
                tokens, is_genre = [], False
            token_weight = weight * (GENRE_WEIGHT if is_genre else 1.0)
            for tag in tokens:
                user_profile_tags[tag] = user_profile_tags.get(tag, 0.0) + (
                    token_weight * idf_map.get(tag, 1.0)
                )

            user_devs.update(_entity_set(game.developers, drop_ports=True))
            user_pubs.update(_entity_set(game.publishers, drop_ports=True))

    if mode != "tags":
        for tag in selected_tags:
            user_profile_tags[tag] = user_profile_tags.get(tag, 0.0) + (
                5.0 * idf_map.get(tag, 1.0)
            )

    if _step(34):
        norm = math.sqrt(sum(value * value for value in user_profile_tags.values()))
        if norm > 0:
            user_profile_tags = {
                tag: value / norm for tag, value in user_profile_tags.items()
            }

    # Доля мультиплеерных тегов в профиле.
    profile_total = sum(user_profile_tags.values())
    mp_weight = sum(
        weight
        for tag, weight in user_profile_tags.items()
        if tag in MULTIPLAYER_MARKERS
    )
    mp_share = (mp_weight / profile_total) if profile_total > 0 else 0.0

    # 3. Ценовые пороги библиотеки (p75/p90; fallback 2000 ₽).
    library_prices: dict[int, int] = {}
    library_price_rows: list[PriceHistory] = []
    if user_game_ids:
        library_price_rows = list(
            session.exec(
                select(PriceHistory)
                .where(
                    PriceHistory.appid.in_(user_game_ids),
                    PriceHistory.region == region,
                    PriceHistory.final_price > 0,
                )
                .order_by(PriceHistory.id.desc())
            ).all()
        )
        for row in library_price_rows:
            library_prices.setdefault(row.appid, row.final_price)

    fallback_price = 2000.0
    price_values = [
        price // 100 for price in library_prices.values() if price > 1
    ]
    p75 = float(_percentile(price_values, 75) or fallback_price)
    p90 = float(_percentile(price_values, 90) or fallback_price)
    max_price_in_lib = (
        max(row.final_price for row in library_price_rows) / 100.0
        if library_price_rows
        else fallback_price
    )

    # 4. Кандидаты.
    exclude_ids = list(
        set(user_game_ids) | set(selected_appids) | set(exclude_appids or [])
    )
    candidates = session.exec(
        select(Game).where(Game.appid.notin_(exclude_ids))
    ).all()

    if _step(8):
        deduped: dict[str, Game] = {}
        for game in candidates:
            if _is_junk(game):
                continue
            key = _normalize_name(game.name) or f"appid:{game.appid}"
            current = deduped.get(key)
            if current is None or (game.total_positive or 0) > (
                current.total_positive or 0
            ):
                deduped[key] = game
        candidates = list(deduped.values())

    candidate_ids = [game.appid for game in candidates]
    cand_tags = session.exec(
        select(GameTag).where(GameTag.appid.in_(candidate_ids))
    ).all()
    cand_tags_map: dict[int, list[str]] = {}
    for gt in cand_tags:
        cand_tags_map.setdefault(gt.appid, []).append(gt.tag)

    prices_rows = session.exec(
        select(
            PriceHistory.appid,
            PriceHistory.final_price,
            PriceHistory.discount_percent,
        )
        .where(
            PriceHistory.appid.in_(candidate_ids), PriceHistory.region == region
        )
        .order_by(PriceHistory.id.desc())
    ).all()
    prices_map: dict[int, tuple[int, int]] = {}
    for appid, final_price, discount in prices_rows:
        prices_map.setdefault(appid, (final_price, discount))

    scored_candidates: list[dict] = []

    for game in candidates:
        tokens, is_genre = _game_tokens(game, limit=1000)
        if is_genre and not _step(6):
            tokens, is_genre = [], False
        token_mult = GENRE_WEIGHT if is_genre else 1.0
        matched_tags: list[tuple[str, float]] = []
        for tag in tokens:
            weight = user_profile_tags.get(tag, 0.0)
            if weight > 0:
                matched_tags.append((tag, weight))

        if _step(10):
            # Ограничиваем вклад тегов: иначе игра с 20 совпадениями обходит
            # игру с 5 точными совпадениями только за счёт длины списка.
            matched_tags.sort(key=lambda item: item[1], reverse=True)
            matched_tags = matched_tags[:MATCH_TAG_CAP]

        content_score = sum(weight for _tag, weight in matched_tags) * token_mult
        if _step(11) and tokens:
            # Косинусоподобная нормализация: много тегов у игры — не бонус.
            content_score /= math.sqrt(len(tokens))

        if _step(4):
            candidate_devs = _entity_set(game.developers, drop_ports=True)
            candidate_pubs = _entity_set(game.publishers, drop_ports=True)
            dev_hits = len(candidate_devs & user_devs)
            pub_hits = len(candidate_pubs & user_pubs)
            content_score *= (1 + min(0.25 * dev_hits, 0.5)) * (
                1 + min(0.1 * pub_hits, 0.2)
            )
            matched_dev = next(
                (
                    _display_entity(raw_dev)
                    for raw_dev in _split_csv(game.developers)
                    if _normalize_entity(raw_dev) in candidate_devs
                    and _normalize_entity(raw_dev) in user_devs
                ),
                None,
            )
        else:
            matched_dev = None
            for raw_dev in _split_csv(game.developers):
                normalized = _normalize_entity(raw_dev)
                if normalized in user_devs:
                    content_score += 2.0
                    if matched_dev is None:
                        matched_dev = _display_entity(raw_dev)
            for raw_pub in _split_csv(game.publishers):
                if _normalize_entity(raw_pub) in user_pubs:
                    content_score += 1.1

        if content_score == 0:
            continue

        pos = game.total_positive if (game.total_positive or 0) > 0 else 0
        neg = game.total_negative if (game.total_negative or 0) > 0 else 0

        if _step(2):
            quality_mult = _quality(pos, neg)
        else:
            total_reviews = pos + neg
            if total_reviews > 0:
                quality_mult = 0.5 + (pos / total_reviews) / 2
            else:
                quality_mult = 0.7

        raw_price, discount = prices_map.get(game.appid, (0, 0))
        current_price = (raw_price / 100.0) if raw_price > 0 else 0.0

        if _step(51):
            price_mult = _price_multiplier(current_price, p75, p90)
        else:
            if current_price == 0:
                price_mult = 1.0
            else:
                price_ratio = current_price / max_price_in_lib
                if price_ratio <= 1.0:
                    price_mult = 1.0
                elif price_ratio <= 1.5:
                    price_mult = 0.7
                else:
                    price_mult = 0.4

        if _step(52) and discount >= 50:
            price_mult *= 1.15
            if discount >= 75:
                price_mult *= 1.3

        final_score = content_score * quality_mult * price_mult
        if _step(7) and game.release_year and game.release_year >= now_year - FRESH_YEARS:
            final_score *= 1.05
        mp_mismatch = (
            mp_share < MP_SHARE_THRESHOLD
            and any(marker in tokens for marker in MULTIPLAYER_MARKERS)
            and "Co-op" not in tokens
        )
        if _step(12) and mp_mismatch:
            # Co-op не штрафуем: он часто играется соло или вдвоём.
            final_score *= MP_MISMATCH_PENALTY

        if final_score > 0:
            scored_candidates.append(
                {
                    "game": game,
                    "score": final_score,
                    "tokens": set(tokens[:MMR_TAG_LIMIT]),
                    "matched_tags": sorted(
                        matched_tags, key=lambda item: item[1], reverse=True
                    ),
                    "matched_dev": matched_dev,
                    "discount": discount,
                }
            )

    scored_candidates.sort(key=lambda cand: cand["score"], reverse=True)

    # Content-gate и catalog-prior: gate > 0 оставляет top-N по контенту,
    # alpha > 0 переранжирует по (content/max) * (1 + log1p(reviews))^alpha.
    gate = _gate_pool()
    alpha = _pop_alpha()
    if gate > 0:
        scored_candidates = scored_candidates[:gate]
    if alpha > 0 and scored_candidates:
        best_content = max(cand["score"] for cand in scored_candidates)
        if best_content > 0:
            for cand in scored_candidates:
                game = cand["game"]
                reviews = max(0, game.total_positive or 0) + max(
                    0, game.total_negative or 0
                )
                prior = 1.0 + math.log1p(reviews)
                cand["score"] = (cand["score"] / best_content) * (
                    prior**alpha
                )
            scored_candidates.sort(
                key=lambda cand: cand["score"], reverse=True
            )

    scores = sorted(cand["score"] for cand in scored_candidates)

    final: list[tuple[Game, float, dict]] = []

    seed_games = (
        tuple(session.exec(select(Game).where(Game.appid.in_(selected_appids))).all())
        if selected_appids
        else ()
    )

    if _step(1):
        # MMR-диверсификация и лимит франшизы (2 игры).
        final = _diversify_mmr(
            scored_candidates, limit, _mmr_lambda(), seed_games
        )
    else:
        # Мягкие штрафы без MMR (для сравнения).
        recommended_devs: set[str] = set()
        recommended_tags: set[str] = set()
        for cand in scored_candidates:
            if len(final) >= limit:
                break
            game = cand["game"]
            adjusted = cand["score"]
            devs = set(_split_csv(game.developers))
            if devs & recommended_devs:
                adjusted *= 0.8
            if len(cand["tokens"] & recommended_tags) >= 2:
                adjusted *= 0.9
            final.append((game, round(adjusted, 2), cand))
            recommended_devs.update(devs)
            recommended_tags.update(cand["tokens"])

    # Cold-start: профиль пуст — популярность.
    if not final:
        popular = session.exec(
            select(Game)
            .where(Game.appid.notin_(exclude_ids))
            .order_by(Game.total_positive.desc())
            .limit(limit)
        ).all()
        cold_score = max(scores) if scores else 1.0
        final = [
            (game, cold_score, {"tokens": [], "cold": True})
            for game in popular
        ]

    # Сортировка по итоговому скору: индекс соответствия нагляднее пользователю.
    final.sort(key=lambda item: item[1], reverse=True)
    best_value = max((value for _game, value, _meta in final), default=0.0)

    result = []
    for game, value, meta in final:
        score = _match_score(value, best_value) if _step(9) else round(value)
        if with_reasons:
            reasons = _reasons_for(
                meta.get("matched_tags", []),
                meta.get("matched_dev"),
                meta.get("discount", 0),
                meta.get("tokens", []),
                idf_map,
            )
            result.append((game, score, reasons))
        else:
            result.append((game, score))
    return result


def get_recommendations(
    session: Session,
    steam_id: str,
    selected_appids: list[int],
    selected_tags: list[str],
    region: str,
    mode: str = "selected",
    limit: int = 4,
    exclude_appids: list[int] | None = None,
    with_reasons: bool = False,
    version: str | None = None,
):
    """Скоринг кандидатов по профилю пользователя.

    exclude_appids — дополнительные appid, исключаемые из кандидатов.
    version: "v1" — формульный ранкер, "legacy" — замороженная версия.
    with_reasons=True добавляет список причин третьим элементом.
    """
    resolved = (version or os.environ.get("RECS_VERSION") or RECS_VERSION_DEFAULT).lower()
    if resolved == "legacy":
        return _legacy_recommendations(
            session,
            steam_id,
            selected_appids,
            selected_tags,
            region,
            mode,
            limit,
            exclude_appids,
        )
    return _recommend_v1(
        session,
        steam_id,
        selected_appids,
        selected_tags,
        region,
        mode,
        limit,
        exclude_appids,
        with_reasons,
    )
