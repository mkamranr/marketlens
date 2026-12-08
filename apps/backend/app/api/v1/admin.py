"""Admin API: a signed-in administrator, or the ADMIN_API_TOKEN bearer token for scripts."""

import hmac
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import COOKIE
from app.core.cache import get_cache
from app.core.config import get_settings
from app.db.session import get_db, get_session_factory
from app.llm.secrets import SecretStoreUnavailable
from app.models import ROLES, AgentRun, AuditLog, LLMModel, LLMProvider, User
from app.quantitative.horizons import HORIZONS
from app.services import auth, data_providers, forecasting, llm_config, market_data, reference_data, scheduler, usage
from app.services import news as news_service
from app.services import research as research_service

ACTOR = "admin-token"


def require_admin(request: Request, authorization: str | None = Header(None), db: Session = Depends(get_db)) -> str:
    """A signed-in administrator, or the ADMIN_API_TOKEN bearer token (for scripts and automation)."""
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if supplied:
        token = get_settings().admin_api_token
        if token and hmac.compare_digest(supplied.encode(), token.encode()):
            return ACTOR
        raise HTTPException(401, "invalid admin token", headers={"WWW-Authenticate": "Bearer"})
    user = auth.session_user(db, request.cookies.get(COOKIE))
    if user is None:
        raise HTTPException(401, "sign in required")
    if user.role != "admin":
        raise HTTPException(403, "requires the admin role")
    return f"user:{user.email}"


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
             "context_window": m.context_window, "input_cost_per_mtok": m.input_cost_per_mtok,
             "output_cost_per_mtok": m.output_cost_per_mtok}
            for m in db.scalars(select(LLMModel).order_by(LLMModel.provider_id, LLMModel.model_name))]


class ModelPrice(BaseModel):
    input_cost_per_mtok: float | None = Field(None, ge=0, le=10000)  # USD per million tokens; null = unpriced
    output_cost_per_mtok: float | None = Field(None, ge=0, le=10000)


@router.patch("/models/{model_id}")
def update_model_price(model_id: str, body: ModelPrice, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    m = db.get(LLMModel, model_id)
    if m is None:
        raise HTTPException(404, "model not found")
    m.input_cost_per_mtok, m.output_cost_per_mtok = body.input_cost_per_mtok, body.output_cost_per_mtok
    llm_config.audit(db, actor, "update", "llm_model", f"{m.provider_id}/{m.model_name}", body.model_dump())
    db.commit()
    return {"id": m.id, "input_cost_per_mtok": m.input_cost_per_mtok, "output_cost_per_mtok": m.output_cost_per_mtok}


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


class UserCreate(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field("", max_length=200)
    role: Literal[ROLES] = "standard"  # type: ignore[valid-type]
    password: str = Field(min_length=10, max_length=200)


class UserUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    role: Literal[ROLES] | None = None  # type: ignore[valid-type]
    active: bool | None = None
    password: str | None = Field(None, min_length=10, max_length=200)  # reset: user must change it at next sign-in


@router.get("/users")
def list_users(db: Session = Depends(get_db)):
    return [auth.view(u) for u in db.scalars(select(User).order_by(User.email))]


@router.post("/users", status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    try:
        return auth.view(auth.create_user(db, body.email, body.name, body.role, body.password, actor))
    except auth.AuthError as e:
        raise HTTPException(422, str(e)) from e


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    try:
        return auth.view(auth.update_user(db, user_id, body.model_dump(exclude_unset=True), actor))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except auth.AuthError as e:
        raise HTTPException(422, str(e)) from e


class ReferenceSettings(BaseModel):
    sec_user_agent: str | None = Field(None, max_length=200)


@router.get("/reference-data")
def get_reference_settings(db: Session = Depends(get_db)):
    return reference_data.settings_view(db)


@router.patch("/reference-data")
def patch_reference_settings(body: ReferenceSettings, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    try:
        out = reference_data.set_sec_user_agent(db, body.sec_user_agent)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    llm_config.audit(db, actor, "update", "reference_data", "sec_edgar", {"sec_user_agent_set": bool(out["sec_user_agent"])})
    db.commit()
    return out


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


class ScheduleUpdate(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(None, ge=5, le=10080)
    max_runs: int | None = Field(None, ge=1, le=20)  # watchlist_research only


@router.get("/schedules")
def list_schedules(db: Session = Depends(get_db)):
    return scheduler.overview(db)


@router.get("/schedules/runs")
def schedule_runs(job: str | None = None, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    return scheduler.history(db, job, limit)


@router.patch("/schedules/{job}")
def update_schedule(job: str, body: ScheduleUpdate, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    changes = body.model_dump(exclude_none=True)
    if "max_runs" in changes and job != "watchlist_research":
        raise HTTPException(422, "max_runs applies to watchlist_research only")
    try:
        cfg = scheduler.update(db, job, changes)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    llm_config.audit(db, actor, "update", "schedule", job, changes)
    db.commit()
    return cfg


@router.post("/schedules/{job}/run", status_code=202)
def run_schedule(job: str, tasks: BackgroundTasks, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    if job not in scheduler.JOBS:
        raise HTTPException(404, "unknown job")
    llm_config.audit(db, actor, "run", "schedule", job, {})
    db.commit()
    tasks.add_task(scheduler.run_job, job, "manual")
    return {"status": "queued"}


@router.get("/usage")
def usage_report(days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db)):
    return usage.report(db, days)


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
        "research_executor": research_service.worker_status(db),
        "recent_agent_failures": [{"research_run_id": a.research_run_id, "agent": a.agent_name,
                                   "error": a.error_details, "at": a.completed_at} for a in failures],
    }


@router.get("/audit-logs")
def audit_logs(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    return [{"id": a.id, "actor": a.actor_id, "action": a.action, "resource_type": a.resource_type,
             "resource_id": a.resource_id, "metadata": a.meta, "at": a.created_at}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]
