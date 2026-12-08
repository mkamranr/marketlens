import uuid
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.db.types import UTCDateTime


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DataProvider(Base):
    __tablename__ = "data_providers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider_type: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str | None] = mapped_column(String(500))
    license_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    # Admin-editable settings (base_url, limits, channel, ...) overriding config/providers.yaml defaults.
    settings: Mapped[dict | None] = mapped_column(JSON, default=dict)
    encrypted_api_key: Mapped[str | None] = mapped_column(String(1000))  # Fernet; never returned by the API
    credential_reference: Mapped[str | None] = mapped_column(String(100))  # env var name holding the key
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class ProviderCall(Base):
    """One outbound request to a market-data provider; used to enforce per-minute/day/month budgets."""

    __tablename__ = "provider_calls"
    __table_args__ = (Index("ix_provider_calls_provider_time", "provider_id", "called_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    provider_id: Mapped[str] = mapped_column(String(64))
    called_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    endpoint: Mapped[str] = mapped_column(String(200))  # path only; never the query string (may hold the key)
    status: Mapped[str] = mapped_column(String(32), default="sent")


class Instrument(Base):
    __tablename__ = "instruments"
    __table_args__ = (Index("ix_instruments_symbol_exchange", "symbol", "exchange", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(200))
    asset_class: Mapped[str] = mapped_column(String(16), index=True)
    exchange: Mapped[str] = mapped_column(String(32))
    provider_symbol: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(8))
    timezone: Mapped[str] = mapped_column(String(64))
    sector: Mapped[str | None] = mapped_column(String(100))
    industry: Mapped[str | None] = mapped_column(String(100))
    meta: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class MarketBar(Base):
    __tablename__ = "market_bars"

    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    adjusted_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    provider_id: Mapped[str] = mapped_column(String(64))
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MarketQuote(Base):
    __tablename__ = "market_quotes"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)
    price: Mapped[float] = mapped_column(Float)
    bid: Mapped[float | None] = mapped_column(Float)
    ask: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8))
    market_timestamp: Mapped[datetime] = mapped_column(UTCDateTime)
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    provider_id: Mapped[str] = mapped_column(String(64))
    freshness_status: Mapped[str] = mapped_column(String(16))


# ---------------------------------------------------------------- Phase 2: LLM gateway

class LLMProvider(Base):
    __tablename__ = "llm_providers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    provider_type: Mapped[str] = mapped_column(String(32))  # openai_compatible | ollama | mock
    base_url: Mapped[str | None] = mapped_column(String(500))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    configuration_json: Mapped[dict] = mapped_column(JSON, default=dict)  # timeout_s, max_retries
    # Name of an environment variable holding the API key, if any.
    credential_reference: Mapped[str | None] = mapped_column(String(128))
    # Fernet-encrypted API key entered through the UI. Never returned by the API.
    encrypted_api_key: Mapped[str | None] = mapped_column(String(2000))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class LLMModel(Base):
    __tablename__ = "llm_models"
    __table_args__ = (Index("ix_llm_models_provider_model", "provider_id", "model_name", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    provider_id: Mapped[str] = mapped_column(ForeignKey("llm_providers.id", ondelete="CASCADE"))
    model_name: Mapped[str] = mapped_column(String(200))
    context_window: Mapped[int | None] = mapped_column()
    capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Admin-entered prices (USD per million tokens) for cost reporting; empty for self-hosted models.
    input_cost_per_mtok: Mapped[float | None] = mapped_column(Float)
    output_cost_per_mtok: Mapped[float | None] = mapped_column(Float)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    actor_id: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(100))
    resource_type: Mapped[str] = mapped_column(String(50))
    resource_id: Mapped[str | None] = mapped_column(String(100))
    meta: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


# ---------------------------------------------------------------- Phase 2: news

class NewsArticle(Base):
    __tablename__ = "news_articles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id: Mapped[str] = mapped_column(String(64), index=True)  # configured news source (config/news.yaml)
    external_id: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(1000))
    url: Mapped[str | None] = mapped_column(String(2000))
    canonical_url: Mapped[str | None] = mapped_column(String(2000))
    publisher: Mapped[str | None] = mapped_column(String(200))
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    language: Mapped[str | None] = mapped_column(String(16))
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    summary: Mapped[str | None] = mapped_column(String(4000))
    # Permitted excerpt only; full article text is not retained (spec 12.2).
    excerpt: Mapped[str | None] = mapped_column(String(4000))
    trust_tier: Mapped[str] = mapped_column(String(16))  # primary | secondary | tertiary | demo
    license_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    meta: Mapped[dict] = mapped_column("metadata", JSON, default=dict)


