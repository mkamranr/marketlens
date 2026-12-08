"""Admin API. Protected by ADMIN_API_TOKEN (bearer) until role-based access arrives in Phase 5."""

import hmac
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.cache import get_cache
from app.core.config import get_settings
from app.db.session import get_db, get_session_factory
from app.llm.secrets import SecretStoreUnavailable
from app.models import AgentRun, AuditLog, LLMModel, LLMProvider
from app.quantitative.horizons import HORIZONS
from app.services import data_providers, forecasting, llm_config, market_data
from app.services import news as news_service

ACTOR = "admin-token"


def require_admin(authorization: str | None = Header(None)) -> str:
    token = get_settings().admin_api_token
    if not token:
        raise HTTPException(503, "admin API disabled: set ADMIN_API_TOKEN")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not supplied or not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "invalid admin token", headers={"WWW-Authenticate": "Bearer"})
    return ACTOR


router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])
ProviderType = Literal["openai_compatible", "ollama", "mock"]


class ProviderConfig(BaseModel):
    timeout_s: float | None = Field(None, gt=0, le=600)
    max_retries: int | None = Field(None, ge=0, le=5)
    thinking: Literal["default", "on", "off"] | None = None  # reasoning models: model default / force on / off
    max_concurrent: int | None = Field(None, ge=0, le=32)  # simultaneous requests to this provider; 0 = unlimited


