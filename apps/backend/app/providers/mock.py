"""Deterministic synthetic market data for development and tests.

THIS IS NOT REAL MARKET DATA. Prices follow a seeded geometric Brownian motion starting on
EPOCH, so a given (symbol, date) always yields the same bar regardless of when it is requested.
Every output is labelled freshness_status="demo".

Conventions:
- Daily bars are stamped at session OPEN (crypto/forex 00:00 UTC; others the exchange's regular open, local time,
  returned naive to exercise timezone normalization).
- Only completed sessions are returned (session close <= now), so no bar ever describes the future.
- Calendar: crypto trades every day; everything else follows its exchange calendar (weekends and holidays).
"""

import hashlib
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

from app.providers.base import ProviderQuote, RawBar
from app.quantitative import calendars

EPOCH = date(2019, 1, 1)
UTC_SESSION = {"crypto", "forex"}  # sessions defined in UTC: 00:00 -> 24:00


def _seed(symbol: str) -> int:
    return int.from_bytes(hashlib.sha256(symbol.encode()).digest()[:8], "big")


def _trading_days(asset_class: str, end: date, exchange: str | None = None) -> list[date]:
    days = (EPOCH + timedelta(n) for n in range((end - EPOCH).days + 1))
    return [d for d in days if calendars.is_trading_day(d, exchange, asset_class)]


def _session_close_utc(d: date, instrument: dict) -> datetime:
    if instrument["asset_class"] in UTC_SESSION:
        return datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=timezone.utc)
    close = calendars.session_hours(instrument.get("exchange"))[1]
    return datetime.combine(d, close, tzinfo=ZoneInfo(instrument["timezone"])).astimezone(timezone.utc)


class MockMarketDataProvider:
    provider_id = "mock"

    def __init__(self, now=lambda: datetime.now(timezone.utc)):
        self._now = now  # injectable clock for tests

    def _series(self, instrument: dict) -> list[tuple[date, RawBar]]:
        """Completed daily sessions from EPOCH up to now."""
        params = instrument["meta"]["mock"]
        asset_class = instrument["asset_class"]
        now = self._now()
        days = [d for d in _trading_days(asset_class, now.date(), instrument.get("exchange"))
                if _session_close_utc(d, instrument) <= now]
        if not days:
            return []
        # One independent stream per quantity: value i depends only on (symbol, stream, i), so a past
        # bar never changes as more days are generated.
        seed = _seed(instrument["symbol"])
        z, gap, wick_hi, wick_lo, vol_noise = (
            np.random.default_rng([seed, k]).standard_normal(len(days)) for k in range(5))
        dt = 1 / (365 if asset_class == "crypto" else 252)
        vol, drift = params["vol"], params["drift"]

        closes = params["price"] * np.exp(np.cumsum((drift - 0.5 * vol**2) * dt + vol * np.sqrt(dt) * z))
        prev = np.concatenate([[params["price"]], closes[:-1]])
        opens = prev * np.exp(0.15 * vol * np.sqrt(dt) * gap)
        highs = np.maximum(opens, closes) * np.exp(0.5 * vol * np.sqrt(dt) * np.abs(wick_hi))
        lows = np.minimum(opens, closes) * np.exp(-0.5 * vol * np.sqrt(dt) * np.abs(wick_lo))
        volumes = 1e6 * np.exp(0.4 * vol_noise) * (1 + 5 * np.abs(z) * np.sqrt(dt))

        out = []
        for i, d in enumerate(days):
            if asset_class in UTC_SESSION:
                ts = datetime.combine(d, time(0, 0), tzinfo=timezone.utc)
            else:
                ts = datetime.combine(d, calendars.session_hours(instrument.get("exchange"))[0])  # naive, local
            out.append((d, RawBar(ts, round(opens[i], 6), round(highs[i], 6), round(lows[i], 6),
                                  round(closes[i], 6), round(float(volumes[i]), 0), round(closes[i], 6))))
        return out

    def get_ohlcv(self, instrument: dict, timeframe: str, start: date, end: date) -> list[RawBar]:
        if timeframe != "1d":
            raise ValueError("mock provider only serves daily bars")
        return [b for d, b in self._series(instrument) if start <= d <= end]

    def get_quote(self, instrument: dict) -> ProviderQuote:
        series = self._series(instrument)
        d, last = series[-1]
        prev_close = series[-2][1].close if len(series) > 1 else None
        return ProviderQuote(price=last.close, previous_close=prev_close,
                             market_timestamp=_session_close_utc(d, instrument),
                             currency=instrument["currency"], freshness_status="demo", volume=last.volume)
