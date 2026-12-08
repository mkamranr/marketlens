"""Research workflow (spec §7.1, Phase 3 subset).

    validate_request -> market_data -+-> technical_analysis ----------------+-> validation -> report -> END
                                     +-> quant_forecast --------------------+
                                     +-> news_gathering -> news_analysis ---+

Nodes run in parallel where independent. Every node records an agent_runs row; a failing agent is marked
'failed' (never shown as completed) and the run becomes 'partial'. Large data stays in the database; the
graph state carries compact results only.
"""

import logging
import operator
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import news as news_agent
from app.agents import technical as technical_agent
from app.agents.base import AgentOutcome
from app.db.session import get_session_factory
from app.llm.gateway import LLMGateway, get_routing
from app.models import AgentRun, EvidenceItem, Instrument, ResearchRun
from app.services import forecasting, market_data
from app.services import news as news_service

log = logging.getLogger(__name__)
GRAPH_VERSION = "research-v0.3"

# (agent name, timeline label, routing task or None). Order = display order.
STEPS: list[tuple[str, str, str | None]] = [
    ("validate_request", "Validating instrument", None),
    ("market_data", "Collecting price data", None),
    ("technical_analysis", "Analyzing technical indicators", "technical_explanation"),
    ("quant_forecast", "Running quantitative forecasts", None),
    ("news_gathering", "Gathering news and events", None),
    ("news_analysis", "Analyzing news", "news_analysis"),
    ("validation", "Validating evidence", None),
    ("report", "Preparing report", None),
]
LABELS = {name: label for name, label, _ in STEPS}
TASKS = {name: task for name, _, task in STEPS if task}
DISCLAIMER = ("Research and decision-support information only, not investment advice. Analysis can be wrong; "
              "data may be delayed, incomplete or synthetic. Forecasts are probabilistic model estimates; "
              "only models validated against the random-walk baseline are used as the primary forecast.")


def _merge(a: dict, b: dict) -> dict:
    return {**a, **b}


class ResearchState(TypedDict, total=False):
    run_id: str
    instrument_id: str
    asset_class: str
    mode: str
    horizons: list[str]
    research_plan: dict
    agent_results: Annotated[dict, _merge]
    warnings: Annotated[list[str], operator.add]
    missing_data: Annotated[list[str], operator.add]
    validation: dict
    status: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _agent_row(db: Session, run_id: str, name: str) -> AgentRun:
    row = db.scalar(select(AgentRun).where(AgentRun.research_run_id == run_id, AgentRun.agent_name == name))
    if row is None:
        row = AgentRun(research_run_id=run_id, agent_name=name, status="pending")
        db.add(row)
    return row


def _node(name: str, fn: Callable[[Session, ResearchState], AgentOutcome | None]):
    """Wrap a step: own DB session, agent_runs bookkeeping, failures captured instead of crashing the graph."""

    def run(state: ResearchState) -> dict:
        with get_session_factory()() as db:
            row = _agent_row(db, state["run_id"], name)
            if row.status in ("completed", "skipped"):  # resumed run: reuse the stored result
                return {"agent_results": {name: {"status": row.status, "output": row.output_json or {},
                                                 "provider_id": row.provider_id, "model": row.model_id,
                                                 "provider_type": "mock" if row.provider_id == "mock" else None}}}
            row.status, row.started_at, row.error_details = "running", _now(), None
            db.commit()
            try:
                outcome = fn(db, state)
            except Exception as e:
                log.exception("agent failed", extra={"extra_fields": {"run": state["run_id"], "agent": name}})
                db.rollback()
                outcome = AgentOutcome(output={}, error=f"{type(e).__name__}: {e}")
            if outcome is None:  # step decided to skip
                row.status, row.completed_at = "skipped", _now()
                db.commit()
                return {"agent_results": {name: {"status": "skipped"}}}
            row.status = "failed" if outcome.error else "completed"
            row.completed_at = _now()
            row.output_json = outcome.output
            row.error_details = outcome.error
            row.warnings = outcome.warnings
            if outcome.llm:
                row.provider_id, row.model_id, row.token_usage = outcome.llm.provider_id, outcome.llm.model, outcome.llm.usage
            for ev in outcome.evidence:
                db.add(EvidenceItem(research_run_id=state["run_id"], agent_name=name, **ev))
            db.commit()
            warnings = [f"{LABELS[name]}: {w}" for w in outcome.warnings]
            if outcome.error:
                warnings.append(f"{LABELS[name]} failed: {outcome.error}")
            return {"agent_results": {name: {"status": row.status, "output": outcome.output,
                                             "provider_id": row.provider_id, "model": row.model_id,
                                             "provider_type": outcome.llm.provider_type if outcome.llm else None}},
                    "warnings": warnings}

    return run


def _instrument(db: Session, state: ResearchState) -> Instrument:
    inst = db.get(Instrument, state["instrument_id"])
    if inst is None:
        raise ValueError("instrument not found")
    return inst


def _enabled(db: Session, name: str) -> bool:
    task = TASKS.get(name)
    return task is None or get_routing(db).get(task, {}).get("enabled", True)


