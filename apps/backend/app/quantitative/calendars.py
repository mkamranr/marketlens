"""Exchange trading calendars: weekends plus official exchange holidays.

US listings (NYSE, Nasdaq, NYSE Arca, US indices) use the NYSE holiday calendar from the `holidays` package. US
futures venues (NYMEX, COMEX) close on nearly the same days and use it as an approximation. FX and crypto have no
exchange holidays. Unknown exchanges fall back to weekends only. Early closes (half days) are not modelled.
"""

from datetime import date
from functools import lru_cache

import holidays

CALENDAR_BY_EXCHANGE = {"NYSE": "NYSE", "NASDAQ": "NYSE", "NYSE ARCA": "NYSE", "NYSE AMERICAN": "NYSE",
                        "INDEX": "NYSE", "NYMEX": "NYSE", "COMEX": "NYSE"}
NO_HOLIDAYS = {"crypto", "forex"}


@lru_cache(maxsize=64)
def _holidays(calendar: str, year: int) -> dict[date, str]:
    return dict(holidays.financial_holidays(calendar, years=year))


def holiday_name(d: date, exchange: str | None, asset_class: str) -> str | None:
    if asset_class in NO_HOLIDAYS:
        return None
    calendar = CALENDAR_BY_EXCHANGE.get((exchange or "").upper())
    return _holidays(calendar, d.year).get(d) if calendar else None


def is_trading_day(d: date, exchange: str | None, asset_class: str) -> bool:
    if asset_class == "crypto":
        return True
    if d.weekday() >= 5:
        return False
    return holiday_name(d, exchange, asset_class) is None
