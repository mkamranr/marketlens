"""Phase 4: analytics, outlook rules, reference data, the new agents and the full research graph."""

from datetime import datetime, timedelta, timezone

import httpx
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import delete, select

from app.agents import context as context_agent
from app.agents import fundamental as fundamental_agent
from app.agents import review as review_agent
from app.agents.schemas import ContextAssessment, ContrarianReview, FundamentalAssessment
from app.llm.gateway import ROUTING_KEY, get_routing
from app.models import Instrument, ReferenceSnapshot, SystemSetting
from app.providers import http as phttp
from app.providers.alphavantage import AlphaVantageProvider
from app.quantitative import analysis, outlook
from app.quantitative.horizons import HORIZONS
from app.services import reference_data
from app.services.llm_config import seed_llm
from tests.test_agents import FakeGateway

ADMIN = {"Authorization": "Bearer test-admin-token"}


def _bars(closes, start="2020-01-01", volume=1e6) -> pd.DataFrame:
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({"time": pd.date_range(start, periods=len(c), freq="B", tz="UTC"), "open": c,
                         "high": c * 1.01, "low": c * 0.99, "close": c, "volume": volume})


def _gbm(n=900, seed=1, drift=0.0003, vol=0.015):
    r = np.random.default_rng(seed).normal(drift, vol, n)
    return 100 * np.exp(np.cumsum(r))


# ---------------------------------------------------------------- analytics

def test_analogues_use_only_known_outcomes():
    bars = _bars(_gbm())
    a = analysis.analogues(bars, HORIZONS["30d"], "equity")
    assert a["available"] and a["analogues"]["n"] > 0 and a["all_windows"]["n"] >= a["analogues"]["n"]
    last = bars["time"].iloc[-1].date()
    # The latest analogue start must be at least 30 calendar days before the last bar (its outcome is known).
    assert datetime.fromisoformat(a["period"][1]).date() <= last - timedelta(days=30)
    assert a["sufficient"] == (a["analogues"]["n"] >= analysis.MIN_ANALOGUES)
    assert not analysis.analogues(_bars(_gbm(300)), HORIZONS["5d"], "equity")["available"]


def test_risk_metrics_and_flags():
    closes = np.r_[np.linspace(100, 200, 300), np.linspace(200, 120, 60)]  # 40% fall from the high
    m = analysis.risk_metrics(_bars(closes), "equity")
    assert m["current_drawdown_from_1y_high"] == pytest.approx(-0.4)
    assert m["drawdown_1y"]["max_drawdown"] == pytest.approx(-0.4)
    flags = {f["flag"] for f in analysis.risk_flags(m, "equity")}
    assert "deep_drawdown" in flags and "low_liquidity" not in flags
    thin = analysis.risk_metrics(_bars(closes, volume=100), "equity")
    assert "low_liquidity" in {f["flag"] for f in analysis.risk_flags(thin, "equity")}
    assert "low_liquidity" not in {f["flag"] for f in analysis.risk_flags(thin, "crypto")}


def test_correlation_and_zones():
    a = _bars(_gbm(400, seed=2))
    same = analysis.correlation(a, a)
    assert same["correlation"] == pytest.approx(1) and same["beta"] == pytest.approx(1) and same["sessions"] == 252
    assert analysis.correlation(a.tail(40), a) is None
    price = float(a["close"].iloc[-1])
    fc = {"horizon": "30d", "lower_interval": -0.1, "upper_interval": 0.12, "as_of": "2021-07-01",
          "model_id": "random_walk@1", "calibration_status": "baseline"}
    zones = {z["kind"]: z for z in analysis.zones(a, fc)}
    assert zones["forecast_range_30d"]["low"] == pytest.approx(price * 0.9)
    for kind, z in zones.items():
        assert z["methodology"] and z["invalidation"] and z["uncertainty"] and z["low"] < z["high"]
        if kind == "support":
            assert z["high"] < price + 1e-9 or z["low"] < price
        if kind == "resistance":
            assert z["low"] > price - 1e-9 or z["high"] > price


# ---------------------------------------------------------------- outlook rules

