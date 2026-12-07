"""Provider adapter interfaces. Agents and services depend on these, never on a vendor."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class RawBar:
    """A bar as returned by a provider, before normalization. `timestamp` may be naive or any tz."""

    timestamp: datetime | str
    open: float
    high: float
    low: float
    close: float
    volume: float
    adjusted_close: float | None = None


@dataclass(frozen=True)
class ProviderQuote:
    price: float
    previous_close: float | None
    market_timestamp: datetime
    currency: str
    freshness_status: str  # "live" | "delayed" | "demo" | "stale"
    bid: float | None = None
    ask: float | None = None
    volume: float | None = None


class MarketDataProvider(Protocol):
    provider_id: str

    def get_ohlcv(self, instrument: dict, timeframe: str, start: date, end: date) -> list[RawBar]: ...

    def get_quote(self, instrument: dict) -> ProviderQuote: ...
