"""Deterministic technical indicators. All numbers come from this code, never from an LLM.

Inputs are pandas Series indexed chronologically. Leading values are NaN until the window fills.
"Wilder smoothing" here is an EMA with alpha = 1/n (pandas ewm, adjust=False).
"""

import numpy as np
import pandas as pd


def sma(close: pd.Series, n: int) -> pd.Series:
    return close.rolling(n, min_periods=n).mean()


def ema(close: pd.Series, n: int) -> pd.Series:
    return close.ewm(span=n, adjust=False, min_periods=n).mean()


def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = _wilder(delta.clip(lower=0), n)
    loss = _wilder(-delta.clip(upper=0), n)
    out = 100 - 100 / (1 + gain / loss)  # loss == 0 gives inf -> 100
    out[(loss == 0) & (gain == 0)] = 50.0  # flat series: no gains or losses
    return out


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "histogram": line - sig})


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame({"middle": mid, "upper": mid + k * sd, "lower": mid - k * sd})


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev = close.shift()
    return pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return _wilder(true_range(high, low, close), n)


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    up, down = high.diff(), -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = _wilder(true_range(high, low, close), n)
    plus_di = 100 * _wilder(plus_dm, n) / tr
    minus_di = 100 * _wilder(minus_dm, n) / tr
    di_sum = (plus_di + minus_di).replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    return _wilder(dx, n)


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume).cumsum()


def realized_volatility(close: pd.Series, n: int = 20, periods_per_year: int = 252) -> pd.Series:
    """Annualized standard deviation of log returns over a rolling window."""
    return np.log(close).diff().rolling(n, min_periods=n).std() * np.sqrt(periods_per_year)


def momentum(close: pd.Series, n: int) -> pd.Series:
    """Simple return over n periods."""
    return close / close.shift(n) - 1


TREND_METHODOLOGY = (
    "Rule-based: price vs 50- and 200-period SMA and SMA50 vs SMA200 give direction; "
    "ADX(14) >= 25 marks the trend as strong, < 20 as weak/range-bound."
)


def classify_trend(close: float, sma50: float, sma200: float, adx14: float) -> str:
    if any(np.isnan(v) for v in (close, sma50, sma200, adx14)):
        return "insufficient_data"
    if adx14 < 20:
        return "range_bound"
    if close > sma50 > sma200:
        return "strong_uptrend" if adx14 >= 25 else "uptrend"
    if close < sma50 < sma200:
        return "strong_downtrend" if adx14 >= 25 else "downtrend"
    return "mixed"