VALIDATED_UP = {"calibration_status": "validated", "probability_positive": 0.62, "model_id": "ridge_features@1"}
GOOD_NEWS = [{"relevant": True, "confirmed_fact": True, "materiality": "high", "impact": "positive"}]
STRONG_ANALOGUE = {"available": True, "sufficient": True, "pct_positive_diff": 0.15, "analogues": {"n": 30}}


def _eval(**kw):
    args = dict(horizon="30d", trend="strong_uptrend", forecast=VALIDATED_UP, analogue=STRONG_ANALOGUE,
                news_items=GOOD_NEWS, risk_flags=[], freshness="fresh", validation_passed=True)
    return outlook.evaluate(**{**args, **kw})


def test_outlook_strong_bullish_with_high_quality():
    o = _eval()
    assert o["label"] == "strong_bullish" and o["score_total"] == 6 and o["evidence_quality"]["level"] == "high"
    assert o["withheld_reason"] is None and not o["conflicting_evidence"]


def test_outlook_conflict_moves_toward_neutral():
    bad_news = [{**GOOD_NEWS[0], "impact": "negative"}] * 2
    flags = [{"flag": "deep_drawdown", "detail": "price is more than 25% below its 1-year high"}]
    o = _eval(trend="uptrend", analogue=None, news_items=bad_news, risk_flags=flags)  # +1 +2 -2 -1 = 0
    assert o["conflicting_evidence"] and o["rule_label"] == "neutral"
    o = _eval(news_items=bad_news, analogue=None)  # +2 +2 -2 = 2 -> bullish, conflict -> neutral
    assert o["score_total"] == 2 and o["conflicting_evidence"] and o["label"] == "neutral"


def test_outlook_withheld_or_unscored_when_evidence_is_weak():
    o = _eval(freshness="demo")
    assert o["label"] == "insufficient_evidence" and o["rule_label"] == "strong_bullish"
    assert "synthetic" in o["withheld_reason"]
    assert _eval(validation_passed=False)["label"] == "insufficient_evidence"
    baseline = _eval(forecast={**VALIDATED_UP, "calibration_status": "baseline"})
    comp = next(c for c in baseline["components"] if c["component"] == "forecast")
    assert not comp["available"] and baseline["evidence_quality"]["level"] == "medium"
    thin = _eval(forecast=None, analogue=None, news_items=[])
    assert thin["label"] == "insufficient_evidence" and "fewer than 2" in thin["withheld_reason"]


# ---------------------------------------------------------------- reference data

OVERVIEW = {"Symbol": "AAPL", "LatestQuarter": "2026-09-30", "Sector": "TECHNOLOGY", "PERatio": "35.2",
            "ProfitMargin": "0.24", "QuarterlyRevenueGrowthYOY": "0.061", "DividendYield": "None", "Beta": "1.1"}


