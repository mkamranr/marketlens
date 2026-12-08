from datetime import date

import numpy as np
import pandas as pd

from app.quantitative import backtest as bt
from app.quantitative.horizons import HORIZONS, target_date, target_indices
from app.quantitative.models import MODELS, eligible_training


def _bars(n=900, seed=0, drift=0.0):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(drift + 0.01 * rng.standard_normal(n)))
    time = pd.bdate_range("2020-01-01", periods=n, tz="UTC")
    return pd.DataFrame({"time": time, "close": close, "high": close * 1.01, "low": close * 0.99,
                         "volume": rng.integers(1_000, 2_000, n).astype(float)})


def test_trading_and_calendar_horizon_targets():
    dates = pd.bdate_range("2024-01-01", periods=30).to_numpy().astype("datetime64[D]")
    assert list(target_indices(dates, HORIZONS["5d"])[:2]) == [5, 6]
    assert target_indices(dates, HORIZONS["5d"])[-1] == -1
    t30 = target_indices(dates, HORIZONS["30d"])
    assert dates[t30[0]] == np.datetime64("2024-01-31") and t30[-1] == -1  # last bar on/before +30 days
    assert target_date(date(2026, 12, 4), HORIZONS["1d"], "equity") == date(2026, 12, 7)  # Fri -> Mon
    assert target_date(date(2026, 12, 4), HORIZONS["1d"], "crypto") == date(2026, 12, 5)


def test_training_is_purged_no_target_after_origin():
    ctx = bt.build_context(_bars(), HORIZONS["10d"], "equity")
    for t in (520, 700):
        train = eligible_training(ctx, t)
        assert len(train) and ctx.target[train].max() <= t


def test_forecast_unaffected_by_future_data():
    bars = _bars()
    h = HORIZONS["5d"]
    t = 700
    full, cut = bt.build_context(bars, h, "equity"), bt.build_context(bars.iloc[: t + 1], h, "equity")
    for m in MODELS.values():
        a, b = m.predict(full, t, eligible_training(full, t)), m.predict(cut, t, eligible_training(cut, t))
        assert np.allclose([a.mu, a.q10, a.q90, a.p_pos], [b.mu, b.q10, b.q90, b.p_pos])


def test_no_false_skill_on_random_walk():
    ctx = bt.build_context(_bars(1500, seed=3), HORIZONS["5d"], "equity")
    s = {n: bt.summarize(bt.score(bt.walk_forward(ctx, m), 5, ctx.horizon_bars)) for n, m in MODELS.items()}
    assert bt.status(s["random_walk"], s["random_walk"], True)[0] == "baseline"
    for name in ("historical_drift", "ridge_features"):
        assert bt.status(s[name], s["random_walk"], False)[0] != "validated"
    assert 0.7 < s["random_walk"]["coverage_80"] < 0.9


def test_overlapping_horizons_need_independent_samples():
    s = {"n": 300, "n_eff": 12.0, "coverage_80": 0.8, "brier": 0.2}
    assert bt.status(s, {"brier": 0.25}, False)[0] == "insufficient_data"


def test_forecast_api_generate_and_performance(client, instrument_id):
    iid = instrument_id("AAPL")
    r = client.post(f"/api/v1/instruments/{iid}/forecasts", json={"horizons": ["5d"]})
    assert r.status_code == 201
    fs = r.json()["forecasts"]
    assert len(fs) == len(MODELS) and sum(f["is_primary"] for f in fs) == 1
    f = next(f for f in fs if f["is_primary"])
    assert f["lower_interval"] <= f["median_return"] <= f["upper_interval"] and 0 <= f["probability_positive"] <= 1
    assert f["calibration_status"] in {"baseline", "validated", "insufficient_data"}
    # Regenerating from the same data reuses the stored forecasts (reproducible, no duplicates).
    again = client.post(f"/api/v1/instruments/{iid}/forecasts", json={"horizons": ["5d"]}).json()["forecasts"]
    assert {x["id"] for x in again} == {x["id"] for x in fs}
    assert client.get(f"/api/v1/forecasts/{f['id']}").json()["inputs_hash"] == f["inputs_hash"]
    assert len(client.get(f"/api/v1/instruments/{iid}/forecasts").json()["forecasts"]) == len(MODELS)
    perf = client.get("/api/v1/forecasts/performance?horizon=5d").json()
    assert {row["model_id"] for row in perf["backtest"]} == {f"{m.name}@{m.version}" for m in MODELS.values()}
    assert client.post(f"/api/v1/instruments/{iid}/forecasts", json={"horizons": ["7y"]}).status_code == 422


def test_admin_outcome_evaluation_requires_token(client):
    assert client.post("/api/v1/admin/forecasts/evaluate-outcomes").status_code == 403  # analyst session, no token
    r = client.post("/api/v1/admin/forecasts/evaluate-outcomes", headers={"Authorization": "Bearer test-admin-token"})
    assert r.status_code == 200 and r.json()["evaluated"] >= 0
