"""Real market-data adapters, budgets and source switching. All HTTP is served by httpx.MockTransport."""

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import delete, select

from app.models import DataProvider, MarketBar, ProviderCall
from app.providers import http as phttp
from app.providers.alphavantage import AlphaVantageProvider
from app.providers.marketstack import MarketstackProvider
from app.providers.massive import MassiveProvider
from app.providers.pyth import PythProvider, session_date

ADMIN = {"Authorization": "Bearer test-admin-token"}
EQUITY = {"symbol": "AAPL", "asset_class": "equity", "timezone": "America/New_York", "currency": "USD", "meta": {}}
SECRET = "sk-test-not-a-real-key-123"


@pytest.fixture
def transport(client, monkeypatch, db):
    """Route adapter HTTP to a handler; record requests; reset the call log between tests."""
    seen: list[httpx.Request] = []
    state = {"handler": lambda r: httpx.Response(500)}

    def handle(request):
        seen.append(request)
        return state["handler"](request)

    monkeypatch.setattr(phttp, "client_factory", lambda **kw: httpx.Client(transport=httpx.MockTransport(handle), **kw))
    db.execute(delete(ProviderCall))
    db.commit()
    state["seen"] = seen
    return state


def _weekdays(start: date, end: date):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def _massive_handler(request: httpx.Request) -> httpx.Response:
    *_, frm, to = request.url.path.split("/")
    rows = [{"t": int(datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc).timestamp() * 1000),
             "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i, "v": 1000, "vw": 100, "n": 5}
            for i, d in enumerate(_weekdays(date.fromisoformat(frm), date.fromisoformat(to)))]
    return httpx.Response(200, json={"status": "OK", "ticker": "AAPL", "results": rows, "resultsCount": len(rows)})


# ---------------------------------------------------------------- adapters

def test_massive_parses_paginates_and_keeps_key_out_of_urls(transport):
    calls = []

    def handler(request):
        calls.append(request)
        if "cursor" in str(request.url):
            return httpx.Response(200, json={"status": "OK", "results": [
                {"t": 1762750800000, "o": 3, "h": 4, "l": 2, "c": 3.5, "v": 10}]})  # 2025-11-10 ET
        return httpx.Response(200, json={"status": "OK", "next_url": "https://api.massive.com/v2/aggs/x?cursor=abc",
                                         "results": [{"t": 1762491600000, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10}]})
    transport["handler"] = handler
    bars = MassiveProvider("massive", {}, SECRET).get_ohlcv(EQUITY, "1d", date(2025, 11, 1), date(2025, 11, 12))
    assert [b.close for b in bars] == [1.5, 3.5]
    assert bars[0].timestamp.date() == date(2025, 11, 7) and bars[0].timestamp.hour == 9  # session open, ET
    assert all(r.headers["authorization"] == f"Bearer {SECRET}" and SECRET not in str(r.url) for r in calls)


def test_massive_errors(transport):
    p = MassiveProvider("massive", {}, SECRET)
    transport["handler"] = lambda r: httpx.Response(429)
    with pytest.raises(phttp.RateLimited):
        p.get_ohlcv(EQUITY, "1d", date(2025, 1, 1), date(2025, 1, 10))
    transport["handler"] = lambda r: httpx.Response(401, json={"status": "ERROR"})
    with pytest.raises(phttp.ProviderError) as e:
        p.get_ohlcv(EQUITY, "1d", date(2025, 1, 1), date(2025, 1, 10))
    assert not isinstance(e.value, phttp.RateLimited) and SECRET not in str(e.value)


def test_marketstack_pagination_and_usage_limit(transport):
    def handler(request):
        offset = int(request.url.params["offset"])
        d = ["2025-11-06", "2025-11-07"][offset]
        return httpx.Response(200, json={"pagination": {"limit": 1, "offset": offset, "count": 1, "total": 2},
                                         "data": [{"date": f"{d}T00:00:00+0000", "open": 1, "high": 2, "low": 0.5,
                                                   "close": 1.5, "volume": 7, "adj_close": 1.5, "symbol": "AAPL"}]})
    transport["handler"] = handler
    p = MarketstackProvider("marketstack", {}, SECRET)
    assert len(p.get_ohlcv(EQUITY, "1d", date(2025, 11, 1), date(2025, 11, 10))) == 2
    transport["handler"] = lambda r: httpx.Response(200, json={"error": {"code": "usage_limit_reached", "message": "x"}})
    with pytest.raises(phttp.RateLimited):
        p.get_ohlcv(EQUITY, "1d", date(2025, 11, 1), date(2025, 11, 10))


