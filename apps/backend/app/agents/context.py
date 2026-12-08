"""Macro/geopolitical and sector context agents. Data series and articles are collected in code; the LLM
names the relevant factors and their transmission mechanism. Every factor must cite a provided data series or
article (articles with a verbatim quote); factors without valid evidence are removed."""

from sqlalchemy.orm import Session

from app.agents.base import AgentOutcome, unverified_numbers
from app.agents.news import LOOKBACK_DAYS, TEXT_CHARS, _norm
from app.agents.prompts import MACRO_SYSTEM, SECTOR_SYSTEM, with_facts
from app.agents.schemas import ContextAssessment
from app.llm.clients import LLMError
from app.llm.gateway import LLMGateway
from app.models import Instrument
from app.services import news as news_service
from app.services import reference_data

MAX_ARTICLES = 6
DIRECTION_SENTIMENT = {"supportive": "positive", "adverse": "negative", "mixed": "mixed", "unclear": "uncertain"}


def _articles(db: Session, inst: Instrument) -> dict[str, dict]:
    out = {}
    for a, _ in news_service.articles_for(db, inst.id, days=LOOKBACK_DAYS, limit=MAX_ARTICLES):
        out[a.id] = {"id": a.id, "title": a.title, "publisher": a.publisher, "url": a.url, "trust_tier": a.trust_tier,
                     "published_at": a.published_at.isoformat() if a.published_at else None,
                     "text": " ".join(t for t in (a.summary, a.excerpt) if t)[:TEXT_CHARS] or a.title}
    return out


def _check(assessment: ContextAssessment, series: dict[str, dict], articles: dict[str, dict]) -> tuple[list, list]:
    """Keep factors whose every evidence reference exists (and whose article quotes are verbatim)."""
    kept, dropped = [], []
    for f in assessment.factors:
        problems = []
        for ev in f.evidence:
            if ev.kind == "data" and ev.ref not in series:
                problems.append(f"unknown data series '{ev.ref}'")
            elif ev.kind == "article":
                art = articles.get(ev.ref)
                if art is None:
                    problems.append(f"unknown article '{ev.ref}'")
                elif not _norm(ev.excerpt) or _norm(ev.excerpt) not in _norm(f"{art['title']} {art['text']}"):
                    problems.append("quote not found in the article text")
        (dropped if problems else kept).append({**f.model_dump(), **({"reasons": problems} if problems else {})})
    return kept, dropped


def run(db: Session, gateway: LLMGateway, inst: Instrument, scope: str) -> AgentOutcome:
    """scope: 'macro' (macro + geopolitical) or 'sector' (sector + technology + regulatory)."""
    task, system = ("macro_analysis", MACRO_SYSTEM) if scope == "macro" else ("sector_analysis", SECTOR_SYSTEM)
    warnings = []
    series: dict[str, dict] = {}
    macro = None
    if scope == "macro":
        macro = reference_data.macro(db)
        series = {s["id"]: s for s in macro["series"]}
        if any(s["status"] == "stale_cache" for s in series.values()):
            warnings.append("Some macro series are from an older cached copy.")
    articles = _articles(db, inst)
    if not series and not articles:
        return AgentOutcome(output={"macro": macro, "assessment": None},
                            warnings=warnings + ["No macro data or related news available."])

    facts = {"instrument": {"symbol": inst.symbol, "name": inst.name, "asset_class": inst.asset_class,
                            "sector": inst.sector, "industry": inst.industry},
             "scope": scope,
             "macro_series": [{k: s[k] for k in ("id", "label", "unit", "date", "value", "three_months_earlier",
                                                 "twelve_months_earlier", "change_12m")} for s in series.values()],
             "articles": [{k: a[k] for k in ("id", "title", "publisher", "published_at", "text")} for a in articles.values()]}
    try:
        res = gateway.structured(task, system, with_facts(f"Identify the {scope} factors.", facts), ContextAssessment)
    except LLMError as e:
        return AgentOutcome(output={"macro": macro, "assessment": None}, warnings=warnings,
                            error=f"LLM {scope} analysis failed: {e}")

    kept, dropped = _check(res.output, series, articles)
    if dropped:
        warnings.append(f"{len(dropped)} factor(s) removed: evidence missing or quote not found in the source.")
    numbers = [v for s in series.values() for k in ("value", "three_months_earlier", "twelve_months_earlier",
                                                    "change_12m") if (v := s.get(k)) is not None]
    prose = " ".join([res.output.summary, *(f["mechanism"] for f in kept)])
    bad = unverified_numbers(prose, numbers) if scope == "macro" else []
    if bad:
        warnings.append(f"Assessment mentions numbers not found in the data: {', '.join(bad[:8])}")
    if any(a["trust_tier"] == "demo" for a in articles.values()):
        warnings.append("Some articles are synthetic DEMO news.")

    evidence = []
    for f in kept:
        for ev in f["evidence"]:
            src = series.get(ev["ref"]) if ev["kind"] == "data" else articles[ev["ref"]]
            evidence.append({"source_type": "macro_data" if ev["kind"] == "data" else "news",
                             "source_id": src["source_id"] if ev["kind"] == "data" else src["id"],
                             "claim": f"{f['factor']}: {f['mechanism']}", "supporting_excerpt": ev["excerpt"] or None,
                             "sentiment": DIRECTION_SENTIMENT[f["direction"]],
                             "confidence": "low" if ev["kind"] == "article" and src["trust_tier"] == "demo" else "medium"})
    return AgentOutcome(output={"macro": macro, "articles": list(articles.values()),
                                "assessment": {"summary": res.output.summary, "factors": kept,
                                               "removed_factors": dropped, "limitations": res.output.limitations,
                                               "unverified_numbers": bad}},
                        warnings=warnings, evidence=evidence, llm=res)
