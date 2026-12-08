from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    market_sync_interval_minutes: int = 30  # background top-up for real providers; 0 disables
    # Bearer token for /api/v1/admin/*. Admin endpoints are disabled while unset.
    admin_api_token: str | None = None
    # Key used to encrypt LLM API keys entered in the UI. Required to store such keys.
    marketlens_secret_key: str | None = None
    news_bundle_dir: Path | None = None
    # Accounts: the first admin is created from these when no user exists. Sessions are httpOnly cookies.
    initial_admin_email: str | None = None
    initial_admin_password: str | None = None
    session_days: int = 7
    cookie_secure: bool = False  # set true when served over HTTPS
    scheduler_enabled: bool = True  # in-process background jobs (market/news sync, alerts, ...)
    # Where research runs execute: "inline" (API background threads) or "worker" (python -m app.worker).
    research_executor: Literal["inline", "worker"] = "inline"
    worker_concurrency: int = 2  # research runs a worker executes at the same time
    # Bearer token for Prometheus scraping of /metrics; the endpoint is disabled while unset.
    metrics_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
