from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


class Game(SQLModel, table=True):
    appid: int = Field(primary_key=True)
    name: str
    header_image: str | None = Field(default=None)
    genres: str | None = Field(default=None)
    tags: str | None = Field(default=None)
    
    # Поля каталога: теги, разработчики, оценки.
    developers: str | None = Field(default=None)
    publishers: str | None = Field(default=None)
    categories: str | None = Field(default=None)
    release_year: int | None = Field(default=None)
    review_score_desc: str | None = Field(default=None)
    total_positive: int | None = Field(default=None)
    total_negative: int | None = Field(default=None)

    # Состояние обогащения: new|partial|complete|blocked|failed.
    enrich_state: str = Field(default="new")
    enrich_attempts: int = Field(default=0)
    enrich_next_at: datetime | None = Field(default=None)
    enrich_error: str | None = Field(default=None)
    enriched_at: datetime | None = Field(default=None)
    # Тип приложения из appdetails: game|dlc|demo|music|tool и т.п.
    app_type: str | None = Field(default=None)

class PriceHistory(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    appid: int = Field(foreign_key="game.appid")
    region: str
    initial_price: int
    final_price: int
    discount_percent: int
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))

class TopSeller(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    appid: int = Field(foreign_key="game.appid")
    region: str
    position: int
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))

# Нормализованные теги (для поиска в SQL)
class GameTag(SQLModel, table=True):
    appid: int = Field(foreign_key="game.appid", primary_key=True)
    tag: str = Field(primary_key=True)

# Данные пользователя по игре: плейтайм, достижения
class UserGame(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    steam_id: str = Field(index=True)
    appid: int = Field(foreign_key="game.appid")
    playtime_forever: int = Field(default=0)  # в минутах
    playtime_2weeks: int = Field(default=0)   # в минутах
    rtime_last_played: int = Field(default=0) # unix timestamp
    achievements_unlocked: int = Field(default=0)
    achievements_total: int = Field(default=0)
    # Когда достижения запрашивались в последний раз (naive UTC).
    achievements_updated_at: datetime | None = Field(default=None)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

# Фоновая задача: статус и прогресс сохраняются между запросами.
class Job(SQLModel, table=True):
    id: str = Field(primary_key=True)  # uuid4().hex
    kind: str
    key: str
    state: str = Field(default="queued")  # queued|running|done|error|interrupted
    progress: int = Field(default=0)
    total: int = Field(default=0)
    message: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


# Лог показов/кликов/скрытий рекомендаций; ранкер его не читает.
class RecommendationEvent(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    steam_id: str | None = Field(default=None)
    appid: int = Field(foreign_key="game.appid")
    event_type: str = Field(default="show")  # show|click|hide
    rank: int | None = Field(default=None)
    query_key: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