class NewsInstrumentLink(Base):
    __tablename__ = "news_instrument_links"

    news_id: Mapped[str] = mapped_column(ForeignKey("news_articles.id", ondelete="CASCADE"), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True,
                                               index=True)
    relevance_score: Mapped[float] = mapped_column(Float)
    relation_type: Mapped[str] = mapped_column(String(32))  # title_mention | body_mention | provider_tag


class IngestedFile(Base):
    """Bundles already processed, so they are not re-read on every sync."""

    __tablename__ = "ingested_files"

    name: Mapped[str] = mapped_column(String(300), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64))
    processed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    articles_added: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(16))  # ok | error
    detail: Mapped[str | None] = mapped_column(String(2000))


# ---------------------------------------------------------------- Phase 2: research runs

class ResearchRun(Base):
    __tablename__ = "research_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    horizons: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16))  # queued | running | completed | partial | failed
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    graph_version: Mapped[str] = mapped_column(String(32))
    final_report_json: Mapped[dict | None] = mapped_column(JSON)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    agent_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))  # pending | running | completed | failed | skipped
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    model_id: Mapped[str | None] = mapped_column(String(200))
    provider_id: Mapped[str | None] = mapped_column(String(64))
    output_json: Mapped[dict | None] = mapped_column(JSON)
    error_details: Mapped[str | None] = mapped_column(String(4000))
    token_usage: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)


class EvidenceItem(Base):
    __tablename__ = "evidence_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    research_run_id: Mapped[str] = mapped_column(ForeignKey("research_runs.id", ondelete="CASCADE"), index=True)
    agent_name: Mapped[str] = mapped_column(String(64))
    source_type: Mapped[str] = mapped_column(String(32))  # news | calculation | fundamental | macro_data
    source_id: Mapped[str | None] = mapped_column(String(100))
    claim: Mapped[str] = mapped_column(String(2000))
    sentiment: Mapped[str | None] = mapped_column(String(16))
    materiality: Mapped[str | None] = mapped_column(String(16))
    impact_horizon: Mapped[str | None] = mapped_column(String(16))
    confidence: Mapped[str | None] = mapped_column(String(16))
    supporting_excerpt: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# ---------------------------------------------------------------- Phase 3: forecasting

