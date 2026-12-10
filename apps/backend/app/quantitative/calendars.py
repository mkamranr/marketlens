"""Exchange trading calendars and regular session hours: weekends plus official exchange holidays.

Holiday calendars come from the `holidays` package:
- US listings (NYSE, Nasdaq, NYSE Arca, US indices) use NYSE. US futures venues (NYMEX, COMEX) close on nearly the
  same days and use it as an approximation.
- LSE, Xetra, Tokyo and Hong Kong use their own exchange calendars. Euronext uses the TARGET calendar
  (same closing days as Euronext's cash markets).
- ADX and DFM use UAE public holidays. Islamic holidays follow the lunar calendar and are estimates
  until announced.
FX and crypto have no exchange holidays. Unknown exchanges fall back to weekends only and US session hours.
Early closes (half days) and Tokyo's lunch break are not modelled.
"""

from dataclasses import dataclass
from datetime import date, time
from functools import lru_cache

import holidays


@dataclass(frozen=True)
class Exchange:
    calendar: str  # `holidays` financial-market code, or a country code when `country` is set
    open: time  # regular session, exchange-local time
    close: time
    country: bool = False


_US = Exchange("NYSE", time(9, 30), time(16, 0))
_UAE = Exchange("AE", time(10, 0), time(15, 0), country=True)
EXCHANGES = {
    "NYSE": _US, "NASDAQ": _US, "NYSE ARCA": _US, "NYSE AMERICAN": _US, "INDEX": _US, "NYMEX": _US, "COMEX": _US,
    "ADX": _UAE, "DFM": _UAE,
    "LSE": Exchange("XLON", time(8, 0), time(16, 30)),
    "XETRA": Exchange("XETR", time(9, 0), time(17, 30)),
    "EURONEXT": Exchange("TAR", time(9, 0), time(17, 30)),
    "TSE": Exchange("JPX", time(9, 0), time(15, 30)),
    "HKEX": Exchange("XHKG", time(9, 30), time(16, 0)),
}
DEFAULT_SESSION = (time(9, 30), time(16, 0))
NO_HOLIDAYS = {"crypto", "forex"}


def session_hours(exchange: str | None) -> tuple[time, time]:
    """Regular (open, close) in exchange-local time."""
    ex = EXCHANGES.get((exchange or "").upper())
    return (ex.open, ex.close) if ex else DEFAULT_SESSION


@lru_cache(maxsize=128)
def _holidays(calendar: str, country: bool, year: int) -> dict[date, str]:
    if country:
        return dict(holidays.country_holidays(calendar, years=year, language="en_US"))
    return dict(holidays.financial_holidays(calendar, years=year, language="en_US"))


def holiday_name(d: date, exchange: str | None, asset_class: str) -> str | None:
    if asset_class in NO_HOLIDAYS:
        return None
    ex = EXCHANGES.get((exchange or "").upper())
    return _holidays(ex.calendar, ex.country, d.year).get(d) if ex else None


def is_trading_day(d: date, exchange: str | None, asset_class: str) -> bool:
    if asset_class == "crypto":
        return True
    if d.weekday() >= 5:  # every supported exchange, including ADX and DFM since 2022, closes Saturday and Sunday
        return False
    return holiday_name(d, exchange, asset_class) is None


def trading_days_between(start: date, end: date, exchange: str | None, asset_class: str) -> int:
    """Trading days strictly after `start` and strictly before `end`."""
    n, d = 0, date.fromordinal(start.toordinal() + 1)
    while d < end:
        n += is_trading_day(d, exchange, asset_class)
        d = date.fromordinal(d.toordinal() + 1)
    return n
