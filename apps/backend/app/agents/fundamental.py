"""Fundamental analysis agent (equities only): metrics come from the data provider; the LLM only assesses them.
Every metric value the LLM repeats is checked against the provider data."""

from sqlalchemy.orm import Session

from app.agents.base import AgentOutcome, unverified_numbers
from app.agents.prompts import FUNDAMENTAL_SYSTEM, with_facts
from app.agents.schemas import FundamentalAssessment
from app.llm.clients import LLMError
from app.llm.gateway import LLMGateway
from app.models import Instrument
from app.services import market_data, reference_data

TASK = "fundamental_analysis"


def run(db: Session, gateway: LLMGateway, inst: Instrument) -> AgentOutcome:
    latest = market_data._latest_bar(db, inst)
    data = reference_data.fundamentals(db, inst, price=latest.close if latest else None)
    if inst.asset_class != "equity":
        return AgentOutcome(output={"data": data}, skipped=data["reason"])
    if not data["available"]:
        return AgentOutcome(output={"data": data, "assessment": None})  # reported under missing data
    warnings = [] if data["status"] in ("fresh", "cached") else \
        [f"Fundamentals are from an older cached copy (fetched {data['fetched_at']})."]
    metrics = data["metrics"]
    facts = {"instrument": {"symbol": inst.symbol, "name": inst.name, "sector": inst.sector, "industry": inst.industry},
             "fiscal_year_end": data["period_end"], "filed": data.get("filed"), "currency": data.get("currency"),
             "valuation_price": data.get("price_used"), "metrics": metrics}
    try:
        res = gateway.structured(TASK, FUNDAMENTAL_SYSTEM, with_facts("Assess these company metrics.", facts),
                                 FundamentalAssessment)
    except LLMError as e:
        return AgentOutcome(output={"data": data, "assessment": None}, warnings=warnings,
                            error=f"LLM fundamental analysis failed: {e}")

    a: FundamentalAssessment = res.output
    kept, rejected = [], []
    for o in a.observations:
        actual = metrics.get(o.metric)
        if actual is None:
            rejected.append({**o.model_dump(), "reason": "unknown metric"})
        elif abs(o.value - actual) > max(1e-6, 0.005 * abs(actual)):
            rejected.append({**o.model_dump(), "reason": f"value does not match provider data ({actual})"})
        else:
            kept.append({**o.model_dump(), "value": actual})
    if rejected:
        warnings.append(f"{len(rejected)} LLM observation(s) rejected: values not matching provider data.")
    prose = " ".join([a.summary, a.valuation_context, *(o["interpretation"] for o in kept)])
    if bad := unverified_numbers(prose, list(metrics.values())):
        warnings.append(f"Assessment mentions numbers not found in the data: {', '.join(bad[:8])}")
    stance = {"supportive": "positive", "concerning": "negative", "neutral": "neutral"}
    evidence = [{"source_type": "fundamental", "source_id": data["source_id"],
                 "claim": f"{o['metric']} = {o['value']:.4g}: {o['interpretation']}",
                 "sentiment": stance[o["assessment"]], "confidence": "medium"} for o in kept]
    return AgentOutcome(
        output={"data": data, "assessment": {"summary": a.summary, "observations": kept,
                                             "valuation_context": a.valuation_context, "limitations": a.limitations,
                                             "rejected_observations": rejected, "unverified_numbers": bad}},
        warnings=warnings, evidence=evidence, llm=res)
