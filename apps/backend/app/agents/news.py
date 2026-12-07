"""News analysis agent: the LLM classifies linked articles; every cited claim must quote the article text."""

import re

from sqlalchemy.orm import Session

from app.agents.base import AgentOutcome
from app.agents.prompts import NEWS_SYSTEM, with_facts
from app.agents.schemas import NewsAnalysis
from app.llm.clients import LLMError
from app.llm.gateway import LLMGateway
from app.models import Instrument
from app.services import news as news_service

TASK = "news_analysis"
LOOKBACK_DAYS = 30
MAX_ARTICLES = 8
TEXT_CHARS = 1500


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[“”\"'‘’]", "", s)).strip().lower()


def _confidence(trust_tier: str, confirmed: bool) -> str:
    if trust_tier == "demo":
        return "low"
    if confirmed and trust_tier == "primary":
        return "high"
    return "medium" if confirmed else "low"


def run(db: Session, gateway: LLMGateway, inst: Instrument) -> AgentOutcome:
    rows = news_service.articles_for(db, inst.id, days=LOOKBACK_DAYS, limit=MAX_ARTICLES)
    if not rows:
        return AgentOutcome(output={"articles": [], "analysis": None},
                            warnings=[f"No news linked to {inst.symbol} in the last {LOOKBACK_DAYS} days."])

    articles = {}
    for a, link in rows:
        text = " ".join(t for t in (a.summary, a.excerpt) if t)[:TEXT_CHARS] or a.title
        articles[a.id] = {"id": a.id, "title": a.title, "publisher": a.publisher, "url": a.url,
                          "published_at": a.published_at.isoformat() if a.published_at else None,
                          "trust_tier": a.trust_tier, "relevance_score": link.relevance_score,
                          "relation_type": link.relation_type, "text": text}
    facts = {"instrument": {"symbol": inst.symbol, "name": inst.name, "asset_class": inst.asset_class,
                            "sector": inst.sector},
             "articles": [{k: v for k, v in art.items() if k in ("id", "title", "publisher", "published_at", "text")}
                          for art in articles.values()]}
    citations = list(articles.values())
    try:
        res = gateway.structured(TASK, NEWS_SYSTEM, with_facts("Assess these articles.", facts), NewsAnalysis)
    except LLMError as e:
        return AgentOutcome(output={"articles": citations, "analysis": None}, error=f"LLM news analysis failed: {e}")

    warnings, items, evidence = [], [], []
    unknown = unsupported = 0
    for item in res.output.items:
        art = articles.get(item.article_id)
        if art is None:
            unknown += 1
            continue
        haystack = _norm(f"{art['title']} {art['text']}")
        claims, dropped = [], []
        for c in item.claims:
            (claims if _norm(c.supporting_excerpt) and _norm(c.supporting_excerpt) in haystack else dropped).append(c.model_dump())
        unsupported += len(dropped)
        entry = {**item.model_dump(exclude={"claims"}), "claims": claims, "unsupported_claims": dropped}
        items.append(entry)
        if item.relevant:
            evidence += [{"source_type": "news", "source_id": art["id"], "claim": c["claim"],
                          "supporting_excerpt": c["supporting_excerpt"], "sentiment": item.impact,
                          "materiality": item.materiality, "impact_horizon": item.impact_horizon,
                          "confidence": _confidence(art["trust_tier"], item.confirmed_fact)} for c in claims]
    if unknown:
        warnings.append(f"{unknown} assessment(s) referenced unknown article IDs and were discarded.")
    if unsupported:
        warnings.append(f"{unsupported} claim(s) removed: supporting quote not found in the article text.")
    if missing := [a for a in articles if a not in {i["article_id"] for i in items}]:
        warnings.append(f"{len(missing)} article(s) were not assessed by the model.")
    if any(a["trust_tier"] == "demo" for a in articles.values()):
        warnings.append("Some articles are synthetic DEMO news.")
    return AgentOutcome(output={"articles": citations,
                                "analysis": {"overall_summary": res.output.overall_summary, "items": items}},
                        warnings=warnings, evidence=evidence, llm=res)
