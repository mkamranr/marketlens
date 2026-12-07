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
