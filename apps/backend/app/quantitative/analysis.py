"""Code-only research analytics: historical analogues, risk metrics, correlations and analytical zones.

All functions take daily bars (columns time, open, high, low, close, volume; ascending) and use only data
up to the last bar. Nothing here is a prediction; analogues and zones are descriptive statistics.
"""

import math

import numpy as np
import pandas as pd

from app.quantitative import indicators as ind
from app.quantitative.horizons import Horizon, target_indices

MIN_ANALOGUES = 20


def _dates(bars: pd.DataFrame) -> np.ndarray:
    return pd.to_datetime(bars["time"], utc=True).dt.tz_localize(None).to_numpy().astype("datetime64[D]")


def _dist(returns: np.ndarray) -> dict:
    if not len(returns):
        return {"n": 0}
    return {"n": int(len(returns)), "mean": float(returns.mean()), "median": float(np.median(returns)),
            "q10": float(np.quantile(returns, 0.1)), "q90": float(np.quantile(returns, 0.9)),
            "pct_positive": float((returns > 0).mean())}


# ---------------------------------------------------------------- historical analogues

def _states(close: pd.Series) -> pd.DataFrame:
    sma50, sma200, rsi = ind.sma(close, 50), ind.sma(close, 200), ind.rsi(close)
    vol20 = np.log(close).diff().rolling(20).std()
    vol_pct = vol20.rolling(252, min_periods=126).apply(lambda w: (w[:-1] < w[-1]).mean(), raw=True)
    trend = np.where((close > sma50) & (close > sma200), "above_both",
                     np.where((close < sma50) & (close < sma200), "below_both", "mixed"))
    rsi_b = pd.cut(rsi, [-1, 30, 50, 70, 101], labels=["<30", "30-50", "50-70", ">70"]).astype(str)
    vol_b = pd.cut(vol_pct, [-0.01, 1 / 3, 2 / 3, 1.01], labels=["low", "normal", "high"]).astype(str)
    valid = sma200.notna() & rsi.notna() & vol_pct.notna()
    return pd.DataFrame({"trend": trend, "rsi": rsi_b, "vol": vol_b, "valid": valid})


def analogues(bars: pd.DataFrame, h: Horizon, asset_class: str) -> dict:
    """Forward returns after past sessions in the same technical regime as today (non-overlapping samples)."""
    close = bars["close"].reset_index(drop=True).astype(float)
    method = ("Regime = price vs SMA50/SMA200, RSI(14) band and 20-day volatility tercile (vs the prior year). "
              f"Past sessions in the same regime whose {h.label} outcome is known are sampled without overlap; "
              "the forward-return distribution is compared with all non-overlapping windows.")
    if len(close) < 400:
        return {"available": False, "reason": "fewer than 400 sessions of history", "methodology": method}
    st = _states(close)
    now = st.iloc[-1]
    if not now["valid"]:
        return {"available": False, "reason": "current regime undefined (insufficient history)", "methodology": method}
    dates = _dates(bars)
    target = target_indices(dates, h)
    step = h.bars(asset_class)
    c = close.to_numpy()

    def sample(mask: np.ndarray) -> np.ndarray:
        picks, last = [], -10**9
        for j in np.flatnonzero(mask):
            if j - last >= step:
                picks.append(j)
                last = j
        return np.array(picks, dtype=int)

    known = (target >= 0) & st["valid"].to_numpy()
    same = known & (st["trend"] == now["trend"]).to_numpy() & (st["rsi"] == now["rsi"]).to_numpy() \
        & (st["vol"] == now["vol"]).to_numpy()
    s_idx, u_idx = sample(same), sample(known)
    fwd = lambda idx: c[target[idx]] / c[idx] - 1 if len(idx) else np.array([])  # noqa: E731
    cond, uncond = _dist(fwd(s_idx)), _dist(fwd(u_idx))
    out = {"available": True, "horizon": h.key, "methodology": method,
           "regime": {"trend": str(now["trend"]), "rsi": str(now["rsi"]), "volatility": str(now["vol"])},
           "analogues": cond, "all_windows": uncond, "sufficient": cond["n"] >= MIN_ANALOGUES,
           "period": [str(dates[s_idx[0]]), str(dates[s_idx[-1]])] if len(s_idx) else None,
           "limitations": ["Past regimes do not guarantee similar outcomes.",
                           f"Results with fewer than {MIN_ANALOGUES} analogues are shown but not used in the outlook.",
                           "Samples within one market cycle are not independent of each other."]}
    if cond["n"] and uncond["n"]:
        out["pct_positive_diff"] = cond["pct_positive"] - uncond["pct_positive"]
    return out


# ---------------------------------------------------------------- risk

def _max_drawdown(close: pd.Series, times: pd.Series) -> dict:
    peak = close.cummax()
    dd = close / peak - 1
    i = int(dd.idxmin()) if len(dd) else 0
    p = int(close.iloc[: i + 1].idxmax()) if len(dd) else 0
    return {"max_drawdown": float(dd.min()) if len(dd) else None, "peak_date": str(times.iloc[p])[:10],
            "trough_date": str(times.iloc[i])[:10]}


