"""Forecast horizon semantics (spec §8.1).

Trading horizons ("1d", "5d", "10d") count bars, i.e. trading sessions; for crypto every calendar day is a session.
Calendar horizons ("30d", "90d", "6m") end at the last bar on or before as_of + N calendar days.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from app.quantitative import calendars


@dataclass(frozen=True)
class Horizon:
    key: str
    kind: str  # "trading" | "calendar"
    n: int  # sessions for trading horizons, days for calendar horizons
    label: str

    def bars(self, asset_class: str) -> int:
        """Approximate number of daily bars spanned (used to scale volatility)."""
        if self.kind == "trading" or asset_class == "crypto":
            return self.n
        return max(1, round(self.n * 252 / 365))


HORIZONS: dict[str, Horizon] = {h.key: h for h in [
    Horizon("1d", "trading", 1, "1 trading session"),
    Horizon("5d", "trading", 5, "5 trading sessions"),
    Horizon("10d", "trading", 10, "10 trading sessions"),
    Horizon("30d", "calendar", 30, "30 calendar days"),
    Horizon("90d", "calendar", 90, "90 calendar days"),
    Horizon("6m", "calendar", 182, "6 months (182 calendar days)"),
]}


def target_indices(dates: np.ndarray, h: Horizon) -> np.ndarray:
    """For each bar i, the index of the bar that closes the horizon, or -1 if it is not observed yet.

    `dates` are the bars' session dates (numpy datetime64[D]), ascending.
    """
    n = len(dates)
    idx = np.arange(n)
    if h.kind == "trading":
        out = idx + h.n
        out[out >= n] = -1
        return out
    ends = dates + np.timedelta64(h.n, "D")
    out = np.searchsorted(dates, ends, side="right") - 1
    out[ends > dates[-1]] = -1  # horizon end not yet reached by the data
    return out


def target_date(as_of: date, h: Horizon, asset_class: str, exchange: str | None = None) -> date:
    """Calendar date on which the horizon ends (trading horizons skip weekends and exchange holidays)."""
    if h.kind == "calendar" or asset_class == "crypto":
        return as_of + timedelta(days=h.n)
    d, left = as_of, h.n
    while left:
        d += timedelta(days=1)
        if calendars.is_trading_day(d, exchange, asset_class):
            left -= 1
    return d
