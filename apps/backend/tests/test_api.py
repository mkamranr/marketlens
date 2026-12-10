import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect


def test_health(client):
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["database"] is True
    assert body["cache"]["backend"] == "memory"


def test_request_id_header(client):
    r = client.get("/api/v1/health", headers={"x-request-id": "abc"})
    assert r.headers["x-request-id"] == "abc"


def test_search_ranks_exact_symbol_first(client):
    res = client.get("/api/v1/instruments/search", params={"q": "nvda"}).json()
    assert res[0]["symbol"] == "NVDA"
    by_name = client.get("/api/v1/instruments/search", params={"q": "bitcoin"}).json()
    assert [i["symbol"] for i in by_name] == ["BTC-USD"]


def test_search_filters_and_validates(client):
    res = client.get("/api/v1/instruments/search", params={"asset_class": "crypto"}).json()
    assert {i["asset_class"] for i in res} == {"crypto"} and len(res) == 3
    assert client.get("/api/v1/instruments/search", params={"asset_class": "stocks"}).status_code == 422
    assert client.get("/api/v1/instruments/search", params={"q": "zzzz"}).json() == []


def test_unknown_instrument_404(client):
    for path in ("", "/quote", "/history", "/technicals"):
        assert client.get(f"/api/v1/instruments/nope{path}").status_code == 404


def test_history_daily_is_utc_ordered_and_demo_labelled(client, instrument_id):
    iid = instrument_id("AAPL")
    body = client.get(f"/api/v1/instruments/{iid}/history").json()
    assert body["provider_id"] == "mock" and body["freshness_status"] == "demo"
    times = [datetime.fromisoformat(b["time"].replace("Z", "+00:00")) for b in body["bars"]]
    assert times == sorted(times) and len(set(times)) == len(times)
    assert times[-1] <= datetime.now(timezone.utc)
    assert all(t.weekday() < 5 for t in times)


def test_history_range_and_resampling(client, instrument_id):
    iid = instrument_id("AAPL")
    start = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    daily = client.get(f"/api/v1/instruments/{iid}/history", params={"start": start}).json()["bars"]
    weekly = client.get(f"/api/v1/instruments/{iid}/history", params={"start": start, "timeframe": "1w"}).json()["bars"]
    assert 35 <= len(daily) <= 45
    assert 8 <= len(weekly) <= 10
    assert weekly[-1]["volume"] <= sum(b["volume"] for b in daily)
    assert max(b["high"] for b in weekly) == max(b["high"] for b in daily)


def test_history_rejects_naive_or_inverted_range(client, instrument_id):
    iid = instrument_id("AAPL")
    url = f"/api/v1/instruments/{iid}/history"
    assert client.get(url, params={"start": "2026-01-01T00:00:00"}).status_code == 422
    assert client.get(url, params={"start": "2026-02-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}).status_code == 422
    assert client.get(url, params={"timeframe": "5m"}).status_code == 422


def test_quote(client, instrument_id):
    q = client.get(f"/api/v1/instruments/{instrument_id('BTC-USD')}/quote").json()
    assert q["freshness_status"] == "demo" and q["market_status"] == "open"
    assert q["change"] == pytest.approx(q["price"] - q["previous_close"])


def test_technicals(client, instrument_id):
    t = client.get(f"/api/v1/instruments/{instrument_id('MSFT')}/technicals").json()
    assert t["trend"] in {"strong_uptrend", "uptrend", "strong_downtrend", "downtrend", "mixed", "range_bound"}
    assert 0 <= t["latest"]["rsi14"] <= 100
    assert t["series"][0]["sma20"] is None and t["series"][-1]["sma200"] is not None
    assert t["latest"]["sma20"] == t["series"][-1]["sma20"]
    assert t["freshness_status"] == "demo"


def test_snapshot_and_data_status(client):
    items = client.get("/api/v1/market/snapshot", params={"asset_class": ["crypto"]}).json()
    assert len(items) == 3 and all(len(i["sparkline"]) == 30 for i in items)
    status = client.get("/api/v1/system/data-status").json()
    assert status["demo_mode"] is True and {"SPY", "BTC-USD"} <= set(status["demo_instruments"])
    assert "SPX" not in status["demo_instruments"]  # inactive indices are not served or listed
    mock = next(p for p in status["providers"] if p["id"] == "mock")
    assert mock["bar_count"] > 0
    assert {p["id"] for p in status["providers"]} >= {"massive", "marketstack", "pyth", "alphavantage"}


def test_alembic_migration_creates_schema(tmp_path):
    url = f"sqlite:///{tmp_path / 'mig.db'}"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                   env={**os.environ, "DATABASE_URL": url})
    tables = set(inspect(create_engine(url)).get_table_names())
    assert {"instruments", "market_bars", "market_quotes", "data_providers", "llm_providers", "news_articles",
            "research_runs", "agent_runs", "evidence_items", "audit_logs"} <= tables


def test_seed_keeps_inactive_instruments_inactive(client, db):
    from sqlalchemy import select

    from app.models import Instrument
    from app.scripts.seed import seed

    seed(db, backfill=False)  # re-seeding must not re-activate instruments marked `active: false`
    spx = db.scalar(select(Instrument).where(Instrument.symbol == "SPX"))
    assert spx is not None and spx.active is False
    assert client.get("/api/v1/instruments/search", params={"q": "SPX"}).json() == []
    assert not any(i["instrument"]["symbol"] == "SPX" for i in client.get("/api/v1/market/snapshot").json())
