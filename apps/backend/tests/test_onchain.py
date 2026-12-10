import time

import httpx
import pytest
from sqlalchemy import delete

from app.models import ReferenceSnapshot
from app.providers import http as phttp
from app.services import onchain

DAY = 86400
NOW = int(time.time()) // DAY * DAY


def _series(start, end, key_t, key_v, days=60):
    return [{key_t: NOW - (days - i) * DAY, key_v: start + (end - start) * i / days} for i in range(days + 1)]


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.endswith("/v1/mining/hashrate/3m"):
        return httpx.Response(200, json={"hashrates": _series(800e18, 1000e18, "timestamp", "avgHashrate")})
    if url.endswith("/v1/difficulty-adjustment"):
        return httpx.Response(200, json={"difficultyChange": -2.5, "remainingBlocks": 300})
    if url.endswith("/v1/fees/recommended"):
        return httpx.Response(200, json={"fastestFee": 9, "halfHourFee": 6, "hourFee": 3})
    if url.endswith("/api/mempool"):
        return httpx.Response(200, json={"count": 12345, "vsize": 4_500_000})
    if "/v2/historicalChainTvl/" in url:
        return httpx.Response(200, json=_series(60e9, 50e9, "date", "tvl"))
    if "/overview/dexs/" in url:
        return httpx.Response(200, json={"total30d": 30e9, "total60dto30d": 25e9, "totalDataChart": [[NOW - DAY, 1e9]]})
    return httpx.Response(503)  # stablecoins endpoint down


@pytest.fixture
def chain(client, db, monkeypatch):
    seen = []

    def handle(request):
        seen.append(str(request.url))
        return _handler(request)

    monkeypatch.setattr(phttp, "client_factory", lambda **kw: httpx.Client(transport=httpx.MockTransport(handle), **kw))
    db.execute(delete(ReferenceSnapshot).where(ReferenceSnapshot.kind == "onchain"))
    db.commit()
    yield seen
    db.execute(delete(ReferenceSnapshot).where(ReferenceSnapshot.kind == "onchain"))
    db.commit()


def test_change_30d_uses_last_value_at_least_30_days_earlier():
    pts = [(0, 100.0), (10 * DAY, 105.0), (29 * DAY, 108.0), (40 * DAY, 120.0)]
    value, change, ts = onchain.change_30d(pts)
    assert value == 120.0 and ts == 40 * DAY and change == pytest.approx(120 / 105 - 1)
    assert onchain.change_30d([(0, 1.0), (5 * DAY, 2.0)])[1] is None  # no point 30 days back


def test_bitcoin_metrics_are_computed_cached_and_sourced(chain, db):
    data = onchain.metrics(db, "BTC-USD")
    by_id = {m["id"]: m for m in data["metrics"]}
    assert data["available"] and data["chain"] == "Bitcoin" and not data["missing"]
    hr = by_id["hashrate"]
    assert hr["value"] == pytest.approx(1000) and hr["change_30d"] == pytest.approx(1000 / 900 - 1)
    assert hr["stance"] == "bullish" and hr["source_id"].startswith("mempool:hashrate:Bitcoin:")
    assert by_id["difficulty_adjustment"]["value"] == -0.025 and by_id["fee_half_hour"]["value"] == 6
    assert by_id["mempool_vsize"]["stance"] == "neutral"
    calls = len(chain)
    assert onchain.metrics(db, "BTC-USD")["metrics"][0]["status"] == "cached" and len(chain) == calls


def test_unreachable_source_only_removes_that_metric(chain, db):
    data = onchain.metrics(db, "ETH-USD")
    ids = {m["id"] for m in data["metrics"]}
    assert data["available"] and ids == {"defi_tvl", "dex_volume_30d"}
    assert len(data["missing"]) == 1 and data["missing"][0].startswith("stablecoins unavailable")
    tvl = next(m for m in data["metrics"] if m["id"] == "defi_tvl")
    assert tvl["change_30d"] == pytest.approx(50 / 55 - 1) and tvl["stance"] == "neutral"  # -9.1%, under 10%
    assert onchain.metrics(db, "XAUUSD")["available"] is False


def test_research_run_reports_onchain_for_crypto_only(chain, client, instrument_id):
    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("BTC-USD"),
                                                   "horizons": ["5d"]}).json()["id"]
    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["onchain"]["status"] == "completed" and report["onchain"]["chain"] == "Bitcoin"
    assert any(f["source"] == "onchain" for f in report["findings"]) and report["validation"]["passed"]
    spy = client.post("/api/v1/research", json={"instrument_id": instrument_id("SPY"), "horizons": ["5d"]}).json()["id"]
    assert client.get(f"/api/v1/research/{spy}/report").json()["agents"]["onchain_analysis"] == "skipped"


def test_onchain_offline_is_skipped_with_reason(client, instrument_id):
    """With no network (the test default) the step is skipped with the reason, never shown as completed."""
    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("SOL-USD"),
                                                   "horizons": ["5d"]}).json()["id"]
    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["agents"]["onchain_analysis"] == "skipped"
    assert any("no on-chain source could be reached" in m for m in report["missing_data"])