class ForecastModel(Base):
    """Registry of forecast model versions (synced from code at startup/seed)."""

    __tablename__ = "forecast_models"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)  # "<name>@<version>"
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(String(1000))
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ModelEvaluation(Base):
    """Walk-forward (out-of-sample) evaluation of one model on one instrument and horizon."""

    __tablename__ = "model_evaluations"
    __table_args__ = (Index("ix_model_eval_lookup", "instrument_id", "horizon", "model_id", "evaluated_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    model_id: Mapped[str] = mapped_column(ForeignKey("forecast_models.id"))
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    asset_class: Mapped[str] = mapped_column(String(16))
    horizon: Mapped[str] = mapped_column(String(8))
    evaluated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    data_cutoff: Mapped[datetime] = mapped_column(UTCDateTime)  # last bar available to the evaluation
    method: Mapped[dict] = mapped_column(JSON, default=dict)  # step, start, purge rule
    scores: Mapped[dict] = mapped_column(JSON, default=dict)  # additive sums (poolable)
    status: Mapped[str] = mapped_column(String(24))  # baseline | validated | no_skill | miscalibrated | insufficient_data
    status_reason: Mapped[str] = mapped_column(String(300))


class Forecast(Base):
    __tablename__ = "forecasts"
    __table_args__ = (Index("ix_forecasts_instrument_horizon", "instrument_id", "horizon", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    research_run_id: Mapped[str | None] = mapped_column(ForeignKey("research_runs.id", ondelete="SET NULL"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    horizon: Mapped[str] = mapped_column(String(8))
    as_of: Mapped[datetime] = mapped_column(UTCDateTime)  # timestamp of the last bar used (input cutoff)
    target_date: Mapped[date] = mapped_column(Date)
    expected_return: Mapped[float] = mapped_column(Float)  # simple return
    probability_positive: Mapped[float] = mapped_column(Float)
    lower_interval: Mapped[float] = mapped_column(Float)  # 10th percentile simple return (80% interval)
    upper_interval: Mapped[float] = mapped_column(Float)  # 90th percentile
    median_return: Mapped[float] = mapped_column(Float)
    expected_volatility: Mapped[float] = mapped_column(Float)  # annualized
    model_id: Mapped[str] = mapped_column(ForeignKey("forecast_models.id"))
    model_version: Mapped[str] = mapped_column(String(16))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    training_cutoff: Mapped[datetime | None] = mapped_column(UTCDateTime)  # last bar whose outcome was in training
    calibration_status: Mapped[str] = mapped_column(String(24))
    evaluation_id: Mapped[str | None] = mapped_column(ForeignKey("model_evaluations.id", ondelete="SET NULL"))
    data_provider: Mapped[str] = mapped_column(String(64))
    inputs_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ForecastOutcome(Base):
    __tablename__ = "forecast_outcomes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    forecast_id: Mapped[str] = mapped_column(ForeignKey("forecasts.id", ondelete="CASCADE"), unique=True)
    evaluation_timestamp: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    outcome_bar_time: Mapped[datetime] = mapped_column(UTCDateTime)
    realized_return: Mapped[float] = mapped_column(Float)  # simple return
    forecast_error: Mapped[float] = mapped_column(Float)  # expected - realized
    direction_correct: Mapped[bool | None] = mapped_column(Boolean)  # None when the forecast had no direction
    inside_interval: Mapped[bool] = mapped_column(Boolean)
    evaluation_status: Mapped[str] = mapped_column(String(16))  # evaluated


# ---------------------------------------------------------------- Phase 4: reference data

class ReferenceSnapshot(Base):
    """Cached reference data from a provider (company overview, macro series), refreshed after a TTL."""

    __tablename__ = "reference_snapshots"
    __table_args__ = (Index("ix_reference_kind_key", "kind", "key", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))  # sec_tickers | sec_facts | macro
    key: Mapped[str] = mapped_column(String(100))  # symbol or series id
    provider_id: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


# ---------------------------------------------------------------- Phase 5: users, watchlists, alerts, jobs

ROLES = ("admin", "analyst", "standard", "readonly")


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)  # stored lower-case
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(16))  # admin | analyst | standard | readonly
    password_hash: Mapped[str] = mapped_column(String(200))  # argon2id
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class UserSession(Base):
    """Server-side session; the cookie holds a random token, the table only its SHA-256."""

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256(token) hex
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    user_agent: Mapped[str | None] = mapped_column(String(300))


class Watchlist(Base):
    __tablename__ = "watchlists"
    __table_args__ = (Index("ix_watchlists_user_name", "user_id", "name", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    watchlist_id: Mapped[str] = mapped_column(ForeignKey("watchlists.id", ondelete="CASCADE"), primary_key=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)
    # price_above | price_below | outlook_change | material_news | data_stale
    kind: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict] = mapped_column(JSON, default=dict)  # e.g. {"threshold": 200.0}
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    armed: Mapped[bool] = mapped_column(Boolean, default=True)  # price/stale alerts re-arm when the condition clears
    last_triggered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_dedupe", "user_id", "dedupe_key", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    alert_id: Mapped[str | None] = mapped_column(ForeignKey("alert_rules.id", ondelete="SET NULL"))
    instrument_id: Mapped[str | None] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(String(2000))
    trigger_condition: Mapped[str] = mapped_column(String(500))
    link: Mapped[str | None] = mapped_column(String(300))
    dedupe_key: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class JobRun(Base):
    __tablename__ = "job_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(64), index=True)
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(16))  # running | ok | failed
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
