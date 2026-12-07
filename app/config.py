from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./data/metacritic.db"

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "google/gemini-2.0-flash-001"
    embedding_model: str = "openai/text-embedding-3-small"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_max_input_chars: int = 60000

    youtube_api_key: str = ""

    metacritic_base_url: str = "https://www.metacritic.com"
    request_delay_seconds: float = 3.0
    games_per_run: int = 20
    max_reviews_per_type: int = 30

    crawl_interval_hours: int = 1

    admin_token: str = ""

    cache_dir: str = "data/cache"


@lru_cache
def get_settings() -> Settings:
    return Settings()
