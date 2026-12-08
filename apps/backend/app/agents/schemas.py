"""Typed LLM output schemas. Every LLM response is validated against one of these."""

from typing import Literal

from pydantic import BaseModel, Field


class IndicatorObservation(BaseModel):
    indicator: str = Field(description="Exact key from the provided indicators object")
    value: float = Field(description="The value exactly as provided; do not recompute")
    interpretation: str = Field(max_length=600)
    stance: Literal["bullish", "bearish", "neutral"]


class TechnicalExplanation(BaseModel):
    summary: str = Field(max_length=1500)
    observations: list[IndicatorObservation] = Field(max_length=12)
    limitations: list[str] = Field(default_factory=list, max_length=6)


class NewsClaim(BaseModel):
    claim: str = Field(max_length=600)
    supporting_excerpt: str = Field(max_length=600, description="Verbatim quote copied from the article text")


class NewsItemAssessment(BaseModel):
    article_id: str
    relevant: bool = Field(description="Is the article materially about this instrument, its sector or its drivers?")
    topic: str = Field(max_length=100)
    event_type: str = Field(max_length=100)
    impact: Literal["positive", "negative", "mixed", "uncertain"]
    materiality: Literal["low", "medium", "high"]
    impact_horizon: Literal["days", "weeks", "months", "unclear"]
    confirmed_fact: bool = Field(description="True if the article reports a confirmed event, false for opinion/speculation")
    priced_in: Literal["likely", "unlikely", "unknown"]
    claims: list[NewsClaim] = Field(default_factory=list, max_length=5)


class NewsAnalysis(BaseModel):
    overall_summary: str = Field(max_length=1500)
    items: list[NewsItemAssessment]


# ---------------------------------------------------------------- Phase 4

class MetricObservation(BaseModel):
    metric: str = Field(description="Exact key from the provided metrics object")
    value: float = Field(description="The value exactly as provided; do not recompute")
    assessment: Literal["supportive", "concerning", "neutral"]
    interpretation: str = Field(max_length=600)


class FundamentalAssessment(BaseModel):
    summary: str = Field(max_length=1500)
    observations: list[MetricObservation] = Field(max_length=10)
    valuation_context: str = Field(max_length=800, description="Valuation in context, without peer numbers that were not provided")
    limitations: list[str] = Field(default_factory=list, max_length=6)


class EvidenceRef(BaseModel):
    kind: Literal["data", "article"]
    ref: str = Field(description="A data series id or an article id from the facts")
    excerpt: str = Field(default="", max_length=600, description="For articles: a verbatim quote from that article's text")


class ContextFactor(BaseModel):
    factor: str = Field(max_length=200)
    category: Literal["macro", "geopolitical", "sector", "technology", "regulatory"]
    direction: Literal["supportive", "adverse", "mixed", "unclear"]
    mechanism: str = Field(max_length=800, description="How this factor would affect the instrument (transmission mechanism)")
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=4)


class ContextAssessment(BaseModel):
    summary: str = Field(max_length=1500)
    factors: list[ContextFactor] = Field(max_length=8)
    limitations: list[str] = Field(default_factory=list, max_length=6)


class Challenge(BaseModel):
    target_finding_id: str = Field(description="Id of the finding being challenged")
    counter_argument: str = Field(max_length=800)
    evidence_finding_ids: list[str] = Field(min_length=1, max_length=4, description="Ids of findings that support the challenge")
    what_would_change_view: str = Field(max_length=400)


class ContrarianReview(BaseModel):
    summary: str = Field(max_length=1200)
    challenges: list[Challenge] = Field(max_length=6)
    unsupported_assumptions: list[str] = Field(default_factory=list, max_length=6)
    possibly_priced_in: list[str] = Field(default_factory=list, max_length=4, description="Finding ids that may already be priced in")


class SynthesisNarrative(BaseModel):
    executive_summary: str = Field(max_length=1500)
    why_bullish: list[str] = Field(max_length=6)
    why_bearish: list[str] = Field(max_length=6)
    what_to_monitor: list[str] = Field(max_length=6)
    limitations: list[str] = Field(default_factory=list, max_length=6)
