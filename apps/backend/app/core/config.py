from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_ROOT / ".env", ".env"), extra="ignore")

    database_url: str = "sqlite:///./marketlens.db"
    redis_url: str | None = None
    config_dir: Path = REPO_ROOT / "config"
    cors_origins: list[str] = ["http://localhost:5173"]
    log_level: str = "INFO"
    quote_cache_seconds: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
