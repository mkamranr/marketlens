from datetime import date, datetime, timezone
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
    assert calendars.is_trading_day(date(2026, 11, 26), "LSE", "equity")  # unknown exchange: weekends only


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
