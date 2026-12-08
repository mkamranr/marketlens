"""Usage and cost: LLM tokens per model (priced from admin-entered USD per million tokens), research runs per
user, and market-data provider calls. Self-hosted models without a price show tokens only."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AgentRun, LLMModel, ProviderCall, ResearchRun, User


def report(db: Session, days: int) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    prices = {(m.provider_id, m.model_name): m for m in db.scalars(select(LLMModel))}

    models: dict[tuple, dict] = {}
    daily: dict[str, dict] = defaultdict(lambda: {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0})
    rows = db.execute(select(AgentRun.provider_id, AgentRun.model_id, AgentRun.token_usage, AgentRun.started_at)
                      .where(AgentRun.started_at >= since, AgentRun.model_id.is_not(None)))
    for provider_id, model_id, usage, started in rows:
        p, c = int((usage or {}).get("prompt_tokens") or 0), int((usage or {}).get("completion_tokens") or 0)
        m = models.setdefault((provider_id, model_id), {
            "provider_id": provider_id, "model": model_id, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "cost_usd": None})
        m["calls"] += 1
        m["prompt_tokens"] += p
        m["completion_tokens"] += c
        price = prices.get((provider_id, model_id))
        cost = None
        if price and (price.input_cost_per_mtok is not None or price.output_cost_per_mtok is not None):
            cost = (p * (price.input_cost_per_mtok or 0) + c * (price.output_cost_per_mtok or 0)) / 1e6
            m["cost_usd"] = (m["cost_usd"] or 0) + cost
        d = daily[started.date().isoformat()]
        d["prompt_tokens"] += p
        d["completion_tokens"] += c
        d["cost_usd"] += cost or 0

    runs = db.execute(select(User.email, ResearchRun.status, func.count())
                      .select_from(ResearchRun).outerjoin(User, User.id == ResearchRun.created_by)
                      .where(ResearchRun.started_at >= since).group_by(User.email, ResearchRun.status))
    by_user: dict[str, dict] = defaultdict(lambda: {"total": 0})
    for email, status, n in runs:
        u = by_user[email or "(scheduler / API)"]
        u[status] = n
        u["total"] += n

    calls = db.execute(select(ProviderCall.provider_id, ProviderCall.status, func.count())
                       .where(ProviderCall.called_at >= since).group_by(ProviderCall.provider_id, ProviderCall.status))
    providers: dict[str, dict] = defaultdict(lambda: {"total": 0})
    for pid, status, n in calls:
        providers[pid][status] = n
        providers[pid]["total"] += n

    total_cost = [m["cost_usd"] for m in models.values() if m["cost_usd"] is not None]
    return {
        "days": days, "since": since,
        "llm": {"models": sorted(models.values(), key=lambda m: -(m["prompt_tokens"] + m["completion_tokens"])),
                "daily": [{"date": k, **v} for k, v in sorted(daily.items())],
                "total_cost_usd": round(sum(total_cost), 4) if total_cost else None,
                "unpriced_models": [f"{m['provider_id']}/{m['model']}" for m in models.values() if m["cost_usd"] is None]},
        "research_runs": [{"user": k, **v} for k, v in sorted(by_user.items())],
        "provider_calls": [{"provider_id": k, **v} for k, v in sorted(providers.items())],
    }