# ---------------------------------------------------------------- steps

def validate_request(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    if not inst.active:
        raise ValueError("instrument is inactive")
    plan = {"agents": [n for n, _, _ in STEPS if _enabled(db, n)],
            "disabled": [n for n, _, _ in STEPS if not _enabled(db, n)]}
    return AgentOutcome(output={"symbol": inst.symbol, "asset_class": inst.asset_class, "plan": plan})


def collect_market_data(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    market_data.ensure_history(db, inst)
    quote = market_data.get_quote(db, inst)
    warnings = []
    if quote.freshness_status == "demo":
        warnings.append("Prices are synthetic DEMO data from the mock provider.")
    elif quote.freshness_status in ("stale", "unavailable"):
        warnings.append(f"Market data is {quote.freshness_status}.")
    return AgentOutcome(output={"quote": quote.model_dump(mode="json")}, warnings=warnings)


def technical(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "technical_analysis"):
        return None
    return technical_agent.run(db, LLMGateway(db), _instrument(db, state))


def quant_forecast(db: Session, state: ResearchState) -> AgentOutcome | None:
    horizons = state.get("horizons") or []
    if not horizons:
        return None
    inst = _instrument(db, state)
    rows = forecasting.generate(db, inst, horizons, research_run_id=state["run_id"])
    out = [{"id": f.id, "horizon": f.horizon, "model_id": f.model_id, "is_primary": f.is_primary,
            "calibration_status": f.calibration_status, "as_of": f.as_of.isoformat(),
            "target_date": f.target_date.isoformat(), "expected_return": f.expected_return,
            "median_return": f.median_return, "probability_positive": f.probability_positive,
            "lower_interval": f.lower_interval, "upper_interval": f.upper_interval,
            "expected_volatility": f.expected_volatility} for f in rows]
    warnings = []
    for h in horizons:
        primary = next((f for f in rows if f.horizon == h and f.is_primary), None)
        if primary is None:
            warnings.append(f"No forecast could be produced for {h}.")
        elif primary.calibration_status != "validated":
            note = "" if primary.calibration_status == "baseline" else                 f" (its own evaluation: {primary.calibration_status.replace('_', ' ')})"
            warnings.append(f"{h}: no model beat the random-walk baseline, so the baseline is reported{note}.")
    return AgentOutcome(output={"forecasts": out}, warnings=warnings)


def gather_news(db: Session, state: ResearchState) -> AgentOutcome:
    cfg = news_service.load_news_config()
    results = news_service.sync_all(db, max_age=timedelta(minutes=cfg.get("sync_max_age_minutes", 15)))
    errors = [f"{sid}: {r.get('error')}" for sid, r in results.items() if r.get("status") == "error"]
    linked = len(news_service.articles_for(db, state["instrument_id"], days=news_agent.LOOKBACK_DAYS, limit=500))
    return AgentOutcome(output={"sources": results, "linked_articles": linked},
                        warnings=[f"News source error — {e}" for e in errors])


def analyze_news(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "news_analysis"):
        return None
    return news_agent.run(db, LLMGateway(db), _instrument(db, state))


def validate(db: Session, state: ResearchState) -> AgentOutcome:
    results = state.get("agent_results", {})
    checks = []
    for name in ("market_data", "technical_analysis", "quant_forecast", "news_gathering", "news_analysis"):
        st = results.get(name, {}).get("status", "missing")
        checks.append({"check": f"{LABELS[name]} completed", "ok": st in ("completed", "skipped"), "detail": st})
    tech = results.get("technical_analysis", {}).get("output", {}) or {}
    expl = tech.get("explanation") or {}
    checks.append({"check": "LLM technical values match calculations", "ok": not expl.get("rejected_observations"),
                   "detail": f"{len(expl.get('rejected_observations') or [])} rejected"})
    news = (results.get("news_analysis", {}).get("output", {}) or {}).get("analysis") or {}
    unsupported = sum(len(i.get("unsupported_claims", [])) for i in news.get("items", []))
    checks.append({"check": "News claims quote their sources", "ok": unsupported == 0,
                   "detail": f"{unsupported} unsupported claim(s) removed"})
    forecasts = (results.get("quant_forecast", {}).get("output", {}) or {}).get("forecasts", [])
    bad_prob = [f for f in forecasts if not 0 <= f["probability_positive"] <= 1
                or not f["lower_interval"] <= f["median_return"] <= f["upper_interval"]]
    checks.append({"check": "Forecast probabilities and intervals are consistent", "ok": not bad_prob,
                   "detail": f"{len(forecasts)} forecasts, {len(bad_prob)} inconsistent"})
    if results.get("quant_forecast", {}).get("status") == "completed":
        covered = {f["horizon"] for f in forecasts if f["is_primary"]}
        missing_h = [h for h in state.get("horizons", []) if h not in covered]
        checks.append({"check": "Forecasts match requested horizons", "ok": not missing_h,
                       "detail": f"missing {', '.join(missing_h)}" if missing_h else "all horizons covered"})
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.research_run_id == state["run_id"])).all()
    uncited = [e for e in evidence if e.source_type == "news" and not e.source_id]
    checks.append({"check": "Every news claim has a source", "ok": not uncited, "detail": f"{len(evidence)} evidence items"})

    missing = [] if state.get("horizons") else ["No forecast horizons were requested."]
    missing += ["Fundamental, macro, risk and contrarian analysis are not available yet (planned for Phase 4)."]
    warnings = []
    if any(r.get("provider_type") == "mock" for r in results.values()):
        warnings.append("The mock LLM was used: explanations are rule-based restatements, not model analysis. "
                        "Configure an LLM provider in Settings.")
    return AgentOutcome(output={"passed": all(c["ok"] for c in checks), "checks": checks, "missing_data": missing},
                        warnings=warnings)


