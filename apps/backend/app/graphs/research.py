"""Research workflow (spec §7.1).

    validate_request -> market_data -+-> technical_analysis --------------------------+
                                     +-> historical_patterns -------------------------+
                                     +-> quant_forecast ------------------------------+
                                     +-> fundamental_analysis ------------------------+
                                     +-> event_study ---------------------------------+-> risk_assessment
                                     +-> correlation ---------------------------------+     -> contrarian_review
                                     +-> onchain_analysis ----------------------------+
                                     +-> news_gathering -+-> news_analysis -----------+     -> validation
                                                         +-> macro_analysis ----------+     -> synthesis
                                                         +-> sector_analysis ---------+     -> report -> END

Nodes run in parallel where independent. Every node records an agent_runs row; a failing agent is marked
'failed' (never shown as completed) and the run becomes 'partial'; a step that does not apply (fundamentals for
crypto, steps outside quick mode) is 'skipped' with a reason. The outlook label is decided by fixed rules in
app.quantitative.outlook; LLM agents only explain. Large data stays in the database; the graph state carries
compact results only.
"""

import logging
import operator
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import context as context_agent
from app.agents import fundamental as fundamental_agent
from app.agents import news as news_agent
from app.agents import review as review_agent
from app.agents import technical as technical_agent
from app.agents.base import AgentOutcome
from app.db.session import get_session_factory
from app.llm.gateway import LLMGateway, get_routing
from app.models import AgentRun, EvidenceItem, Instrument, ResearchRun
from app.providers import registry
from app.quantitative import analysis, outlook
from app.quantitative.horizons import HORIZONS
from app.services import forecasting, market_data, onchain, reference_data
from app.services import news as news_service

log = logging.getLogger(__name__)
GRAPH_VERSION = "research-v0.5"

# (agent name, timeline label, routing task or None). Order = display order.
STEPS: list[tuple[str, str, str | None]] = [
    ("validate_request", "Validating instrument", None),
    ("market_data", "Collecting price data", None),
    ("technical_analysis", "Analyzing technical indicators", "technical_explanation"),
    ("historical_patterns", "Finding historical analogues", None),
    ("quant_forecast", "Running quantitative forecasts", None),
    ("fundamental_analysis", "Analyzing fundamentals", "fundamental_analysis"),
    ("event_study", "Studying reactions to past filings", None),
    ("correlation", "Measuring correlations", None),
    ("onchain_analysis", "Analyzing on-chain activity", None),
    ("news_gathering", "Gathering news and events", None),
    ("news_analysis", "Analyzing news", "news_analysis"),
    ("macro_analysis", "Assessing macro and geopolitical factors", "macro_analysis"),
    ("sector_analysis", "Assessing sector and technology factors", "sector_analysis"),
    ("risk_assessment", "Assessing risk and evidence", None),
    ("contrarian_review", "Challenging the thesis", "contrarian_review"),
    ("validation", "Validating evidence", None),
    ("synthesis", "Writing the summary", "synthesis"),
    ("report", "Preparing report", None),
]
LABELS = {name: label for name, label, _ in STEPS}
TASKS = {name: task for name, _, task in STEPS if task}
# Quick mode (spec §7.2): price, technicals, forecasts, news and a code-only risk view.
QUICK_STEPS = {"validate_request", "market_data", "technical_analysis", "quant_forecast", "news_gathering",
               "news_analysis", "risk_assessment", "validation", "report"}
PARALLEL_AFTER_MARKET = ["technical_analysis", "historical_patterns", "quant_forecast", "fundamental_analysis",
                         "event_study", "correlation", "onchain_analysis", "news_gathering"]
PARALLEL_AFTER_NEWS = ["news_analysis", "macro_analysis", "sector_analysis"]
# Normal-path edges of the graph below (conditional fallbacks to "report" omitted); drawn as the workflow chart.
EDGES: list[tuple[str, str]] = (
    [("validate_request", "market_data")]
    + [("market_data", n) for n in PARALLEL_AFTER_MARKET]
    + [("news_gathering", n) for n in PARALLEL_AFTER_NEWS]
    + [(n, "risk_assessment") for n in PARALLEL_AFTER_MARKET + PARALLEL_AFTER_NEWS if n != "news_gathering"]
    + [("risk_assessment", "contrarian_review"), ("contrarian_review", "validation"), ("validation", "synthesis"),
       ("synthesis", "report")]
)
BENCHMARKS = {"equity": ["SPY", "QQQ"], "etf": ["SPY", "QQQ"], "index": ["SPY"], "crypto": ["BTC-USD", "SPY"],
              "forex": ["SPY", "XAUUSD"], "commodity": ["SPY", "EURUSD"]}