def risk_metrics(bars: pd.DataFrame, asset_class: str) -> dict:
    df = bars.reset_index(drop=True)
    close, times = df["close"].astype(float), df["time"]
    ppy = 365 if asset_class == "crypto" else 252
    r = np.log(close).diff().dropna()
    simple = close.pct_change().dropna()
    year = df.tail(ppy + 1).reset_index(drop=True)
    vol20 = np.log(close).diff().rolling(20).std()
    hist = vol20.dropna().tail(ppy)
    out = {
        "as_of": str(times.iloc[-1]),
        "volatility_20d": float(r.tail(20).std() * math.sqrt(ppy)) if len(r) >= 20 else None,
        "volatility_60d": float(r.tail(60).std() * math.sqrt(ppy)) if len(r) >= 60 else None,
        "volatility_1y": float(r.tail(ppy).std() * math.sqrt(ppy)) if len(r) >= ppy // 2 else None,
        "volatility_percentile_1y": float((hist.iloc[:-1] < hist.iloc[-1]).mean()) if len(hist) > 60 else None,
        "drawdown_1y": _max_drawdown(year["close"].astype(float), year["time"]),
        "current_drawdown_from_1y_high": float(close.iloc[-1] / year["close"].max() - 1),
        "worst_day_1y": float(simple.tail(ppy).min()) if len(simple) else None,
    }
    tail = simple.tail(2 * ppy)
    if len(tail) >= 250:
        var = float(np.quantile(tail, 0.05))
        out["var95_1d"], out["es95_1d"] = var, float(tail[tail <= var].mean())
    vol = df["volume"].astype(float).tail(20)
    if vol.sum() > 0:
        out["avg_volume_20d"] = float(vol.mean())
        out["avg_dollar_volume_20d"] = float((vol * close.tail(20)).mean())
    return out


def risk_flags(metrics: dict, asset_class: str) -> list[dict]:
    flags = []
    pct = metrics.get("volatility_percentile_1y")
    if pct is not None and pct >= 0.8:
        flags.append({"flag": "high_volatility_regime", "severity": "elevated",
                      "detail": "20-day volatility is in the top fifth of the past year"})
    dd = metrics.get("current_drawdown_from_1y_high")
    if dd is not None and dd <= -0.25:
        flags.append({"flag": "deep_drawdown", "severity": "elevated", "detail": "price is more than 25% below its 1-year high"})
    dollar = metrics.get("avg_dollar_volume_20d")
    if asset_class in ("equity", "etf") and dollar is not None and dollar < 5e6:
        flags.append({"flag": "low_liquidity", "severity": "elevated", "detail": "average traded value under 5 million per day"})
    return flags


GENERAL_RISKS = {
    "equity": ["Earnings releases and guidance changes can move the price sharply.",
               "Sector, regulatory and broad-market risk apply even when the company performs well."],
    "etf": ["Tracks its underlying basket: concentration in its largest holdings drives risk."],
    "index": ["Index levels reflect broad-market and macro risk; they cannot be traded directly."],
    "crypto": ["Exchange, custody and smart-contract failures can cause losses unrelated to price trends.",
               "Token supply changes (unlocks, issuance) and regulatory actions can move prices abruptly.",
               "Trades continuously: large moves can happen outside business hours."],
    "forex": ["Central-bank decisions and macro data releases dominate short-term moves.",
              "Leverage commonly used in FX trading magnifies losses."],
    "commodity": ["Supply shocks, inventories and geopolitical events can move prices abruptly.",
                  "Futures roll and storage costs mean spot prices are not directly investable."],
}


# ---------------------------------------------------------------- correlation

def correlation(target: pd.DataFrame, bench: pd.DataFrame, window: int = 252) -> dict | None:
    """Correlation and beta of daily log returns over the last `window` common sessions."""
    a = pd.Series(np.log(target["close"].astype(float)).diff().to_numpy(), index=_dates(target))
    b = pd.Series(np.log(bench["close"].astype(float)).diff().to_numpy(), index=_dates(bench))
    j = pd.concat([a, b], axis=1, join="inner").dropna().tail(window)
    if len(j) < 60:
        return None
    var_b = float(j.iloc[:, 1].var())
    return {"correlation": float(j.iloc[:, 0].corr(j.iloc[:, 1])), "beta": float(j.iloc[:, 0].cov(j.iloc[:, 1]) / var_b)
            if var_b > 0 else None, "sessions": int(len(j)), "from": str(j.index[0])[:10], "to": str(j.index[-1])[:10]}


# ---------------------------------------------------------------- event study

EVENT_WINDOWS = {"[-1,+1]": (-1, 1), "[0,+5]": (0, 5), "[0,+20]": (0, 20)}
ESTIMATION = (-250, -30)  # market-model estimation window, in sessions relative to the event day
MIN_EVENTS, MAX_EVENTS = 4, 12
EVENT_METHOD = ("Market model: daily simple returns regressed on the benchmark over sessions -250 to -30 before "
                "each event (OLS alpha and beta); abnormal return = actual minus model return; cumulative abnormal "
                "returns (CAR) summed over each window. Event day = the filing date, or the next session if it was "
                "not a trading day. Only events whose full window ended before the latest bar are used (last 12). "
                "t-statistic = mean CAR / (standard deviation / sqrt(n)).")