def test_alphavantage_fx_crypto_commodity_and_rate_note(transport):
    p = AlphaVantageProvider("alphavantage", {}, SECRET)
    fx = {"symbol": "EURUSD", "asset_class": "forex", "timezone": "UTC", "currency": "USD", "meta": {}}
    transport["handler"] = lambda r: httpx.Response(200, json={"Time Series FX (Daily)": {
        "2025-11-07": {"1. open": "1.1", "2. high": "1.2", "3. low": "1.0", "4. close": "1.15"}}})
    bars = p.get_ohlcv(fx, "1d", date(2025, 11, 1), date(2025, 11, 10))
    assert bars[0].close == 1.15 and bars[0].volume == 0 and bars[0].timestamp.hour == 0
    assert transport["seen"][-1].url.params["from_symbol"] == "EUR"

    btc = {"symbol": "BTC-USD", "asset_class": "crypto", "timezone": "UTC", "currency": "USD", "meta": {}}
    transport["handler"] = lambda r: httpx.Response(200, json={"Time Series (Digital Currency Daily)": {
        "2025-11-08": {"1a. open (USD)": "10", "2a. high (USD)": "12", "3a. low (USD)": "9", "4a. close (USD)": "11",
                       "5. volume": "3"}}})
    assert p.get_ohlcv(btc, "1d", date(2025, 11, 1), date(2025, 11, 10))[0].close == 11

    wti = {"symbol": "WTI", "asset_class": "commodity", "timezone": "America/New_York", "currency": "USD",
           "meta": {"symbols": {"alphavantage": {"function": "WTI"}}}}
    transport["handler"] = lambda r: httpx.Response(200, json={"name": "WTI", "data": [
        {"date": "2025-11-07", "value": "60.5"}, {"date": "2025-11-06", "value": "."}]})
    bars = p.get_ohlcv(wti, "1d", date(2025, 11, 1), date(2025, 11, 10))
    assert [(b.open, b.close) for b in bars] == [(60.5, 60.5)]
    assert transport["seen"][-1].url.params["interval"] == "daily"

    transport["handler"] = lambda r: httpx.Response(200, json={"Information": "Thank you for using Alpha Vantage! This is a premium endpoint."})
    with pytest.raises(phttp.ProviderError, match="FX_DAILY is a premium endpoint"):
        p.get_ohlcv(fx, "1d", date(2025, 11, 1), date(2025, 11, 10))
    transport["handler"] = lambda r: httpx.Response(200, json={"Information": "Our standard API rate limit is 25 requests per day."})
    with pytest.raises(phttp.RateLimited):
        p.get_ohlcv(fx, "1d", date(2025, 11, 1), date(2025, 11, 10))
    assert not p.supports({**EQUITY, "symbol": "XAUUSD", "asset_class": "commodity"})


def test_pyth_history_and_session_dates(transport):
    assert session_date(int(datetime(2025, 11, 7, 0, 0, tzinfo=timezone.utc).timestamp())) == date(2025, 11, 7)
    assert session_date(int(datetime(2025, 11, 6, 22, 0, tzinfo=timezone.utc).timestamp())) == date(2025, 11, 7)  # 17:00 NY
    t = int(datetime(2025, 11, 7, tzinfo=timezone.utc).timestamp())
    transport["handler"] = lambda r: httpx.Response(200, json={"s": "ok", "t": [t], "o": [1], "h": [2], "l": [0.5], "c": [1.5], "v": [0]})
    p = PythProvider("pyth", {}, SECRET)
    btc = {"symbol": "BTC-USD", "asset_class": "crypto", "timezone": "UTC", "currency": "USD", "meta": {}}
    bars = p.get_ohlcv(btc, "1d", date(2025, 11, 1), date(2025, 11, 10))
    req = transport["seen"][-1]
    assert bars[0].close == 1.5 and req.url.params["symbol"] == "Crypto.BTC/USD" and req.url.params["resolution"] == "D"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    assert p.supports({**btc, "symbol": "XAUUSD", "asset_class": "commodity", "meta": {"symbols": {"pyth": "Metal.XAU/USD"}}})
    assert not p.supports({**btc, "symbol": "SPX", "asset_class": "index"})


def test_non_us_listings_need_an_explicit_provider_ticker():
    shel = {"symbol": "SHEL", "asset_class": "equity", "timezone": "Europe/London", "currency": "GBX", "meta": {}}
    av = AlphaVantageProvider("alphavantage", {"limits": {}}, SECRET)
    ms = MarketstackProvider("marketstack", {"limits": {}}, SECRET)
    assert not av.supports(shel) and not ms.supports(shel)  # never guess a ticker on the wrong exchange
    mapped = {**shel, "meta": {"symbols": {"alphavantage": "SHEL.LON", "marketstack": "SHEL.XLON"}}}
    assert av.supports(mapped) and av._query(mapped)["symbol"] == "SHEL.LON" and ms.supports(mapped)
    assert av.supports(EQUITY) and ms.supports(EQUITY)
    assert not MassiveProvider("massive", {"limits": {}}, SECRET).supports(mapped)


def test_incomplete_session_is_dropped():
    rows = [(date(2026, 12, 7), {"open": 1, "high": 1, "low": 1, "close": 1}),
            (date(2026, 12, 8), {"open": 1, "high": 1, "low": 1, "close": 1})]
    now = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)  # 13:00 New York, session still open
    assert [b.timestamp.date() for b in phttp.completed_bars(rows, EQUITY, date(2026, 12, 1), date(2026, 12, 8), now)] \
        == [date(2026, 12, 7)]


