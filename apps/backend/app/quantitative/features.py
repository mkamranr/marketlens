"""Feature engineering. Every feature at bar t uses data up to and including bar t only."""

import numpy as np
import pandas as pd

from app.quantitative import indicators as ind

FEATURES = ["ret_1", "ret_5", "ret_20", "ret_60", "vol_20", "vol_60", "rsi_14", "dist_sma50", "dist_sma200",
            "macd_hist_rel", "volume_z20"]
WARMUP = 200  # bars before features are fully defined (SMA200)


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """df has columns close, high, low, volume in chronological order."""
    c, v = df["close"], df["volume"]
    logc = np.log(c)
    out = pd.DataFrame(index=df.index)
    for n in (1, 5, 20, 60):
        out[f"ret_{n}"] = logc.diff(n)
    r = logc.diff()
    out["vol_20"] = r.rolling(20).std()
    out["vol_60"] = r.rolling(60).std()
    out["rsi_14"] = ind.rsi(c, 14) / 100
    out["dist_sma50"] = logc - np.log(ind.sma(c, 50))
    out["dist_sma200"] = logc - np.log(ind.sma(c, 200))
    out["macd_hist_rel"] = ind.macd(c)["histogram"] / c
    out["volume_z20"] = (v - v.rolling(20).mean()) / v.rolling(20).std()
    return out[FEATURES]


def ewma_daily_vol(log_returns: np.ndarray, lam: float = 0.94) -> np.ndarray:
    """RiskMetrics EWMA volatility; value at t uses returns up to t."""
    out = np.full(len(log_returns), np.nan)
    var = None
    for i, x in enumerate(log_returns):
        if np.isnan(x):
            continue
        var = x * x if var is None else lam * var + (1 - lam) * x * x
        out[i] = np.sqrt(var)
    return out