def event_study(target: pd.DataFrame, bench: pd.DataFrame, events: list[dict]) -> dict:
    """Average abnormal returns around past events (`events`: dicts with an ISO `filed` date) vs a benchmark."""
    a = pd.Series(target["close"].astype(float).pct_change().to_numpy(), index=_dates(target))
    b = pd.Series(bench["close"].astype(float).pct_change().to_numpy(), index=_dates(bench))
    j = pd.concat([a, b], axis=1, join="inner").dropna()
    dates, ra, rb = j.index.to_numpy().astype("datetime64[D]"), j.iloc[:, 0].to_numpy(), j.iloc[:, 1].to_numpy()
    last_post = max(hi for _, hi in EVENT_WINDOWS.values())
    rows = []
    for e in events:
        day0 = int(np.searchsorted(dates, np.datetime64(e["filed"])))
        if day0 + ESTIMATION[0] < 0 or day0 + last_post >= len(dates):
            continue  # not enough history before, or the post-event window has not finished yet
        est = slice(day0 + ESTIMATION[0], day0 + ESTIMATION[1])
        var_m = float(rb[est].var())
        beta = float(np.mean((ra[est] - ra[est].mean()) * (rb[est] - rb[est].mean())) / var_m) if var_m > 0 else 0.0
        alpha = float(ra[est].mean() - beta * rb[est].mean())
        ar = ra - (alpha + beta * rb)
        rows.append({**{k: e.get(k) for k in ("filed", "form", "accession")}, "event_day": str(dates[day0]),
                     "beta": beta, "car": {w: float(ar[day0 + lo: day0 + hi + 1].sum())
                                           for w, (lo, hi) in EVENT_WINDOWS.items()}})
    rows = rows[-MAX_EVENTS:]
    windows = {}
    for w in EVENT_WINDOWS:
        cars = np.array([r["car"][w] for r in rows])
        sd = float(cars.std(ddof=1)) if len(cars) > 1 else 0.0
        windows[w] = {**_dist(cars), "t_stat": float(cars.mean() / (sd / math.sqrt(len(cars)))) if sd > 0 else None}
    out = {"events": rows, "windows": windows, "methodology": EVENT_METHOD}
    if len(rows) < MIN_EVENTS:
        return {**out, "available": False,
                "reason": f"only {len(rows)} event(s) with a complete window (at least {MIN_EVENTS} needed)"}
    return {**out, "available": True}


# ---------------------------------------------------------------- analytical zones

def _pivots(series: pd.Series, k: int, kind: str) -> list[float]:
    s = series.to_numpy(float)
    out = []
    for i in range(k, len(s) - k):
        w = s[i - k: i + k + 1]
        if (kind == "low" and s[i] == w.min()) or (kind == "high" and s[i] == w.max()):
            out.append(float(s[i]))
    return out


def zones(bars: pd.DataFrame, forecast: dict | None) -> list[dict]:
    """Support/resistance from recent swing points and the forecast's 80% range, as price zones."""
    df = bars.tail(250).reset_index(drop=True)
    if len(df) < 60:
        return []
    price = float(df["close"].iloc[-1])
    atr = float(ind.atr(df["high"], df["low"], df["close"]).iloc[-1])
    as_of = str(df["time"].iloc[-1])
    out = []
    lows = [p for p in _pivots(df["low"], 5, "low") if p < price - 0.5 * atr]
    highs = [p for p in _pivots(df["high"], 5, "high") if p > price + 0.5 * atr]
    method = "nearest swing {} (5 sessions either side) in the last 250 sessions, widened by ±0.5 ATR(14)"
    if lows:
        p = max(lows)
        out.append({"kind": "support", "low": p - 0.5 * atr, "high": p + 0.5 * atr, "as_of": as_of,
                    "methodology": method.format("low"),
                    "invalidation": f"a daily close below {p - 0.5 * atr:.4g} breaks this zone",
                    "uncertainty": "swing levels are descriptive; prices often trade through them"})
    if highs:
        p = min(highs)
        out.append({"kind": "resistance", "low": p - 0.5 * atr, "high": p + 0.5 * atr, "as_of": as_of,
                    "methodology": method.format("high"),
                    "invalidation": f"a daily close above {p + 0.5 * atr:.4g} breaks this zone",
                    "uncertainty": "swing levels are descriptive; prices often trade through them"})
    if forecast:
        out.append({"kind": f"forecast_range_{forecast['horizon']}", "low": price * (1 + forecast["lower_interval"]),
                    "high": price * (1 + forecast["upper_interval"]), "as_of": forecast["as_of"],
                    "methodology": f"80% range of the primary {forecast['horizon']} forecast "
                                   f"({forecast['model_id']}, status {forecast['calibration_status']}) applied to the last close",
                    "invalidation": "a close outside this range before the horizon ends means the forecast distribution was wrong",
                    "uncertainty": "about 1 in 5 outcomes should fall outside an 80% range"})
    return out