DISCLAIMER = ("Research and decision-support information only, not investment advice. Analysis can be wrong; "
              "data may be delayed, incomplete or synthetic. The outlook label comes from fixed, published rules and "
              "is withheld when evidence quality is low. Forecasts are probabilistic model estimates; only models "
              "validated against the random-walk baseline are used as the primary forecast. Zones are analytical "
              "ranges, not price targets or entry/exit instructions.")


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
            if state.get("mode") == "quick" and name not in QUICK_STEPS:
                outcome: AgentOutcome | None = AgentOutcome(output={}, skipped="not part of quick research")
            else:
                try:
                    outcome = fn(db, state)
                except Exception as e:
                    log.exception("agent failed", extra={"extra_fields": {"run": state["run_id"], "agent": name}})
                    db.rollback()
                    outcome = AgentOutcome(output={}, error=f"{type(e).__name__}: {e}")
            if outcome is None:
                outcome = AgentOutcome(output={}, skipped="disabled in Settings")
            if outcome.skipped:
                row.status, row.completed_at = "skipped", _now()
                row.output_json = {**outcome.output, "skipped_reason": outcome.skipped}
                db.commit()
                return {"agent_results": {name: {"status": "skipped", "output": row.output_json}}}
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


def _out(state: ResearchState, name: str) -> dict:
    return state.get("agent_results", {}).get(name, {}).get("output") or {}


def _status(state: ResearchState, name: str) -> str:
    return state.get("agent_results", {}).get(name, {}).get("status", "missing")


def _primary_forecasts(state: ResearchState) -> dict[str, dict]:
    return {f["horizon"]: f for f in _out(state, "quant_forecast").get("forecasts", []) if f["is_primary"]}


def _bars(db: Session, inst: Instrument):
    df = market_data._daily_frame(db, inst)
    if df.empty:
        raise ValueError("no price history")
    return df


# ---------------------------------------------------------------- data and analysis steps

