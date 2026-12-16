from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    STEAM_API_KEY: str = "твой_ключ_будет_здесь"
    DATABASE_URL: str = "sqlite:///./data/steam_prices.db"

    # Чтение переменных из .env
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

settings = Settings()