def build_report(db: Session, state: ResearchState) -> AgentOutcome:
    run = db.get(ResearchRun, state["run_id"])
    inst = _instrument(db, state)
    results = state.get("agent_results", {})
    statuses = {n: results.get(n, {}).get("status", "missing") for n, _, _ in STEPS if n != "report"}
    if statuses.get("market_data") != "completed" or statuses.get("validate_request") != "completed":
        status = "failed"
    elif any(s in ("failed", "missing") for s in statuses.values()):
        status = "partial"
    else:
        status = "completed"
    validation = results.get("validation", {}).get("output", {}) or {}
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.research_run_id == run.id)).all()
    by_sentiment: dict[str, int] = {}
    for e in evidence:
        by_sentiment[e.sentiment or "n/a"] = by_sentiment.get(e.sentiment or "n/a", 0) + 1

    report = {
        "schema_version": 1, "run_id": run.id, "graph_version": GRAPH_VERSION, "generated_at": _now().isoformat(),
        "status": status, "mode": run.mode, "horizons": run.horizons, "disclaimer": DISCLAIMER,
        "instrument": {"id": inst.id, "symbol": inst.symbol, "name": inst.name, "asset_class": inst.asset_class,
                       "exchange": inst.exchange, "currency": inst.currency},
        "snapshot": (results.get("market_data", {}).get("output") or {}).get("quote"),
        "technical": {"status": statuses["technical_analysis"], **(results.get("technical_analysis", {}).get("output") or {}),
                      "provider_id": results.get("technical_analysis", {}).get("provider_id"),
                      "model": results.get("technical_analysis", {}).get("model")},
        "forecasts": {"status": statuses["quant_forecast"],
                      **(results.get("quant_forecast", {}).get("output") or {})},
        "news": {"status": statuses["news_analysis"], **(results.get("news_analysis", {}).get("output") or {}),
                 "provider_id": results.get("news_analysis", {}).get("provider_id"),
                 "model": results.get("news_analysis", {}).get("model")},
        "evidence_summary": {"total": len(evidence), "by_sentiment": by_sentiment},
        "validation": {"passed": validation.get("passed", False), "checks": validation.get("checks", [])},
        "missing_data": validation.get("missing_data", []),
        "warnings": state.get("warnings", []),
        "agents": statuses,
        "methodology": [
            "Technical indicators are computed deterministically from stored daily bars; the LLM only explains them "
            "and any value it repeats is checked against the calculation.",
            "News is collected only from allow-listed sources, de-duplicated by canonical URL, and linked to "
            "instruments by whole-word symbol/alias matches. Claims must quote the article text verbatim.",
            "Forecasts come from statistical models evaluated walk-forward (purged, out-of-sample) against a "
            "random-walk baseline; a model is primary only if it is validated, otherwise the baseline is reported. "
            "Intervals are 80% (10th-90th percentile) return ranges.",
            "No outlook label or buy/sell assessment is produced in this version.",
        ],
    }
    run.final_report_json = report
    run.status = status
    run.warnings = report["warnings"]
    run.completed_at = _now()
    db.commit()
    return AgentOutcome(output={"status": status})


def build_graph(checkpointer=None):
    g = StateGraph(ResearchState)
    g.add_node("validate_request", _node("validate_request", validate_request))
    g.add_node("market_data", _node("market_data", collect_market_data))
    g.add_node("technical_analysis", _node("technical_analysis", technical))
    g.add_node("quant_forecast", _node("quant_forecast", quant_forecast))
    g.add_node("news_gathering", _node("news_gathering", gather_news))
    g.add_node("news_analysis", _node("news_analysis", analyze_news))
    g.add_node("validation", _node("validation", validate))
    g.add_node("report", _node("report", build_report))

    g.add_edge(START, "validate_request")
    g.add_conditional_edges("validate_request",
                            lambda s: "market_data" if s["agent_results"]["validate_request"]["status"] == "completed" else "report")
    g.add_conditional_edges("market_data",
                            lambda s: ["technical_analysis", "quant_forecast", "news_gathering"]
                            if s["agent_results"]["market_data"]["status"] == "completed" else ["report"])
    g.add_edge("news_gathering", "news_analysis")
    g.add_edge(["technical_analysis", "quant_forecast", "news_analysis"], "validation")
    g.add_edge("validation", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)