def validate_request(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    if not inst.active:
        raise ValueError("instrument is inactive")
    steps = [n for n, _, _ in STEPS if state.get("mode") != "quick" or n in QUICK_STEPS]
    plan = {"agents": [n for n in steps if _enabled(db, n)], "disabled": [n for n in steps if not _enabled(db, n)],
            "not_in_mode": [n for n, _, _ in STEPS if n not in steps]}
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


def historical_patterns(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    bars = _bars(db, inst)
    by_h = {h: analysis.analogues(bars, HORIZONS[h], inst.asset_class) for h in state.get("horizons") or []}
    warnings = [f"{h}: only {r['analogues']['n']} analogue(s); shown but not used in the outlook."
                for h, r in by_h.items() if r.get("available") and not r["sufficient"]]
    warnings += [f"{h}: analogues unavailable ({r['reason']})." for h, r in by_h.items() if not r.get("available")]
    return AgentOutcome(output={"by_horizon": by_h}, warnings=warnings)


def quant_forecast(db: Session, state: ResearchState) -> AgentOutcome | None:
    horizons = state.get("horizons") or []
    if not horizons:
        return AgentOutcome(output={"forecasts": []}, skipped="no forecast horizons were requested")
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


def fundamental(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "fundamental_analysis"):
        return None
    return fundamental_agent.run(db, LLMGateway(db), _instrument(db, state))


def event_study_step(db: Session, state: ResearchState) -> AgentOutcome:
    """Abnormal returns vs SPY around the company's past 10-Q/10-K filings (code-only, descriptive)."""
    inst = _instrument(db, state)
    if inst.asset_class != "equity":
        return AgentOutcome(output={}, skipped=f"event studies use SEC filings and do not apply to "
                                               f"{inst.asset_class} instruments")
    events = reference_data.filing_events(db, inst)
    if not events["available"]:
        return AgentOutcome(output={}, skipped=events["reason"])
    bench = db.scalar(select(Instrument).where(Instrument.symbol == "SPY", Instrument.active.is_(True)))
    if bench is None:
        return AgentOutcome(output={}, skipped="the SPY benchmark is not available")
    bars, b = _bars(db, inst), _bars(db, bench)
    if registry.is_demo(bars["provider_id"].iloc[-1]) != registry.is_demo(b["provider_id"].iloc[-1]):
        return AgentOutcome(output={}, skipped="not computed: one of the instrument and SPY is synthetic demo data")
    study = analysis.event_study(bars, b, events["filings"])
    warnings = [] if study["available"] else [f"Insufficient events: {study['reason']}."]
    evidence = [{"source_type": "sec_filing", "source_id": f"sec:{events['cik']}:{e['accession']}",
                 "claim": f"{e['form']} filed {e['filed']}: abnormal return {e['car']['[-1,+1]']:+.2%} over "
                          f"sessions -1 to +1 vs SPY", "sentiment": "neutral", "confidence": "medium"}
                for e in study["events"]]
    return AgentOutcome(output={"study": study, "benchmark": "SPY", "cik": events["cik"]}, warnings=warnings,
                        evidence=evidence)


def correlation(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    bars = _bars(db, inst)
    demo = registry.is_demo(bars["provider_id"].iloc[-1])
    rows, warnings = [], []
    for symbol in BENCHMARKS.get(inst.asset_class, ["SPY"]):
        bench = db.scalar(select(Instrument).where(Instrument.symbol == symbol, Instrument.active.is_(True)))
        if bench is None or bench.id == inst.id:
            continue
        try:
            b = _bars(db, bench)
        except ValueError:
            warnings.append(f"{symbol}: no price history.")
            continue
        if registry.is_demo(b["provider_id"].iloc[-1]) != demo:
            warnings.append(f"{symbol}: not compared (one series is synthetic demo data, the other real).")
            continue
        if (c := analysis.correlation(bars, b)) is None:
            warnings.append(f"{symbol}: fewer than 60 common sessions.")
            continue
        rows.append({"benchmark": symbol, "name": bench.name, **c})
    method = ("Pearson correlation and beta of daily log returns over up to 252 common sessions (dates where both "
              "have a close).")
    if inst.asset_class == "equity" and inst.currency != "USD":
        method += (f" {inst.symbol} is priced in {inst.currency} and the benchmarks in USD, so the figures include "
                   "currency moves and different market hours.")
    return AgentOutcome(output={"benchmarks": rows, "methodology": method}, warnings=warnings)


def onchain_analysis(db: Session, state: ResearchState) -> AgentOutcome:
    """Network and DeFi activity for BTC, ETH and SOL from free public APIs (code-only, reported not scored)."""
    inst = _instrument(db, state)
    if inst.asset_class != "crypto":
        return AgentOutcome(output={}, skipped=f"on-chain analysis does not apply to {inst.asset_class} instruments")
    data = onchain.metrics(db, inst.symbol)
    if not data["available"]:
        return AgentOutcome(output={}, skipped=data["reason"])
    evidence = [{"source_type": "onchain", "source_id": m["source_id"], "claim": m["statement"],
                 "sentiment": m["stance"], "confidence": "medium"} for m in data["metrics"]]
    return AgentOutcome(output=data, warnings=[f"On-chain {m}." for m in data["missing"]], evidence=evidence)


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


def macro(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "macro_analysis"):
        return None
    return context_agent.run(db, LLMGateway(db), _instrument(db, state), "macro")


def sector(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "sector_analysis"):
        return None
    inst = _instrument(db, state)
    if inst.asset_class not in ("equity", "etf"):
        return AgentOutcome(output={}, skipped=f"sector analysis does not apply to {inst.asset_class} instruments")
    return context_agent.run(db, LLMGateway(db), inst, "sector")


# ---------------------------------------------------------------- evidence, outlook and review

STANCE = {"positive": "bullish", "negative": "bearish", "supportive": "bullish", "concerning": "bearish",
          "adverse": "bearish", "bullish": "bullish", "bearish": "bearish"}


def _findings(state: ResearchState, trend: str | None, flags: list[dict]) -> list[dict]:
    """Every agent's result as a short statement with an id, source and stance (code-built, not LLM-written)."""
    out: list[dict] = []

    def add(source: str, stance: str, statement: str):
        out.append({"id": f"F{len(out) + 1}", "source": source, "stance": stance, "statement": statement})

    if trend:
        score = outlook.TREND_SCORES.get(trend, 0)
        add("technical", "bullish" if score > 0 else "bearish" if score < 0 else "neutral",
            f"Trend regime is {trend.replace('_', ' ')} (price vs 50/200-day averages and ADX).")
    for o in ((_out(state, "technical_analysis").get("explanation") or {}).get("observations") or []):
        add("technical", o["stance"], f"{o['indicator']} {o['value']:.4g}: {o['interpretation']}")
    for h, f in _primary_forecasts(state).items():
        p = f["probability_positive"]
        stance = "neutral" if f["calibration_status"] != "validated" else \
            "bullish" if p >= 0.55 else "bearish" if p <= 0.45 else "neutral"
        add("forecast", stance, f"{h} forecast ({f['model_id'].split('@')[0]}, {f['calibration_status']}): "
                                f"P(up) {p:.0%}, 80% range {f['lower_interval']:+.1%} to {f['upper_interval']:+.1%}.")
    for h, a in (_out(state, "historical_patterns").get("by_horizon") or {}).items():
        if not a.get("available") or not a["analogues"]["n"]:
            continue
        d = a.get("pct_positive_diff", 0)
        stance = "neutral" if not a["sufficient"] else "bullish" if d >= 0.10 else "bearish" if d <= -0.10 else "neutral"
        add("historical_patterns", stance,
            f"{h}: {a['analogues']['n']} past sessions in the same regime were followed by a rise "
            f"{a['analogues']['pct_positive']:.0%} of the time (all windows: {a['all_windows']['pct_positive']:.0%}).")
    for item in ((_out(state, "news_analysis").get("analysis") or {}).get("items") or []):
        if item["relevant"] and item["claims"]:
            add("news", STANCE.get(item["impact"], "neutral"),
                f"{item['claims'][0]['claim']} ({'confirmed' if item['confirmed_fact'] else 'unconfirmed'}, "
                f"{item['materiality']} materiality).")
    for o in ((_out(state, "fundamental_analysis").get("assessment") or {}).get("observations") or []):
        add("fundamental", STANCE.get(o["assessment"], "neutral"), f"{o['metric']} {o['value']:.4g}: {o['interpretation']}")
    for name in ("macro_analysis", "sector_analysis"):
        for f in ((_out(state, name).get("assessment") or {}).get("factors") or []):
            add(name.split("_")[0], STANCE.get(f["direction"], "neutral"), f"{f['factor']}: {f['mechanism']}")
    for f in flags:
        add("risk", "bearish", f["detail"][0].upper() + f["detail"][1:] + ".")
    study = _out(state, "event_study").get("study") or {}
    if study.get("available"):
        w = study["windows"]["[-1,+1]"]
        t = w.get("t_stat")
        stance = "neutral" if t is None or abs(t) < 2 else "bullish" if w["mean"] > 0 else "bearish"
        add("event_study", stance, f"Around the last {w['n']} SEC filings the stock's abnormal return vs SPY over "
                                   f"sessions -1 to +1 averaged {w['mean']:+.2%} (t = "
                                   f"{'n/a' if t is None else f'{t:.1f}'}; past reactions, not a forecast).")
    for m in _out(state, "onchain_analysis").get("metrics", []):
        add("onchain", m["stance"], m["statement"])
    for c in _out(state, "correlation").get("benchmarks", []):
        add("correlation", "neutral", f"Correlation with {c['benchmark']} {c['correlation']:.2f}, beta "
                                      f"{c['beta']:.2f} over {c['sessions']} sessions.")
    return out


def _outlooks(state: ResearchState, risk: dict, validation_passed: bool, challenges: int) -> list[dict]:
    forecasts = _primary_forecasts(state)
    analogues = _out(state, "historical_patterns").get("by_horizon") or {}
    news_items = (_out(state, "news_analysis").get("analysis") or {}).get("items") or []
    freshness = (_out(state, "market_data").get("quote") or {}).get("freshness_status", "unavailable")
    return [outlook.evaluate(horizon=h or "unspecified", trend=risk.get("trend"), forecast=forecasts.get(h),
                             analogue=analogues.get(h), news_items=news_items, risk_flags=risk.get("flags", []),
                             freshness=freshness, validation_passed=validation_passed,
                             contrarian_challenges=challenges)
            for h in (state.get("horizons") or [None])]


def _invalidation(tech_latest: dict, trend: str | None, zones: list[dict]) -> list[str]:
    out = [z["invalidation"][0].upper() + z["invalidation"][1:] + f" ({z['kind'].replace('_', ' ')})." for z in zones]
    close, sma200 = tech_latest.get("close"), tech_latest.get("sma200")
    if close is not None and sma200 is not None:
        out.append(f"A sustained close {'below' if close > sma200 else 'above'} the 200-day average ({sma200:.4g}) "
                   f"would change the trend regime (now {(trend or 'unknown').replace('_', ' ')}).")
    out.append("A confirmed, material news event pointing against the current evidence.")
    return out


def risk_assessment(db: Session, state: ResearchState) -> AgentOutcome:
    inst = _instrument(db, state)
    bars = _bars(db, inst)
    tech = market_data.get_technicals(db, inst, "1d")
    latest = {k: v for k, v in tech.latest.items() if v is not None}
    metrics = analysis.risk_metrics(bars, inst.asset_class)
    flags = analysis.risk_flags(metrics, inst.asset_class)
    zones: list[dict] = []
    for f in [None, *_primary_forecasts(state).values()]:
        zones += [z for z in analysis.zones(bars, f) if (f is None) != z["kind"].startswith("forecast_range")]
    risk = {"metrics": metrics, "flags": flags, "general": analysis.GENERAL_RISKS.get(inst.asset_class, []),
            "trend": tech.trend}
    findings = _findings(state, tech.trend, flags)
    provisional = _outlooks(state, risk, validation_passed=True, challenges=0)
    monitor = ["New daily bars: forecasts and the outlook are recomputed on the next run."]
    fund = _out(state, "fundamental_analysis").get("data") or {}
    if fund.get("period_end"):
        monitor.append(f"Next annual report (latest fiscal year ended {fund['period_end']}, filed {fund.get('filed')}).")
    if any(f["flag"] == "high_volatility_regime" for f in flags):
        monitor.append("Volatility: a return to normal levels would remove the downside-risk penalty.")
    if (_out(state, "macro_analysis").get("macro") or {}).get("available"):
        monitor.append("Monthly US macro releases (inflation, unemployment, policy rate).")
    return AgentOutcome(output={"risk": risk, "findings": findings, "provisional_outlooks": provisional,
                                "zones": zones, "invalidation": _invalidation(latest, tech.trend, zones),
                                "monitor": monitor})


def contrarian(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "contrarian_review"):
        return None
    inst = _instrument(db, state)
    ra = _out(state, "risk_assessment")
    if not ra:
        raise ValueError("risk assessment unavailable")
    rule = ra["provisional_outlooks"][0]["rule_label"]
    lead = "bullish" if rule.endswith("bullish") else "bearish" if rule.endswith("bearish") else "neutral"
    return review_agent.contrarian(db, LLMGateway(db), {"symbol": inst.symbol, "name": inst.name,
                                                        "asset_class": inst.asset_class},
                                   ra["findings"], ra["provisional_outlooks"], lead)


def validate(db: Session, state: ResearchState) -> AgentOutcome:
    """Checks with severity: any failed 'critical' check fails validation and withholds the outlook label."""
    standard = state.get("mode") != "quick"
    checks = []

    def check(name: str, ok: bool, detail: str, severity: str = "warning"):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "severity": severity})

    check("Market data collected", _status(state, "market_data") == "completed", _status(state, "market_data"), "critical")
    for name, _, _ in STEPS:
        if name in ("validate_request", "market_data", "validation", "synthesis", "report"):
            continue
        st = _status(state, name)
        critical = name == "risk_assessment" or (name == "contrarian_review" and standard)
        check(f"{LABELS[name]} completed", st == "completed" or (st == "skipped" and not critical), st,
              "critical" if critical else "warning")
    expl = _out(state, "technical_analysis").get("explanation") or {}
    check("LLM technical values match calculations", not expl.get("rejected_observations"),
          f"{len(expl.get('rejected_observations') or [])} rejected")
    fa = _out(state, "fundamental_analysis").get("assessment") or {}
    check("LLM fundamental values match provider data", not fa.get("rejected_observations"),
          f"{len(fa.get('rejected_observations') or [])} rejected")
    news = _out(state, "news_analysis").get("analysis") or {}
    unsupported = sum(len(i.get("unsupported_claims", [])) for i in news.get("items", []))
    check("News claims quote their sources", unsupported == 0, f"{unsupported} unsupported claim(s) removed")
    removed = sum(len((_out(state, n).get("assessment") or {}).get("removed_factors") or [])
                  for n in ("macro_analysis", "sector_analysis"))
    check("Macro and sector factors cite their evidence", removed == 0, f"{removed} factor(s) removed")
    review = _out(state, "contrarian_review").get("review") or {}
    check("Contrarian challenges cite existing findings", not review.get("removed_challenges"),
          f"{len(review.get('removed_challenges') or [])} removed")

    forecasts = _out(state, "quant_forecast").get("forecasts", [])
    bad_prob = [f for f in forecasts if not 0 <= f["probability_positive"] <= 1
                or not f["lower_interval"] <= f["median_return"] <= f["upper_interval"]]
    check("Forecast probabilities and intervals are consistent", not bad_prob,
          f"{len(forecasts)} forecasts, {len(bad_prob)} inconsistent", "critical")
    if _status(state, "quant_forecast") == "completed":
        covered = {f["horizon"] for f in forecasts if f["is_primary"]}
        missing_h = [h for h in state.get("horizons", []) if h not in covered]
        check("Forecasts match requested horizons", not missing_h,
              f"missing {', '.join(missing_h)}" if missing_h else "all horizons covered")
    quote_ts = (_out(state, "market_data").get("quote") or {}).get("market_timestamp")
    if quote_ts:
        last = datetime.fromisoformat(quote_ts.replace("Z", "+00:00"))
        late = [f for f in forecasts if datetime.fromisoformat(f["as_of"]) > last]
        check("No look-ahead: forecasts use only data up to the latest bar", not late,
              f"{len(late)} forecast(s) dated after the latest bar", "critical")
        analog = [h for h, a in (_out(state, "historical_patterns").get("by_horizon") or {}).items()
                  if a.get("period") and a["period"][1] >= last.date().isoformat()]
        check("No look-ahead: analogue outcomes were known at the time of the run", not analog,
              f"{len(analog)} horizon(s) with analogues at or after the latest bar", "critical")
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.research_run_id == state["run_id"])).all()
    uncited = [e for e in evidence if not e.source_id]
    check("Every evidence item has a source", not uncited, f"{len(evidence)} evidence items, {len(uncited)} uncited",
          "critical")

    missing = [] if state.get("horizons") else ["No forecast horizons were requested."]
    for name in ("fundamental_analysis", "event_study", "macro_analysis", "sector_analysis", "historical_patterns",
                 "correlation", "onchain_analysis", "contrarian_review"):
        out = _out(state, name)
        if _status(state, name) == "skipped" and out.get("skipped_reason"):
            missing.append(f"{LABELS[name]}: {out['skipped_reason']}.")
    fund = _out(state, "fundamental_analysis").get("data") or {}
    if fund and not fund.get("available") and "do not apply" not in fund.get("reason", ""):
        missing.append(f"Company fundamentals {fund.get('reason')}.")
    for m in (_out(state, "macro_analysis").get("macro") or {}).get("missing", []):
        missing.append(f"Macro series {m}.")
    warnings = []
    if any(r.get("provider_type") == "mock" for r in state.get("agent_results", {}).values()):
        warnings.append("The mock LLM was used: explanations are rule-based restatements, not model analysis. "
                        "Configure an LLM provider in Settings.")
    passed = all(c["ok"] for c in checks if c["severity"] == "critical")
    return AgentOutcome(output={"passed": passed, "checks": checks, "missing_data": missing}, warnings=warnings)


