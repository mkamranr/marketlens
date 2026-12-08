"""Walk-forward evaluation (spec §8.6): chronological, purged training sets, out-of-sample scoring only.

Metrics are stored as additive sums so results can be pooled across instruments.
"""

import math

import numpy as np
import pandas as pd

from app.quantitative.features import build_features, ewma_daily_vol
from app.quantitative.horizons import Horizon, target_indices
from app.quantitative.models import Context, eligible_training

CAL_BINS = 10
EPS = 1e-6


def build_context(bars: pd.DataFrame, h: Horizon, asset_class: str) -> Context:
    """bars: daily bars with columns time, close, high, low, volume (ascending)."""
    close = bars["close"].to_numpy(float)
    log_ret = np.concatenate([[np.nan], np.diff(np.log(close))])
    dates = pd.to_datetime(bars["time"], utc=True).dt.tz_localize(None).to_numpy().astype("datetime64[D]")
    target = target_indices(dates, h)
    y = np.full(len(close), np.nan)
    ok = target >= 0
    y[ok] = np.log(close[target[ok]] / close[ok])
    X = build_features(bars.reset_index(drop=True)).to_numpy(float)
    return Context(log_ret=log_ret, vol=ewma_daily_vol(log_ret), X=X, y=y, target=target,
                   horizon_bars=h.bars(asset_class))


def walk_forward(ctx: Context, model, step: int = 5, start: int = 512) -> pd.DataFrame:
    """Forecast at every `step`-th bar from `start` whose outcome is known; train only on purged history."""
    rows = []
    for t in range(start, len(ctx.y), step):
        if np.isnan(ctx.y[t]):
            break  # outcomes beyond here are not observed yet
        d = model.predict(ctx, t, eligible_training(ctx, t))
        if d is None:
            continue
        rows.append((t, d.mu, d.q10, d.q90, d.p_pos, ctx.y[t]))
    return pd.DataFrame(rows, columns=["t", "mu", "q10", "q90", "p_pos", "realized"])


def score(records: pd.DataFrame, step: int, horizon_bars: int) -> dict:
    """Additive sums; derive rates with `summarize`.

    Forecasts whose horizons overlap are not independent: `n_eff` counts roughly non-overlapping observations
    (n * step / horizon when the horizon is longer than the step)."""
    if records.empty:
        return {"n": 0}
    up = (records["realized"] > 0).astype(float)
    p = records["p_pos"].clip(EPS, 1 - EPS)
    err = records["mu"] - records["realized"]
    directional = records[records["mu"] != 0]
    bins = np.minimum((records["p_pos"] * CAL_BINS).astype(int), CAL_BINS - 1)
    cal = [{"count": int((bins == b).sum()), "sum_p": float(records["p_pos"][bins == b].sum()),
            "sum_up": float(up[bins == b].sum())} for b in range(CAL_BINS)]
    return {
        "n": int(len(records)),
        "n_eff": float(len(records) * min(1.0, step / max(1, horizon_bars))),
        "sum_abs_err": float(err.abs().sum()),
        "sum_sq_err": float((err ** 2).sum()),
        "sum_brier": float(((records["p_pos"] - up) ** 2).sum()),
        "sum_log_loss": float(-(up * np.log(p) + (1 - up) * np.log(1 - p)).sum()),
        "covered_80": int(((records["realized"] >= records["q10"]) & (records["realized"] <= records["q90"])).sum()),
        "dir_n": int(len(directional)),
        "dir_hits": int((np.sign(directional["mu"]) == np.sign(directional["realized"])).sum()),
        "up_count": int(up.sum()),
        "calibration": cal,
    }


def pool(scores: list[dict]) -> dict:
    out = {"n": 0, "n_eff": 0.0, "sum_abs_err": 0.0, "sum_sq_err": 0.0, "sum_brier": 0.0, "sum_log_loss": 0.0, "covered_80": 0,
           "dir_n": 0, "dir_hits": 0, "up_count": 0,
           "calibration": [{"count": 0, "sum_p": 0.0, "sum_up": 0.0} for _ in range(CAL_BINS)]}
    for s in scores:
        if not s.get("n"):
            continue
        for k in out:
            if k == "calibration":
                for a, b in zip(out[k], s[k]):
                    for f in a:
                        a[f] += b[f]
            else:
                out[k] += s[k]
    return out


def summarize(s: dict) -> dict:
    n = s.get("n", 0)
    if not n:
        return {"n": 0}
    return {
        "n": n,
        "n_eff": round(s["n_eff"], 1),
        "mae": s["sum_abs_err"] / n,
        "rmse": math.sqrt(s["sum_sq_err"] / n),
        "brier": s["sum_brier"] / n,
        "log_loss": s["sum_log_loss"] / n,
        "coverage_80": s["covered_80"] / n,
        "directional_accuracy": s["dir_hits"] / s["dir_n"] if s["dir_n"] else None,
        "base_rate_up": s["up_count"] / n,
        "calibration_curve": [{"bin": f"{b / CAL_BINS:.1f}-{(b + 1) / CAL_BINS:.1f}", "count": c["count"],
                               "mean_p": c["sum_p"] / c["count"] if c["count"] else None,
                               "observed_up": c["sum_up"] / c["count"] if c["count"] else None}
                              for b, c in enumerate(s["calibration"])],
    }


MIN_SAMPLES = 100
MIN_EFFECTIVE = 30
BRIER_MARGIN = 0.002


def status(model_summary: dict, baseline_summary: dict, is_baseline: bool) -> tuple[str, str]:
    """Calibration/validation label with a human-readable reason. Never 'validated' without out-of-sample evidence."""
    n, n_eff = model_summary.get("n", 0), model_summary.get("n_eff", 0)
    if n < MIN_SAMPLES or n_eff < MIN_EFFECTIVE:
        return "insufficient_data", (f"{n} out-of-sample forecasts, about {n_eff:.0f} independent "
                                     f"(need {MIN_SAMPLES} and {MIN_EFFECTIVE})")
    cov = model_summary["coverage_80"]
    if is_baseline:
        return "baseline", f"reference model; 80% interval coverage {cov:.0%}"
    if abs(cov - 0.8) > 0.10:
        return "miscalibrated", f"80% interval covered {cov:.0%} of outcomes"
    base = baseline_summary.get("brier")
    if base is None or model_summary["brier"] >= base - BRIER_MARGIN:
        return "no_skill", "does not beat the random-walk baseline on Brier score"
    return "validated", f"Brier {model_summary['brier']:.4f} vs baseline {base:.4f}; coverage {cov:.0%}"
