"""Admin operations for LLM providers, models and agent routing. All changes are audit-logged.
API keys are write-only: stored encrypted, never returned."""

import time

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.graphs.research import LABELS, TASKS
from app.llm import secrets
from app.llm.clients import LLMError
from app.llm.gateway import ROUTING_KEY, build_client, get_routing
from app.models import AuditLog, LLMModel, LLMProvider, SystemSetting

PROVIDER_TYPES = ("openai_compatible", "ollama", "mock")


class ConfigError(ValueError):
    pass


def audit(db: Session, actor: str, action: str, resource_type: str, resource_id: str | None, meta: dict | None = None):
    db.add(AuditLog(actor_id=actor, action=action, resource_type=resource_type, resource_id=resource_id, meta=meta or {}))


def seed_llm(db: Session) -> None:
    """Load config/llm.yaml into the database once. Afterwards the database is the source of truth, except that
    routing tasks added in a newer version are filled in (existing assignments are never changed)."""
    with open(get_settings().config_dir / "llm.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if db.scalar(select(LLMProvider.id).limit(1)):
        routing = get_routing(db)
        new = {t: {**r, "enabled": r.get("enabled", True)} for t, r in cfg.get("agent_routing", {}).items()
               if t not in routing and db.get(LLMProvider, r.get("provider")) is not None}
        if new:
            db.merge(SystemSetting(key=ROUTING_KEY, value_json={**routing, **new}))
            audit(db, "system", "seed", "agent_routing", None, {"added_tasks": sorted(new)})
            db.commit()
        return
    for p in cfg["providers"]:
        db.add(LLMProvider(id=p["id"], name=p.get("name", p["id"]), provider_type=p["type"], base_url=p.get("base_url"),
                           enabled=p.get("enabled", False), credential_reference=p.get("api_key_env"),
                           configuration_json=p.get("configuration", {})))
        db.flush()
        for m in p.get("models", []):
            db.add(LLMModel(provider_id=p["id"], model_name=m))
    routing = {task: {**r, "enabled": r.get("enabled", True)} for task, r in cfg.get("agent_routing", {}).items()}
    db.merge(SystemSetting(key=ROUTING_KEY, value_json=routing))
    audit(db, "system", "seed", "llm_config", None, {"source": "config/llm.yaml"})
    db.commit()


def provider_view(db: Session, p: LLMProvider) -> dict:
    models = db.scalars(select(LLMModel).where(LLMModel.provider_id == p.id).order_by(LLMModel.model_name)).all()
    return {"id": p.id, "name": p.name, "provider_type": p.provider_type, "base_url": p.base_url, "enabled": p.enabled,
            "configuration": p.configuration_json or {}, "credential_reference": p.credential_reference,
            "has_api_key": bool(p.encrypted_api_key) or bool(p.credential_reference and secrets.resolve_api_key(None, p.credential_reference)),
            "api_key_source": "encrypted" if p.encrypted_api_key else ("env" if p.credential_reference else None),
            "models": [{"id": m.id, "model_name": m.model_name, "enabled": m.enabled, "context_window": m.context_window}
                       for m in models],
            "updated_at": p.updated_at}


def _validate(provider_type: str | None, base_url: str | None) -> None:
    if provider_type is not None and provider_type not in PROVIDER_TYPES:
        raise ConfigError(f"provider_type must be one of {PROVIDER_TYPES}")
    if base_url and not base_url.startswith(("http://", "https://")):
        raise ConfigError("base_url must start with http:// or https://")


def _apply(p: LLMProvider, data: dict) -> list[str]:
    changed = []
    for field in ("name", "provider_type", "base_url", "enabled", "credential_reference"):
        if field in data:
            setattr(p, field, data[field])
            changed.append(field)
    if "configuration" in data:
        p.configuration_json = {k: v for k, v in (data["configuration"] or {}).items()
                                if k in ("timeout_s", "max_retries", "thinking", "max_concurrent")}
        changed.append("configuration")
    if "api_key" in data:
        p.encrypted_api_key = secrets.encrypt(data["api_key"]) if data["api_key"] else None
        changed.append("api_key")  # the value itself is never logged
    return changed


def create_provider(db: Session, data: dict, actor: str) -> dict:
    _validate(data.get("provider_type"), data.get("base_url"))
    if db.get(LLMProvider, data["id"]):
        raise ConfigError("a provider with this id already exists")
    if data.get("provider_type") != "mock" and not data.get("base_url"):
        raise ConfigError("base_url is required")
    p = LLMProvider(id=data["id"], name=data.get("name") or data["id"], provider_type=data["provider_type"], enabled=False)
    _apply(p, data)
    db.add(p)
    audit(db, actor, "create", "llm_provider", p.id, {"fields": sorted(data)})
    db.commit()
    return provider_view(db, p)


def update_provider(db: Session, provider_id: str, data: dict, actor: str) -> dict:
    p = db.get(LLMProvider, provider_id)
    if p is None:
        raise ConfigError("provider not found")
    _validate(data.get("provider_type"), data.get("base_url"))
    changed = _apply(p, data)
    audit(db, actor, "update", "llm_provider", p.id, {"fields": changed})
    db.commit()
    return provider_view(db, p)


def test_provider(db: Session, provider_id: str, actor: str, transport=None) -> dict:
    """Connectivity test: lists models and registers newly discovered ones."""
    p = db.get(LLMProvider, provider_id)
    if p is None:
        raise ConfigError("provider not found")
    start = time.perf_counter()
    try:
        names = build_client(p, transport).list_models(timeout=float((p.configuration_json or {}).get("timeout_s", 15)))
    except (LLMError, secrets.SecretStoreUnavailable) as e:
        audit(db, actor, "test_failed", "llm_provider", p.id, {"error": str(e)[:300]})
        db.commit()
        return {"ok": False, "error": str(e), "models": [], "latency_ms": int((time.perf_counter() - start) * 1000)}
    known = set(db.scalars(select(LLMModel.model_name).where(LLMModel.provider_id == p.id)))
    for n in names:
        if n not in known:
            db.add(LLMModel(provider_id=p.id, model_name=n))
    audit(db, actor, "test_ok", "llm_provider", p.id, {"models_found": len(names)})
    db.commit()
    return {"ok": True, "error": None, "models": names, "latency_ms": int((time.perf_counter() - start) * 1000)}


def add_model(db: Session, provider_id: str, model_name: str, context_window: int | None, actor: str) -> LLMModel:
    if db.get(LLMProvider, provider_id) is None:
        raise ConfigError("provider not found")
    m = db.scalar(select(LLMModel).where(LLMModel.provider_id == provider_id, LLMModel.model_name == model_name))
    if m is None:
        m = LLMModel(provider_id=provider_id, model_name=model_name, context_window=context_window)
        db.add(m)
        audit(db, actor, "create", "llm_model", f"{provider_id}/{model_name}")
        db.commit()
    return m


def list_agents(db: Session) -> list[dict]:
    routing = get_routing(db)
    return [{"name": name, "label": LABELS[name], "task": task,
             "enabled": routing.get(task, {}).get("enabled", True),
             "provider": routing.get(task, {}).get("provider"), "model": routing.get(task, {}).get("model"),
             "fallback": routing.get(task, {}).get("fallback")} for name, task in TASKS.items()]


def update_agent(db: Session, name: str, data: dict, actor: str) -> dict:
    if name not in TASKS:
        raise ConfigError("unknown agent")
    task = TASKS[name]
    routing = get_routing(db)
    entry = dict(routing.get(task, {}))
    for key in ("enabled", "provider", "model", "fallback"):
        if key in data:
            entry[key] = data[key]
    for prov in (entry.get("provider"), (entry.get("fallback") or {}).get("provider")):
        if prov and db.get(LLMProvider, prov) is None:
            raise ConfigError(f"provider '{prov}' does not exist")
    routing[task] = entry
    db.merge(SystemSetting(key=ROUTING_KEY, value_json=routing))
    audit(db, actor, "update", "agent", name, {k: data[k] for k in data if k != "api_key"})
    db.commit()
    return next(a for a in list_agents(db) if a["name"] == name)