@pytest.fixture
def av(client, db, monkeypatch):
    """Alpha Vantage served by MockTransport; reference snapshots cleared before and after."""
    state = {"handler": lambda r: httpx.Response(500), "seen": []}

    def handle(request):
        state["seen"].append(request)
        return state["handler"](request)

    monkeypatch.setattr(phttp, "client_factory", lambda **kw: httpx.Client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(reference_data.registry, "build",
                        lambda db, pid: AlphaVantageProvider("alphavantage", {"limits": {}}, "sk-test-key"))
    db.execute(delete(ReferenceSnapshot))
    db.commit()
    yield state
    db.execute(delete(ReferenceSnapshot))
    db.commit()


def _inst(db, symbol):
    return db.scalar(select(Instrument).where(Instrument.symbol == symbol))


def test_fundamentals_fetch_cache_and_stale_fallback(av, db):
    av["handler"] = lambda r: httpx.Response(200, json=OVERVIEW)
    f = reference_data.fundamentals(db, _inst(db, "AAPL"))
    assert f["available"] and f["status"] == "fresh" and av["seen"][-1].url.params["function"] == "OVERVIEW"
    assert f["metrics"] == {"pe_ratio": 35.2, "profit_margin": 0.24, "revenue_growth_yoy": 0.061, "beta": 1.1}
    assert f["source_id"] == "alphavantage:overview:AAPL:2026-09-30"
    assert reference_data.fundamentals(db, _inst(db, "AAPL"))["status"] == "cached" and len(av["seen"]) == 1

    row = db.scalar(select(ReferenceSnapshot).where(ReferenceSnapshot.key == "AAPL"))
    row.fetched_at = datetime.now(timezone.utc) - timedelta(days=30)
    db.commit()
    av["handler"] = lambda r: httpx.Response(200, json={"Information": "rate limit reached"})
    stale = reference_data.fundamentals(db, _inst(db, "AAPL"))
    assert stale["available"] and stale["status"] == "stale_cache"
    assert reference_data.fundamentals(db, _inst(db, "BTC-USD")) == {
        "available": False, "reason": "company fundamentals do not apply to crypto instruments"}


def test_macro_summaries(av, db):
    monthly = [{"date": (datetime(2026, 11, 1) - pd.DateOffset(months=i)).date().isoformat(), "value": str(v)}
               for i, v in enumerate([110 - i * 0.25 for i in range(30)])]

    def handle(r):
        return httpx.Response(200, json={"data": monthly if r.url.params["function"] == "CPI"
                                         else [{"date": "2026-11-01", "value": "4.1"}, {"date": "2026-10-01", "value": "."}]})

    av["handler"] = handle
    m = reference_data.macro(db)
    cpi = next(s for s in m["series"] if s["id"] == "cpi")
    assert cpi["unit"] == "%" and cpi["value"] == pytest.approx(round((110 / 107 - 1) * 100, 2))
    ff = next(s for s in m["series"] if s["id"] == "fed_funds")
    assert ff["value"] == 4.1 and ff["twelve_months_earlier"] is None and ff["source_id"].startswith("alphavantage:macro:")
    assert m["available"] and not m["missing"]


# ---------------------------------------------------------------- agents

def _snapshot(db, kind, key, payload):
    db.merge(ReferenceSnapshot(kind=kind, key=key, provider_id="alphavantage", payload=payload,
                               fetched_at=datetime.now(timezone.utc)))
    db.commit()


def test_fundamental_agent_checks_values(av, db):
    _snapshot(db, "overview", "AAPL", OVERVIEW)
    out = fundamental_agent.run(db, FakeGateway(FundamentalAssessment(
        summary="Margins are strong.", valuation_context="High multiple.", observations=[
            {"metric": "profit_margin", "value": 0.24, "assessment": "supportive", "interpretation": "Wide margins."},
            {"metric": "pe_ratio", "value": 20, "assessment": "neutral", "interpretation": "Wrong value."},
            {"metric": "free_cash_flow", "value": 5, "assessment": "supportive", "interpretation": "Invented."}])),
        _inst(db, "AAPL"))
    a = out.output["assessment"]
    assert [o["metric"] for o in a["observations"]] == ["profit_margin"]
    assert len(a["rejected_observations"]) == 2 and out.warnings
    assert out.evidence[0]["source_id"] == "alphavantage:overview:AAPL:2026-09-30"
    skipped = fundamental_agent.run(db, FakeGateway(error="unused"), _inst(db, "ETH-USD"))
    assert skipped.skipped and "crypto" in skipped.skipped


def test_context_agent_requires_valid_evidence(av, db):
    _snapshot(db, "macro", "fed_funds", {"data": [{"date": "2026-11-01", "value": "4.1"}]})

    def output(facts):
        art = facts["articles"][0] if facts["articles"] else None
        factors = [{"factor": "Rates", "category": "macro", "direction": "adverse", "mechanism": "Higher discount rate.",
                    "evidence": [{"kind": "data", "ref": "fed_funds"}]},
                   {"factor": "Invented", "category": "macro", "direction": "adverse", "mechanism": "x",
                    "evidence": [{"kind": "data", "ref": "gdp"}]}]
        if art:
            factors.append({"factor": "Fake quote", "category": "geopolitical", "direction": "adverse", "mechanism": "x",
                            "evidence": [{"kind": "article", "ref": art["id"], "excerpt": "words never written there"}]})
        return ContextAssessment(summary="Rates are 4.1%.", factors=factors)

    out = context_agent.run(db, FakeGateway(output), _inst(db, "NVDA"), "macro")
    a = out.output["assessment"]
    assert [f["factor"] for f in a["factors"]] == ["Rates"] and len(a["removed_factors"]) >= 1
    assert a["unverified_numbers"] == [] and out.evidence[0]["source_type"] == "macro_data"
    missing = out.output["macro"]["missing"]  # the other three series are not cached: one line per reason
    assert len(missing) == 1 and missing[0].startswith("10-year Treasury yield, US CPI")


def test_contrarian_rejects_unknown_findings(db):
    findings = [{"id": "F1", "source": "technical", "stance": "bullish", "statement": "Uptrend."},
                {"id": "F2", "source": "risk", "stance": "bearish", "statement": "High volatility."}]
    review = ContrarianReview(summary="s", challenges=[
        {"target_finding_id": "F1", "counter_argument": "Volatile.", "evidence_finding_ids": ["F2"],
         "what_would_change_view": "Calmer markets."},
        {"target_finding_id": "F1", "counter_argument": "Made up.", "evidence_finding_ids": ["F9"],
         "what_would_change_view": "n/a"},
        {"target_finding_id": "F1", "counter_argument": "Circular.", "evidence_finding_ids": ["F1"],
         "what_would_change_view": "n/a"}], possibly_priced_in=["F1", "F7"])
    out = review_agent.contrarian(db, FakeGateway(review), {"symbol": "X"}, findings,
                                  [{"horizon": "5d", "label_text": "Bullish outlook", "score_total": 2,
                                    "conflicting_evidence": False}], "bullish")
    r = out.output["review"]
    assert len(r["challenges"]) == 1 and len(r["removed_challenges"]) == 2 and r["possibly_priced_in"] == ["F1"]


def test_seed_fills_missing_routing_tasks(db):
    routing = get_routing(db)
    db.merge(SystemSetting(key=ROUTING_KEY, value_json={k: v for k, v in routing.items() if k != "synthesis"}))
    db.commit()
    seed_llm(db)
    assert get_routing(db)["synthesis"]["provider"] == "mock"
    assert get_routing(db)["technical_explanation"] == routing["technical_explanation"]  # untouched


# ---------------------------------------------------------------- graph

def test_quick_mode_and_crypto_skips(client, instrument_id):
    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("ETH-USD"), "mode": "quick",
                                                   "horizons": ["5d"]}).json()["id"]
    assert client.get(f"/api/v1/research/{run_id}").json()["status"] == "completed"
    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["agents"]["contrarian_review"] == "skipped" and report["agents"]["risk_assessment"] == "completed"
    assert report["contrarian"]["skipped_reason"] == "not part of quick research"
    assert report["outlooks"][0]["horizon"] == "5d" and report["validation"]["passed"]

    run_id = client.post("/api/v1/research", json={"instrument_id": instrument_id("BTC-USD"),
                                                   "horizons": ["30d"]}).json()["id"]
    report = client.get(f"/api/v1/research/{run_id}/report").json()
    assert report["status"] == "completed"
    assert report["agents"]["fundamental_analysis"] == "skipped" and report["agents"]["sector_analysis"] == "skipped"
    assert any("do not apply to crypto" in m for m in report["missing_data"])
    assert report["agents"]["contrarian_review"] == "completed"
    assert report["correlation"]["status"] == "completed" and \
        {b["benchmark"] for b in report["correlation"]["benchmarks"]} == {"SPY"}


def test_reports_list(client, instrument_id):
    iid = instrument_id("SPY")
    run_id = client.post("/api/v1/research", json={"instrument_id": iid, "mode": "quick", "horizons": ["5d"]}).json()["id"]
    rows = client.get("/api/v1/reports", params={"instrument_id": iid}).json()
    assert rows[0]["run_id"] == run_id and rows[0]["symbol"] == "SPY" and rows[0]["schema_version"] == 2
    assert rows[0]["outlooks"][0]["label"] == "insufficient_evidence" and rows[0]["freshness_status"] == "demo"
    assert client.get("/api/v1/reports", params={"asset_class": "forex"}).json() == []