def test_budget_blocks_after_limit(transport):
    for _ in range(2):
        phttp.acquire("budget-test", {"per_minute": 2}, "/x")
    with pytest.raises(phttp.RateLimited):
        phttp.acquire("budget-test", {"per_minute": 2}, "/x")
    with pytest.raises(phttp.RateLimited):
        phttp.acquire("budget-test", {"per_month": 2}, "/x")
    assert phttp.usage("budget-test")["per_month"] == 2


# ---------------------------------------------------------------- admin + switching

def _bars(db, iid):
    return db.scalars(select(MarketBar).where(MarketBar.instrument_id == iid).order_by(MarketBar.timestamp)).all()


def test_admin_key_routing_switch_and_fallback(client, transport, instrument_id, db):
    from app.services import market_data

    iid = instrument_id("MSFT")
    assert client.get(f"/api/v1/instruments/{iid}/quote").json()["freshness_status"] == "demo"
    assert {b.provider_id for b in _bars(db, iid)} == {"mock"}

    # Admin sets a key: write-only, encrypted, never echoed.
    assert client.patch("/api/v1/admin/data-providers/massive", json={"api_key": SECRET}).status_code == 403
    r = client.patch("/api/v1/admin/data-providers/massive", json={"api_key": SECRET, "enabled": True}, headers=ADMIN)
    assert r.status_code == 200 and SECRET not in r.text and r.json()["has_api_key"] is True
    assert SECRET not in (db.get(DataProvider, "massive").encrypted_api_key or "")
    assert SECRET not in client.get("/api/v1/admin/data-providers", headers=ADMIN).text
    assert client.get("/api/v1/admin/data-routing", headers=ADMIN).json()["serving"]["MSFT"] == ["massive"]

    # A rate-limited first download keeps the demo series (still labelled demo) instead of leaving no data.
    transport["handler"] = lambda request: httpx.Response(429)
    market_data._attempts.clear()
    assert client.get(f"/api/v1/instruments/{iid}/quote").json()["freshness_status"] == "demo"
    db.expire_all()
    assert _bars(db, iid) and {b.provider_id for b in _bars(db, iid)} == {"mock"}

    # Switching to a real provider purges synthetic bars and backfills real ones; the quote comes from bars.
    transport["handler"] = _massive_handler
    market_data._attempts.clear()
    q = client.get(f"/api/v1/instruments/{iid}/quote").json()
    db.expire_all()
    stored = _bars(db, iid)
    assert stored and {b.provider_id for b in stored} == {"massive"}
    assert q["provider_id"] == "massive" and q["freshness_status"] in ("ok", "stale") and q["price"] == stored[-1].close

    # Fallback: Marketstack is used when Massive errors, but not when Massive's budget is exhausted.
    client.patch("/api/v1/admin/data-providers/marketstack", json={"api_key": "ms-key", "enabled": True}, headers=ADMIN)
    db.execute(delete(MarketBar).where(MarketBar.instrument_id == iid, MarketBar.timestamp >= stored[-1].timestamp))
    db.commit()
    hosts = []

    def rate_limited(request):
        hosts.append(request.url.host)
        return httpx.Response(429)
    transport["handler"] = rate_limited
    inst = db.get(market_data.Instrument, iid)
    assert market_data.ensure_history(db, inst, force=True) == 0 and hosts == ["api.massive.com"]

    def massive_down(request):
        hosts.append(request.url.host)
        if request.url.host == "api.massive.com":
            return httpx.Response(503)
        d = stored[-1].timestamp.date()
        return httpx.Response(200, json={"pagination": {"total": 1}, "data": [
            {"date": f"{d}T00:00:00+0000", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1}]})
    transport["handler"] = massive_down
    hosts.clear()
    assert market_data.ensure_history(db, inst, force=True) == 1
    assert hosts == ["api.massive.com", "api.marketstack.com"]
    assert "HTTP 503" in client.get("/api/v1/admin/data-providers", headers=ADMIN).json()[1]["last_error"]

    # Routing validation and the connection test.
    assert client.patch("/api/v1/admin/data-routing", json={"routing": {"equity": ["nope"]}}, headers=ADMIN).status_code == 422
    transport["handler"] = _massive_handler
    t = client.post("/api/v1/admin/data-providers/massive/test", headers=ADMIN).json()
    assert t["ok"] is True

    # Turning real providers off switches back to demo data (purged again, never mixed).
    for pid in ("massive", "marketstack"):
        client.patch(f"/api/v1/admin/data-providers/{pid}", json={"enabled": False, "clear_api_key": True}, headers=ADMIN)
    assert client.get(f"/api/v1/instruments/{iid}/quote").json()["freshness_status"] == "demo"
    db.expire_all()
    assert {b.provider_id for b in _bars(db, iid)} == {"mock"}
