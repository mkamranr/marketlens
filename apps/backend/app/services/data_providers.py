"""Admin management of market-data providers: keys, enabled flags, settings, routing, usage and tests."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm import secrets
from app.models import DataProvider, Instrument, SystemSetting
from app.providers import http, registry
from app.services import market_data
from app.services.llm_config import ConfigError, audit

EDITABLE_SETTINGS = {"base_url", "channel", "history_days", "limits", "timeout_s"}


def _row(db: Session, provider_id: str) -> DataProvider:
    row = db.get(DataProvider, provider_id)
    if row is None or provider_id not in registry.yaml_defaults():
        raise LookupError("provider not found")
    return row


def view(db: Session, row: DataProvider) -> dict:
    defaults = registry.yaml_defaults().get(row.id, {})
    is_real = row.id != registry.DEMO_ID
    has_key = None
    if is_real:
        has_key = bool(registry.api_key(row, defaults))
    return {
        "id": row.id, "provider_type": row.provider_type, "enabled": row.enabled, "description": row.description,
        "requires_api_key": is_real, "has_api_key": has_key,
        "api_key_source": ("encrypted" if row.encrypted_api_key else
                           ("env" if has_key else None)) if is_real else None,
        "credential_reference": row.credential_reference or defaults.get("credential_env"),
        "settings": registry.effective_settings(row, defaults) if is_real else {},
        "license": row.license_metadata or {},
        "usage": http.usage(row.id) if is_real else None,
        "last_error": row.last_error, "last_success_at": row.last_success_at, "updated_at": row.updated_at,
    }


def list_providers(db: Session) -> list[dict]:
    order = list(registry.yaml_defaults())
    rows = [r for r in db.scalars(select(DataProvider)).all() if r.id in order]
    return [view(db, r) for r in sorted(rows, key=lambda r: order.index(r.id))]


def _clean_settings(data: dict) -> dict:
    out = {}
    for k, v in data.items():
        if k not in EDITABLE_SETTINGS:
            raise ConfigError(f"unknown setting '{k}'; allowed: {sorted(EDITABLE_SETTINGS)}")
        if k == "base_url" and not str(v).startswith(("https://", "http://")):
            raise ConfigError("base_url must start with https:// or http://")
        if k == "limits":
            if not isinstance(v, dict) or any(lk not in http.WINDOWS for lk in v):
                raise ConfigError(f"limits keys must be among {list(http.WINDOWS)}")
            if any(lv is not None and (not isinstance(lv, int) or lv < 0) for lv in v.values()):
                raise ConfigError("limits must be non-negative integers (or null for no limit)")
            v = {lk: lv for lk, lv in v.items() if lv}
        if k in ("history_days", "timeout_s") and (not isinstance(v, int) or v <= 0):
            raise ConfigError(f"{k} must be a positive integer")
        out[k] = v
    return out


def update(db: Session, actor: str, provider_id: str, data: dict) -> dict:
    row = _row(db, provider_id)
    changed = []
    if "enabled" in data:
        if provider_id == registry.DEMO_ID and not data["enabled"]:
            raise ConfigError("the mock provider is the demo fallback and cannot be disabled")
        row.enabled = bool(data["enabled"])
        changed.append("enabled")
    if provider_id != registry.DEMO_ID:
        if data.get("api_key"):
            row.encrypted_api_key = secrets.encrypt(data["api_key"].strip())
            changed.append("api_key")
        elif data.get("clear_api_key"):
            row.encrypted_api_key = None
            changed.append("api_key_cleared")
        if "credential_reference" in data:
            row.credential_reference = data["credential_reference"] or None
            changed.append("credential_reference")
        if data.get("settings") is not None:
            row.settings = {**(row.settings or {}), **_clean_settings(data["settings"])}
            changed.append("settings")
    row.updated_at = datetime.now(timezone.utc)
    audit(db, actor, "update", "data_provider", provider_id, {"fields": changed})  # never the key itself
    db.commit()
    return view(db, row)


def test(db: Session, actor: str, provider_id: str) -> dict:
    row = _row(db, provider_id)
    if provider_id == registry.DEMO_ID:
        return {"ok": True, "detail": "mock provider: synthetic data, nothing to test"}
    defaults = registry.yaml_defaults()[provider_id]
    key = registry.api_key(row, defaults)
    if not key:
        return {"ok": False, "detail": "no API key configured"}
    provider = registry.REAL_TYPES[defaults["type"]](provider_id, registry.effective_settings(row, defaults), key)
    try:
        detail, ok = provider.test(), True
        row.last_error, row.last_success_at = None, datetime.now(timezone.utc)
    except http.ProviderError as e:
        detail, ok = str(e), False
        row.last_error = detail[:500]
    audit(db, actor, "test", "data_provider", provider_id, {"ok": ok})
    db.commit()
    return {"ok": ok, "detail": detail}


def routing_view(db: Session) -> dict:
    routing = registry.get_routing(db)
    serving = {}
    for inst in db.scalars(select(Instrument).where(Instrument.active.is_(True)).order_by(Instrument.symbol)).all():
        chain = registry.chain(db, market_data._as_provider_dict(inst))
        serving[inst.symbol] = [p.provider_id for p in chain]
    return {"routing": routing, "serving": serving,
            "available": [pid for pid in registry.yaml_defaults() if pid != registry.DEMO_ID]}


def set_routing(db: Session, actor: str, routing: dict[str, list[str]]) -> dict:
    known = set(registry.yaml_defaults()) - {registry.DEMO_ID}
    for ac, ids in routing.items():
        if ac not in registry.ASSET_CLASSES:
            raise ConfigError(f"unknown asset class '{ac}'")
        if bad := [i for i in ids if i not in known]:
            raise ConfigError(f"unknown providers {bad}; allowed: {sorted(known)}")
        if len(set(ids)) != len(ids):
            raise ConfigError(f"duplicate providers for {ac}")
    row = db.get(SystemSetting, registry.ROUTING_KEY)
    merged = {**(row.value_json if row else {}), **routing}
    if row is None:
        db.add(SystemSetting(key=registry.ROUTING_KEY, value_json=merged))
    else:
        row.value_json = merged
    audit(db, actor, "update", "market_data_routing", None, routing)
    db.commit()
    return routing_view(db)