def _final_outlooks(state: ResearchState) -> list[dict]:
    ra = _out(state, "risk_assessment")
    if not ra:
        return []
    challenges = len((_out(state, "contrarian_review").get("review") or {}).get("challenges") or [])
    return _outlooks(state, ra["risk"], bool(_out(state, "validation").get("passed")), challenges)


def synthesis(db: Session, state: ResearchState) -> AgentOutcome | None:
    if not _enabled(db, "synthesis"):
        return None
    ra = _out(state, "risk_assessment")
    if not ra:
        raise ValueError("risk assessment unavailable")
    inst = _instrument(db, state)
    return review_agent.synthesis(db, LLMGateway(db), {"symbol": inst.symbol, "name": inst.name,
                                                       "asset_class": inst.asset_class},
                                  ra["findings"], _final_outlooks(state), ra["invalidation"],
                                  _out(state, "validation").get("missing_data", []))


def _section(state: ResearchState, name: str, *keys: str) -> dict:
    r = state.get("agent_results", {}).get(name, {})
    out = r.get("output") or {}
    return {"status": r.get("status", "missing"), **({k: out.get(k) for k in keys} if keys else out),
            "skipped_reason": out.get("skipped_reason"), "provider_id": r.get("provider_id"), "model": r.get("model")}