class ProviderCreate(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    name: str | None = Field(None, max_length=200)
    provider_type: ProviderType
    base_url: str | None = Field(None, max_length=500)
    enabled: bool = False
    api_key: str | None = Field(None, max_length=1000)
    credential_reference: str | None = Field(None, pattern=r"^[A-Z_][A-Z0-9_]{0,127}$")
    configuration: ProviderConfig | None = None


class ProviderUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    base_url: str | None = Field(None, max_length=500)
    enabled: bool | None = None
    api_key: str | None = Field(None, max_length=1000, description="Empty string clears the stored key")
    credential_reference: str | None = Field(None, pattern=r"^([A-Z_][A-Z0-9_]{0,127})?$")
    configuration: ProviderConfig | None = None


class ModelCreate(BaseModel):
    provider_id: str
    model_name: str = Field(min_length=1, max_length=200)
    context_window: int | None = Field(None, gt=0)


class Route(BaseModel):
    provider: str
    model: str


class AgentUpdate(BaseModel):
    enabled: bool | None = None
    provider: str | None = None
    model: str | None = None
    fallback: Route | None = None


def _dump(model: BaseModel) -> dict:
    data = model.model_dump(exclude_unset=True)
    if "configuration" in data and data["configuration"] is not None:
        data["configuration"] = {k: v for k, v in data["configuration"].items() if v is not None}
    if data.get("credential_reference") == "":
        data["credential_reference"] = None
    return data


def _guard(fn, *args):
    try:
        return fn(*args)
    except llm_config.ConfigError as e:
        raise HTTPException(422, str(e)) from e
    except SecretStoreUnavailable as e:
        raise HTTPException(409, str(e)) from e


@router.get("/providers")
def list_providers(db: Session = Depends(get_db)):
    return [llm_config.provider_view(db, p) for p in db.scalars(select(LLMProvider).order_by(LLMProvider.id))]


@router.post("/providers", status_code=201)
def create_provider(body: ProviderCreate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    return _guard(llm_config.create_provider, db, _dump(body), actor)


@router.patch("/providers/{provider_id}")
def update_provider(provider_id: str, body: ProviderUpdate, db: Session = Depends(get_db),
                    actor: str = Depends(require_admin)):
    return _guard(llm_config.update_provider, db, provider_id, _dump(body), actor)


@router.post("/providers/{provider_id}/test")
def test_provider(provider_id: str, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    return _guard(llm_config.test_provider, db, provider_id, actor)


@router.get("/models")
def list_models(db: Session = Depends(get_db)):
    return [{"id": m.id, "provider_id": m.provider_id, "model_name": m.model_name, "enabled": m.enabled,
             "context_window": m.context_window}
            for m in db.scalars(select(LLMModel).order_by(LLMModel.provider_id, LLMModel.model_name))]


@router.post("/models", status_code=201)
def create_model(body: ModelCreate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    m = _guard(llm_config.add_model, db, body.provider_id, body.model_name, body.context_window, actor)
    return {"id": m.id, "provider_id": m.provider_id, "model_name": m.model_name}


@router.get("/agents")
def list_agents(db: Session = Depends(get_db)):
    return llm_config.list_agents(db)


@router.patch("/agents/{name}")
def update_agent(name: str, body: AgentUpdate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    return _guard(llm_config.update_agent, db, name, body.model_dump(exclude_unset=True), actor)


@router.get("/news/sources")
def news_sources(db: Session = Depends(get_db)):
    return news_service.sources_status(db)


@router.post("/news/sync")
def news_sync(db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    result = news_service.sync_all(db)
    llm_config.audit(db, actor, "sync", "news", None, {s: r.get("status") for s, r in result.items()})
    db.commit()
    return result


class DataProviderUpdate(BaseModel):
    enabled: bool | None = None
    api_key: str | None = Field(None, max_length=500)  # write-only; never returned
    clear_api_key: bool = False
    credential_reference: str | None = Field(None, max_length=100, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$|^$")
    settings: dict | None = None


class RoutingUpdate(BaseModel):
    routing: dict[str, list[str]]


def _data_guard(fn, *args):
    try:
        return _guard(fn, *args)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/data-providers")
def list_data_providers(db: Session = Depends(get_db)):
    return data_providers.list_providers(db)


@router.patch("/data-providers/{provider_id}")
def update_data_provider(provider_id: str, body: DataProviderUpdate, db: Session = Depends(get_db),
                         actor: str = Depends(require_admin)):
    return _data_guard(data_providers.update, db, actor, provider_id, body.model_dump(exclude_unset=True))


@router.post("/data-providers/{provider_id}/test")
def test_data_provider(provider_id: str, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    return _data_guard(data_providers.test, db, actor, provider_id)


@router.get("/data-routing")
def get_data_routing(db: Session = Depends(get_db)):
    return data_providers.routing_view(db)


@router.patch("/data-routing")
def patch_data_routing(body: RoutingUpdate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    return _data_guard(data_providers.set_routing, db, actor, body.routing)


def _market_sync_job() -> None:
    with get_session_factory()() as db:
        market_data.sync_all(db)


@router.post("/market-data/sync", status_code=202)
def market_data_sync(tasks: BackgroundTasks, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    llm_config.audit(db, actor, "sync", "market_data", None, {})
    db.commit()
    tasks.add_task(_market_sync_job)
    return {"status": "queued"}


class BacktestRequest(BaseModel):
    horizons: list[str] = Field(default_factory=lambda: list(HORIZONS), min_length=1, max_length=6)
    force: bool = False


def _backtest_job(horizons: list[str], force: bool) -> None:
    with get_session_factory()() as db:
        forecasting.backtest_all(db, horizons, force)


@router.post("/forecasts/backtest", status_code=202)
def forecasts_backtest(body: BacktestRequest, tasks: BackgroundTasks, db: Session = Depends(get_db),
                       actor: str = Depends(require_admin)):
    if bad := [h for h in body.horizons if h not in HORIZONS]:
        raise HTTPException(422, f"unsupported horizons {bad}; allowed: {list(HORIZONS)}")
    llm_config.audit(db, actor, "backtest", "forecasts", None, body.model_dump())
    db.commit()
    tasks.add_task(_backtest_job, body.horizons, body.force)
    return {"status": "queued", "horizons": body.horizons}


@router.post("/forecasts/evaluate-outcomes")
def forecasts_evaluate_outcomes(db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    n = forecasting.evaluate_outcomes(db)
    llm_config.audit(db, actor, "evaluate", "forecast_outcomes", None, {"evaluated": n})
    db.commit()
    return {"evaluated": n}


@router.get("/system/health")
def system_health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    failures = db.scalars(select(AgentRun).where(AgentRun.status == "failed")
                          .order_by(AgentRun.completed_at.desc()).limit(20)).all()
    providers = db.scalars(select(LLMProvider)).all()
    return {
        "checked_at": datetime.now(timezone.utc), "database": db_ok,
        "cache": {"backend": get_cache().backend, "ok": get_cache().ping()},
        "llm_providers": [{"id": p.id, "type": p.provider_type, "enabled": p.enabled} for p in providers],
        "news_sources": news_service.sources_status(db),
        "recent_agent_failures": [{"research_run_id": a.research_run_id, "agent": a.agent_name,
                                   "error": a.error_details, "at": a.completed_at} for a in failures],
    }


@router.get("/audit-logs")
def audit_logs(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    return [{"id": a.id, "actor": a.actor_id, "action": a.action, "resource_type": a.resource_type,
             "resource_id": a.resource_id, "metadata": a.meta, "at": a.created_at}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]
