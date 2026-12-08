"""Resolves which market-data provider(s) serve an instrument.

Defaults come from config/providers.yaml; admin changes (enabled, keys, settings, routing) live in the
data_providers table and system_settings["market_data_routing"].
"""

from functools import lru_cache

import yaml
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.secrets import SecretStoreUnavailable, resolve_api_key
from app.models import DataProvider, SystemSetting
from app.providers.alphavantage import AlphaVantageProvider
from app.providers.base import MarketDataProvider
from app.providers.marketstack import MarketstackProvider
from app.providers.massive import MassiveProvider
from app.providers.mock import MockMarketDataProvider
from app.providers.pyth import PythProvider

REAL_TYPES = {"massive": MassiveProvider, "marketstack": MarketstackProvider, "pyth": PythProvider,
              "alphavantage": AlphaVantageProvider}
DEMO_ID = "mock"
ROUTING_KEY = "market_data_routing"
ASSET_CLASSES = ("equity", "etf", "index", "crypto", "forex", "commodity")


@lru_cache
def load_provider_config() -> dict:
    """Static defaults; restart to pick up edits to providers.yaml (runtime changes go through Settings)."""
    with open(get_settings().config_dir / "providers.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache
def _mock() -> MockMarketDataProvider:
    return MockMarketDataProvider()


def yaml_defaults() -> dict[str, dict]:
    return {p["id"]: p for p in load_provider_config()["providers"]}


def get_routing(db: Session) -> dict[str, list[str]]:
    routing = {ac: list(v or []) for ac, v in (load_provider_config().get("routing") or {}).items()}
    row = db.get(SystemSetting, ROUTING_KEY)
    if row and isinstance(row.value_json, dict):
        routing.update({ac: list(v) for ac, v in row.value_json.items() if ac in ASSET_CLASSES})
    return {ac: routing.get(ac, []) for ac in ASSET_CLASSES}


def effective_settings(row: DataProvider | None, defaults: dict) -> dict:
    merged = dict(defaults.get("settings") or {})
    merged.update((row.settings or {}) if row else {})
    return merged


def api_key(row: DataProvider | None, defaults: dict) -> str | None:
    """Key from the encrypted DB value, else the referenced (or default) environment variable."""
    try:
        return resolve_api_key(row.encrypted_api_key if row else None,
                               (row.credential_reference if row else None) or defaults.get("credential_env"))
    except SecretStoreUnavailable:
        return None


def build(db: Session, provider_id: str, wait_up_to: float = 0.0):
    """Instantiate a provider if it is enabled and usable (real providers need a key); else None."""
    if provider_id == DEMO_ID:
        return _mock()
    defaults = yaml_defaults().get(provider_id)
    row = db.get(DataProvider, provider_id)
    if defaults is None or row is None or not row.enabled:
        return None
    key = api_key(row, defaults)
    if not key:
        return None
    return REAL_TYPES[defaults["type"]](provider_id, effective_settings(row, defaults), key, wait_up_to)


def chain(db: Session, instrument: dict, wait_up_to: float = 0.0) -> list[MarketDataProvider]:
    """Ordered usable providers for an instrument; [mock] when no real provider can serve it."""
    out = []
    for pid in get_routing(db).get(instrument["asset_class"], []):
        p = build(db, pid, wait_up_to)
        if p is not None and p.supports(instrument):
            out.append(p)
    return out or [_mock()]


def is_demo(provider_id: str | None) -> bool:
    return provider_id == DEMO_ID
