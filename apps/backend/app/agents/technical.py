"""Technical analysis agent: indicators are computed in code; the LLM only explains them.
Every number the LLM repeats is checked against the calculation."""

from sqlalchemy.orm import Session

from app.agents.base import AgentOutcome, unverified_numbers
from app.agents.prompts import TECHNICAL_SYSTEM, with_facts
from app.agents.schemas import TechnicalExplanation
from app.llm.clients import LLMError
from app.llm.gateway import LLMGateway
from app.models import Instrument
from app.services import market_data

TASK = "technical_explanation"


def run(db: Session, gateway: LLMGateway, inst: Instrument) -> AgentOutcome:
    tech = market_data.get_technicals(db, inst, "1d")
    indicators = {k: round(v, 6) for k, v in tech.latest.items() if v is not None}
    calculated = {"as_of": tech.as_of.isoformat() if tech.as_of else None, "timeframe": "1d", "trend": tech.trend,
                  "trend_methodology": tech.trend_methodology, "indicators": indicators,
                  "freshness_status": tech.freshness_status}
    if not indicators:
        return AgentOutcome(output={"calculated": calculated, "explanation": None},
                            warnings=["No price history: technical indicators unavailable."])

    facts = {"instrument": {"symbol": inst.symbol, "name": inst.name, "asset_class": inst.asset_class},
             **calculated}
    try:
        res = gateway.structured(TASK, TECHNICAL_SYSTEM, with_facts("Explain these calculated indicators.", facts),
                                 TechnicalExplanation)
    except LLMError as e:
        return AgentOutcome(output={"calculated": calculated, "explanation": None}, error=f"LLM explanation failed: {e}")

    expl: TechnicalExplanation = res.output
    warnings, kept, rejected = [], [], []
    for o in expl.observations:
        actual = indicators.get(o.indicator)
        if actual is None:
            rejected.append({**o.model_dump(), "reason": "unknown indicator"})
        elif abs(o.value - actual) > max(1e-6, 0.005 * abs(actual)):
            rejected.append({**o.model_dump(), "reason": f"value does not match calculation ({actual})"})
        else:
            kept.append({**o.model_dump(), "value": actual})
    if rejected:
        warnings.append(f"{len(rejected)} LLM observation(s) rejected: values not matching the calculation.")
    prose = " ".join([expl.summary, *(o["interpretation"] for o in kept)])
    if bad := unverified_numbers(prose, list(indicators.values())):
        warnings.append(f"Explanation mentions numbers not found in the calculation: {', '.join(bad[:8])}")

    evidence = [{"source_type": "calculation", "source_id": f"technicals:{inst.id}:{calculated['as_of']}",
                 "claim": f"{o['indicator']} = {o['value']:.4g}: {o['interpretation']}", "sentiment": o["stance"],
                 "confidence": "high"} for o in kept]
    return AgentOutcome(
        output={"calculated": calculated,
                "explanation": {"summary": expl.summary, "observations": kept, "limitations": expl.limitations,
                                "rejected_observations": rejected, "unverified_numbers": bad}},
        warnings=warnings, evidence=evidence, llm=res)
