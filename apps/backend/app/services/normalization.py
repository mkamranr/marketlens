"""Normalize provider bars: UTC timestamps, chronological order, no duplicates, consistent OHLC."""

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.providers.base import RawBar


@dataclass(frozen=True)
class NormalizedBar:
    timestamp: datetime  # tz-aware UTC
    open: float
    high: float
    low: float
    close: float
    volume: float
    adjusted_close: float | None


@dataclass
class NormalizationReport:
    bars: list[NormalizedBar] = field(default_factory=list)
    duplicates: int = 0
    out_of_order: int = 0
    invalid: int = 0


def to_utc(ts: datetime | str, exchange_tz: str) -> datetime:
    """Naive timestamps are interpreted in the exchange timezone; aware ones are converted."""
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=ZoneInfo(exchange_tz))
    return ts.astimezone(timezone.utc)


def _valid(b: RawBar) -> bool:
    values = (b.open, b.high, b.low, b.close, b.volume)
    if any(v is None or not math.isfinite(v) for v in values):
        return False
    return b.low > 0 and b.volume >= 0 and b.high >= max(b.open, b.close, b.low) and b.low <= min(b.open, b.close)


def normalize_bars(raw: list[RawBar], exchange_tz: str) -> NormalizationReport:
    report = NormalizationReport()
    by_ts: dict[datetime, NormalizedBar] = {}
    last_ts: datetime | None = None
    for b in raw:
        if not _valid(b):
            report.invalid += 1
            continue
        ts = to_utc(b.timestamp, exchange_tz)
        if last_ts is not None and ts < last_ts:
            report.out_of_order += 1
        last_ts = ts
        if ts in by_ts:
            report.duplicates += 1  # keep the first occurrence
            continue
        by_ts[ts] = NormalizedBar(ts, b.open, b.high, b.low, b.close, b.volume, b.adjusted_close)
    report.bars = [by_ts[k] for k in sorted(by_ts)]
    return report
