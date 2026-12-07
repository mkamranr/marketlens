"""Selects the configured market-data provider for an asset class (config/providers.yaml)."""

from functools import lru_cache

import yaml

from app.core.config import get_settings
from app.providers.base import MarketDataProvider
from app.providers.mock import MockMarketDataProvider

PROVIDER_TYPES = {"mock": MockMarketDataProvider}


def load_provider_config() -> dict:
    with open(get_settings().config_dir / "providers.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache
def _instances() -> dict[str, MarketDataProvider]:
    cfg = load_provider_config()
    return {p["id"]: PROVIDER_TYPES[p["type"]]() for p in cfg["providers"] if p.get("enabled")}


def provider_for(asset_class: str) -> MarketDataProvider:
    provider_id = load_provider_config()["routing"].get(asset_class)
    instances = _instances()
    if provider_id not in instances:
        raise LookupError(f"no enabled market-data provider for asset class '{asset_class}'")
    return instances[provider_id]
