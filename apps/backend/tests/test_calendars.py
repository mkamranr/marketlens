from datetime import date, datetime, time, timezone
from types import SimpleNamespace

from app.quantitative import calendars
from app.quantitative.horizons import Horizon, target_date
from app.services.market_data import last_completed_session, market_status


def _inst(asset_class="equity", exchange="NASDAQ", tz="America/New_York"):
    return SimpleNamespace(asset_class=asset_class, exchange=exchange, timezone=tz, symbol="X", provider_symbol=None,
                           currency="USD", meta={}, metadata_json={}, id="x")


def test_exchange_holidays():
    assert calendars.holiday_name(date(2026, 11, 26), "NASDAQ", "equity") == "Thanksgiving Day"
    assert not calendars.is_trading_day(date(2026, 4, 3), "NYSE Arca", "etf")  # Good Friday
    assert not calendars.is_trading_day(date(2026, 7, 3), "INDEX", "index")  # Independence Day observed
    assert calendars.is_trading_day(date(2026, 11, 27), "NYSE", "equity")  # day after Thanksgiving (early close)
    assert calendars.is_trading_day(date(2026, 11, 26), "CRYPTO", "crypto")
    assert calendars.is_trading_day(date(2026, 11, 26), "FX", "forex")  # no FX exchange holidays
    assert not calendars.is_trading_day(date(2026, 11, 28), "FX", "forex")  # Saturday
    assert calendars.is_trading_day(date(2026, 11, 26), "LSE", "equity")  # US holiday, London open
    assert calendars.is_trading_day(date(2026, 12, 25), "NOWHERE", "equity")  # unknown exchange: weekends only


def test_international_exchange_holidays():
    assert calendars.holiday_name(date(2026, 12, 28), "LSE", "equity") == "Boxing Day (observed)"
    assert not calendars.is_trading_day(date(2026, 5, 1), "XETRA", "equity")  # Labour Day
    assert not calendars.is_trading_day(date(2026, 4, 6), "EURONEXT", "equity")  # Easter Monday (TARGET)
    assert not calendars.is_trading_day(date(2026, 1, 2), "TSE", "equity")  # New Year closure
    assert calendars.holiday_name(date(2026, 2, 17), "HKEX", "equity") == "Chinese New Year"
    assert calendars.holiday_name(date(2026, 12, 2), "DFM", "equity") == "National Day"
    assert "Eid al-Fitr" in calendars.holiday_name(date(2026, 3, 20), "ADX", "equity")
    assert not calendars.is_trading_day(date(2026, 3, 21), "ADX", "equity")  # Saturday: UAE weekend is Sat-Sun


def test_international_session_hours():
    assert calendars.session_hours("lse") == (time(8, 0), time(16, 30))
    london_0830 = datetime(2026, 12, 9, 8, 30, tzinfo=timezone.utc)  # GMT in winter
    assert market_status("equity", "Europe/London", london_0830, "LSE") == "open"
    assert market_status("equity", "America/New_York", london_0830, "NYSE") == "closed"
    tokyo_1000 = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc)
    assert market_status("equity", "Asia/Tokyo", tokyo_1000, "TSE") == "open"
    assert market_status("equity", "Asia/Dubai", datetime(2026, 12, 9, 11, 30, tzinfo=timezone.utc), "DFM") == "closed"


def test_freshness_ignores_exchange_holidays():
    from app.services.market_data import freshness

    eid = _inst(exchange="ADX", tz="Asia/Dubai")
    last_close = datetime(2026, 3, 19, 11, 0, tzinfo=timezone.utc)  # Thu before Eid
    tuesday = datetime(2026, 3, 24, 6, 0, tzinfo=timezone.utc)  # 5 days later, one session (Mon) missed
    assert freshness("alphavantage", last_close, tuesday, inst=eid) == "ok"
    assert freshness("alphavantage", last_close, tuesday) == "stale"  # without the calendar: plain 4-day rule
    us = _inst()
    assert freshness("massive", datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc),
                     datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc), inst=us) == "stale"


def test_market_status_closed_on_holiday():
    good_friday_noon = datetime(2026, 4, 3, 16, 0, tzinfo=timezone.utc)  # 12:00 New York
    assert market_status("equity", "America/New_York", good_friday_noon, "NYSE") == "closed"
    assert market_status("equity", "America/New_York", datetime(2026, 4, 2, 16, 0, tzinfo=timezone.utc), "NYSE") == "open"
    assert market_status("crypto", "UTC", good_friday_noon, "CRYPTO") == "open"


def test_last_completed_session_skips_holidays(monkeypatch):
    from app.services import market_data

    monkeypatch.setattr(market_data, "_as_provider_dict", lambda inst: {"asset_class": inst.asset_class,
                                                                        "timezone": inst.timezone})
    evening_thanksgiving = datetime(2026, 11, 26, 23, 0, tzinfo=timezone.utc)
    assert last_completed_session(_inst(), evening_thanksgiving) == date(2026, 11, 25)
    monday_after_july4 = datetime(2026, 7, 6, 12, 0, tzinfo=timezone.utc)  # before Monday's close
    assert last_completed_session(_inst(), monday_after_july4) == date(2026, 7, 2)  # Fri 3 Jul is a holiday


def test_trading_horizon_target_skips_holidays():
    h = Horizon(key="5d", label="5 trading days", kind="trading", n=5)
    # Wed 1 Jul 2026 + 5 trading days: Thu 2, (Fri 3 holiday), Mon 6, Tue 7, Wed 8, Thu 9
    assert target_date(date(2026, 7, 1), h, "equity", "NYSE") == date(2026, 7, 9)
    assert target_date(date(2026, 7, 1), h, "forex", "FX") == date(2026, 7, 8)
