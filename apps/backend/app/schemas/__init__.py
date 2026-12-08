from datetime import datetime

from pydantic import BaseModel, ConfigDict


class InstrumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    symbol: str
    name: str
    asset_class: str
    exchange: str
    currency: str
    timezone: str
    sector: str | None
    industry: str | None


class QuoteOut(BaseModel):
    instrument_id: str
    price: float
    previous_close: float | None
    change: float | None
    change_pct: float | None
    currency: str
    market_timestamp: datetime
    retrieved_at: datetime
    provider_id: str
    freshness_status: str
    market_status: str


class BarOut(BaseModel):
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class HistoryOut(BaseModel):
    instrument_id: str
    timeframe: str
    provider_id: str
    freshness_status: str
    bars: list[BarOut]


class TechnicalPoint(BaseModel):
    time: datetime
    sma20: float | None
    sma50: float | None
    sma200: float | None
    ema20: float | None
    bb_upper: float | None
    bb_lower: float | None
    rsi14: float | None
    macd: float | None
    macd_signal: float | None
    macd_hist: float | None


class TechnicalsOut(BaseModel):
    instrument_id: str
    timeframe: str
    as_of: datetime | None
    latest: dict[str, float | None]
    trend: str
    trend_methodology: str
    freshness_status: str
    series: list[TechnicalPoint]


class SnapshotItem(BaseModel):
    instrument: InstrumentOut
    quote: QuoteOut
    sparkline: list[float]


class ProviderStatus(BaseModel):
    id: str
    provider_type: str
    enabled: bool
    description: str | None
    license_metadata: dict
    latest_bar: datetime | None
    bar_count: int


class DataStatusOut(BaseModel):
    demo_mode: bool
    demo_instruments: list[str]  # symbols still served by the mock provider
    checked_at: datetime
    providers: list[ProviderStatus]
