"""Contrarian review and synthesis. Both work only on findings already produced by other agents (each has an
id); the contrarian must cite finding ids, and the synthesis may explain but never change the rule-based label."""

import json

from sqlalchemy.orm import Session

from app.agents.base import _NUMBER, AgentOutcome, unverified_numbers
from app.agents.prompts import CONTRARIAN_SYSTEM, SYNTHESIS_SYSTEM, with_facts
from app.agents.schemas import ContrarianReview, SynthesisNarrative
from app.llm.clients import LLMError
from app.llm.gateway import LLMGateway


def contrarian(db: Session, gateway: LLMGateway, instrument: dict, findings: list[dict], outlooks: list[dict],
               leading_stance: str) -> AgentOutcome:
    ids = {f["id"] for f in findings}
    facts = {"instrument": instrument, "leading_stance": leading_stance, "findings": findings,
             "provisional_outlooks": [{k: o[k] for k in ("horizon", "label_text", "score_total", "conflicting_evidence")}
                                      for o in outlooks]}
    try:
        res = gateway.structured("contrarian_review", CONTRARIAN_SYSTEM,
                                 with_facts("Challenge the leading thesis.", facts), ContrarianReview)
    except LLMError as e:
        return AgentOutcome(output={"review": None}, error=f"LLM contrarian review failed: {e}")
    r: ContrarianReview = res.output
    kept, dropped = [], []
    for c in r.challenges:
        bad = [i for i in [c.target_finding_id, *c.evidence_finding_ids] if i not in ids]
        if c.target_finding_id in c.evidence_finding_ids:
            bad.append("a finding cannot support a challenge to itself")
        (dropped if bad else kept).append({**c.model_dump(), **({"reasons": bad} if bad else {})})
    warnings = [f"{len(dropped)} challenge(s) removed: they cited unknown findings."] if dropped else []
    return AgentOutcome(output={"review": {"summary": r.summary, "leading_stance": leading_stance, "challenges": kept,
                                           "removed_challenges": dropped,
                                           "unsupported_assumptions": r.unsupported_assumptions,
                                           "possibly_priced_in": [i for i in r.possibly_priced_in if i in ids]}},
                        warnings=warnings, llm=res)


def _numbers(obj) -> list[float]:
    """Every number in the facts: numeric values plus numbers written inside strings."""
    out: list[float] = []
    for raw in _NUMBER.findall(json.dumps(obj, default=str)):
        try:
            v = float(raw.rstrip("%").replace(",", ""))
        except ValueError:
            continue
        out += [v, v / 100] if raw.endswith("%") else [v, v * 100]
    return out


def synthesis(db: Session, gateway: LLMGateway, instrument: dict, findings: list[dict], outlooks: list[dict],
              invalidation: list[str], missing: list[str]) -> AgentOutcome:
    facts = {"instrument": instrument, "outlooks": [{k: o[k] for k in ("horizon", "label_text", "score_total",
                                                                        "evidence_quality", "withheld_reason")}
                                                    for o in outlooks],
             "findings": findings, "invalidation": invalidation, "missing_data": missing}
    try:
        res = gateway.structured("synthesis", SYNTHESIS_SYSTEM, with_facts("Write the research summary.", facts),
                                 SynthesisNarrative)
    except LLMError as e:
        return AgentOutcome(output={"narrative": None}, error=f"LLM synthesis failed: {e}")
    n: SynthesisNarrative = res.output
    text = " ".join([n.executive_summary, *n.why_bullish, *n.why_bearish, *n.what_to_monitor])
    bad = unverified_numbers(text, _numbers(facts))
    warnings = [f"Summary mentions numbers not found in the findings: {', '.join(bad[:8])}"] if bad else []
    return AgentOutcome(output={"narrative": {**n.model_dump(), "unverified_numbers": bad}}, warnings=warnings, llm=res)