def build_report(db: Session, state: ResearchState) -> AgentOutcome:
    run = db.get(ResearchRun, state["run_id"])
    inst = _instrument(db, state)
    statuses = {n: _status(state, n) for n, _, _ in STEPS if n != "report"}
    if statuses.get("market_data") != "completed" or statuses.get("validate_request") != "completed":
        status = "failed"
    elif any(s in ("failed", "missing") for s in statuses.values()):
        status = "partial"
    else:
        status = "completed"
    validation = _out(state, "validation")
    ra = _out(state, "risk_assessment")
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.research_run_id == run.id)).all()
    by_sentiment: dict[str, int] = {}
    for e in evidence:
        by_sentiment[e.sentiment or "n/a"] = by_sentiment.get(e.sentiment or "n/a", 0) + 1
    findings = ra.get("findings", [])
    narrative = _out(state, "synthesis").get("narrative")
    completed = sum(s == "completed" for s in statuses.values())
    applicable = sum(s != "skipped" for s in statuses.values())

    report = {
        "schema_version": 2, "run_id": run.id, "graph_version": GRAPH_VERSION, "generated_at": _now().isoformat(),
        "status": status, "mode": run.mode, "horizons": run.horizons, "disclaimer": DISCLAIMER,
        "instrument": {"id": inst.id, "symbol": inst.symbol, "name": inst.name, "asset_class": inst.asset_class,
                       "exchange": inst.exchange, "currency": inst.currency, "sector": inst.sector,
                       "industry": inst.industry},
        "snapshot": _out(state, "market_data").get("quote"),
        "outlooks": _final_outlooks(state),
        "completeness": {"completed": completed, "applicable": applicable},
        "summary": {**_section(state, "synthesis", "narrative"),
                    "bullish_findings": [f for f in findings if f["stance"] == "bullish"],
                    "bearish_findings": [f for f in findings if f["stance"] == "bearish"]},
        "forecasts": _section(state, "quant_forecast", "forecasts"),
        "technical": _section(state, "technical_analysis"),
        "historical_patterns": _section(state, "historical_patterns", "by_horizon"),
        "fundamentals": _section(state, "fundamental_analysis", "data", "assessment"),
        "news": _section(state, "news_analysis"),
        "macro": _section(state, "macro_analysis", "macro", "assessment", "articles"),
        "sector": _section(state, "sector_analysis", "assessment", "articles"),
        "event_study": _section(state, "event_study", "study", "benchmark"),
        "correlation": _section(state, "correlation", "benchmarks", "methodology"),
        "onchain": _section(state, "onchain_analysis", "chain", "metrics", "missing", "methodology"),
        "risk": {"status": statuses.get("risk_assessment"), **(ra.get("risk") or {})},
        "zones": ra.get("zones", []),
        "invalidation": ra.get("invalidation", []),
        "monitor": (narrative or {}).get("what_to_monitor") or ra.get("monitor", []),
        "findings": findings,
        "contrarian": _section(state, "contrarian_review", "review"),
        "evidence_summary": {"total": len(evidence), "by_sentiment": by_sentiment},
        "validation": {"passed": validation.get("passed", False), "checks": validation.get("checks", [])},
        "missing_data": validation.get("missing_data", []),
        "warnings": state.get("warnings", []),
        "agents": statuses,
        "outlook_rules": outlook.RULES,
        "methodology": [
            "The outlook label is computed by the fixed rules listed in this report from code-calculated components "
            "(trend, validated forecast, historical analogues, material news, downside risk). LLM agents explain "
            "the evidence but cannot set or change the label. The label is withheld when evidence quality is low.",
            "Probability of a positive return, the forecast interval, evidence quality, model calibration status and "
            "research completeness are reported separately and never combined into one confidence number.",
            "Technical indicators are computed deterministically from stored daily bars; the LLM only explains them "
            "and any value it repeats is checked against the calculation.",
            "Historical analogues sample past sessions in the same technical regime without overlap; fewer than "
            f"{analysis.MIN_ANALOGUES} analogues are shown but not scored.",
            "Fundamentals come from the company's latest annual SEC filing (XBRL), with valuation ratios computed "
            "from the latest close; US macro series come from Alpha Vantage. Both are cached, and values the LLM "
            "repeats are checked against the source data.",
            "The event study measures past abnormal returns (market model vs SPY) around the company's 10-Q and "
            "10-K filing dates from SEC EDGAR. It describes past reactions and is reported but not scored.",
            "On-chain metrics (Bitcoin: mempool.space; Ethereum, Solana: DefiLlama) are fetched from free public "
            "APIs and summarized in code as 30-day changes; they are reported but not scored.",
            "News is collected only from allow-listed sources, de-duplicated by canonical URL, and linked to "
            "instruments by whole-word symbol/alias matches. Claims must quote the article text verbatim; macro and "
            "sector factors must cite a data series or quote an article.",
            "Forecasts come from statistical models evaluated walk-forward (purged, out-of-sample) against a "
            "random-walk baseline; a model is primary only if it is validated, otherwise the baseline is reported. "
            "Intervals are 80% (10th-90th percentile) return ranges.",
            "The contrarian review must cite existing findings; analytical zones come from swing points widened by "
            "ATR and from the forecast range. They are not price targets.",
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
    nodes = {"validate_request": validate_request, "market_data": collect_market_data,
             "technical_analysis": technical, "historical_patterns": historical_patterns,
             "quant_forecast": quant_forecast, "fundamental_analysis": fundamental,
             "event_study": event_study_step, "correlation": correlation, "onchain_analysis": onchain_analysis,
             "news_gathering": gather_news, "news_analysis": analyze_news, "macro_analysis": macro,
             "sector_analysis": sector, "risk_assessment": risk_assessment, "contrarian_review": contrarian,
             "validation": validate, "synthesis": synthesis, "report": build_report}
    for name, fn in nodes.items():
        g.add_node(name, _node(name, fn))

    g.add_edge(START, "validate_request")
    g.add_conditional_edges("validate_request",
                            lambda s: "market_data" if s["agent_results"]["validate_request"]["status"] == "completed" else "report")
    g.add_conditional_edges("market_data",
                            lambda s: PARALLEL_AFTER_MARKET
                            if s["agent_results"]["market_data"]["status"] == "completed" else ["report"])
    for n in PARALLEL_AFTER_NEWS:
        g.add_edge("news_gathering", n)
    g.add_edge([n for n in PARALLEL_AFTER_MARKET if n != "news_gathering"] + PARALLEL_AFTER_NEWS, "risk_assessment")
    g.add_edge("risk_assessment", "contrarian_review")
    g.add_edge("contrarian_review", "validation")
    g.add_edge("validation", "synthesis")
    g.add_edge("synthesis", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)
