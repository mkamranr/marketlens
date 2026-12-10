from datetime import date, datetime, timezone

import pytest

from app.providers.base import RawBar
from app.providers.mock import MockMarketDataProvider
from app.services.market_data import freshness, market_status
from app.services.normalization import normalize_bars, to_utc

NY = "America/New_York"


def bar(ts, o=10, h=11, l=9, c=10.5, v=100):
    return RawBar(ts, o, h, l, c, v)


def test_naive_timestamps_use_exchange_timezone():
    assert to_utc(datetime(2026, 7, 1, 9, 30), NY) == datetime(2026, 7, 1, 13, 30, tzinfo=timezone.utc)  # EDT
    assert to_utc(datetime(2026, 1, 5, 9, 30), NY) == datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)  # EST
    assert to_utc("2026-01-05T09:30:00Z", NY) == datetime(2026, 1, 5, 9, 30, tzinfo=timezone.utc)


def test_normalize_sorts_dedupes_and_drops_invalid():
    raw = [
        bar(datetime(2026, 1, 6, 9, 30)),
        bar(datetime(2026, 1, 5, 9, 30), c=1.0, l=0.5),  # out of order
        bar(datetime(2026, 1, 6, 9, 30), c=10.9),  # duplicate (first kept)
        bar(datetime(2026, 1, 7, 9, 30), h=8),  # high below low/open -> invalid
        bar(datetime(2026, 1, 8, 9, 30), v=float("nan")),  # invalid
    ]
    report = normalize_bars(raw, NY)
    assert [b.timestamp.day for b in report.bars] == [5, 6]
    assert report.bars[1].close == 10.5
    assert (report.duplicates, report.out_of_order, report.invalid) == (1, 1, 2)
    assert all(b.timestamp.tzinfo == timezone.utc for b in report.bars)


def _inst(symbol="TEST", asset_class="equity", tz=NY):
    return {"symbol": symbol, "asset_class": asset_class, "timezone": tz, "currency": "USD",
            "meta": {"mock": {"price": 100, "drift": 0.1, "vol": 0.3}}}


def clock(*args):
    return lambda: datetime(*args, tzinfo=timezone.utc)


def test_mock_is_deterministic_and_past_bars_never_change():
    early = MockMarketDataProvider(now=clock(2025, 6, 2, 0, 0))
    later = MockMarketDataProvider(now=clock(2026, 6, 2, 0, 0))
    a = early.get_ohlcv(_inst(), "1d", date(2024, 1, 1), date(2024, 12, 31))
    b = later.get_ohlcv(_inst(), "1d", date(2024, 1, 1), date(2024, 12, 31))
    assert a == b and len(a) > 200


def test_mock_never_returns_unfinished_sessions():
    # Wed 2026-12-02 15:00 UTC = 10:00 New York: today's session is still open
    p = MockMarketDataProvider(now=clock(2026, 12, 2, 15, 0))
    bars = p.get_ohlcv(_inst(), "1d", date(2026, 11, 25), date(2026, 12, 31))
    assert bars[-1].timestamp == datetime(2026, 12, 1, 9, 30)
    q = p.get_quote(_inst())
    assert q.market_timestamp == datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
    assert q.previous_close == bars[-2].close and q.price == bars[-1].close
    assert q.freshness_status == "demo"


def test_mock_calendar_weekdays_vs_crypto():
    p = MockMarketDataProvider(now=clock(2026, 12, 8, 0, 0))
    eq = p.get_ohlcv(_inst(), "1d", date(2026, 11, 30), date(2026, 12, 6))
    cr = p.get_ohlcv(_inst("C", "crypto", "UTC"), "1d", date(2026, 11, 30), date(2026, 12, 6))
    assert len(eq) == 5 and len(cr) == 7
    assert all(b.timestamp.tzinfo is not None for b in cr)


def test_mock_rejects_unsupported_timeframe():
    with pytest.raises(ValueError):
        MockMarketDataProvider().get_ohlcv(_inst(), "1h", date(2026, 1, 1), date(2026, 1, 2))


def test_market_status():
    tue_1000_ny = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    sat = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
    assert market_status("equity", NY, tue_1000_ny) == "open"
    assert market_status("equity", NY, datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)) == "closed"
    assert market_status("equity", NY, sat) == "closed"
    assert market_status("crypto", "UTC", sat) == "open"
    assert market_status("forex", "UTC", sat) == "closed"


def test_freshness():
    now = datetime(2026, 12, 7, tzinfo=timezone.utc)
    assert freshness("mock", now, now) == "demo"
    assert freshness("real", None, now) == "unavailable"
    assert freshness("real", datetime(2026, 12, 1, tzinfo=timezone.utc), now) == "stale"
    assert freshness("real", datetime(2026, 12, 6, tzinfo=timezone.utc), now) == "ok"


def test_mock_follows_exchange_calendar_and_session_hours():
    hk = {**_inst("0700", tz="Asia/Hong_Kong"), "exchange": "HKEX", "currency": "HKD"}
    p = MockMarketDataProvider(now=clock(2026, 2, 21, 0, 0))
    days = [b.timestamp.date() for b in p.get_ohlcv(hk, "1d", date(2026, 2, 16), date(2026, 2, 20))]
    assert days == [date(2026, 2, 16), date(2026, 2, 20)]  # Chinese New Year 17-19 Feb closed
    assert p.get_ohlcv(hk, "1d", date(2026, 2, 20), date(2026, 2, 20))[0].timestamp == datetime(2026, 2, 20, 9, 30)
    tokyo = {**_inst("7203", tz="Asia/Tokyo"), "exchange": "TSE", "currency": "JPY"}
    q = MockMarketDataProvider(now=clock(2026, 12, 9, 7, 0)).get_quote(tokyo)  # 16:00 Tokyo, after the close
    assert q.market_timestamp == datetime(2026, 12, 9, 6, 30, tzinfo=timezone.utc)  # 15:30 JST
