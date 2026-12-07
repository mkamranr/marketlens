import numpy as np
import pandas as pd
import pytest

from app.quantitative import indicators as ind


def s(values):
    return pd.Series(values, dtype=float)


def test_sma_window_and_warmup():
    out = ind.sma(s([1, 2, 3, 4, 5]), 3)
    assert out.isna().sum() == 2
    assert out.tolist()[2:] == [2.0, 3.0, 4.0]


def test_ema_matches_recursive_definition():
    values = [10, 11, 12, 11, 13, 14]
    out = ind.ema(s(values), 3)
    alpha = 2 / (3 + 1)
    expected = values[0]
    for v in values[1:]:
        expected = alpha * v + (1 - alpha) * expected
    assert out.iloc[-1] == pytest.approx(expected)
    assert out.iloc[:2].isna().all()


def test_rsi_extremes_and_flat():
    assert ind.rsi(s(range(1, 40))).iloc[-1] == pytest.approx(100)
    assert ind.rsi(s(range(40, 1, -1))).iloc[-1] == pytest.approx(0)
    assert ind.rsi(s([5.0] * 30)).iloc[-1] == pytest.approx(50)


def test_rsi_known_value():
    # alternating +1/-1 moves with equal Wilder averages converge to 50
    values = np.cumsum([1, -1] * 100) + 100
    assert ind.rsi(s(values)).iloc[-1] == pytest.approx(50, abs=2)


def test_macd_is_ema_difference():
    close = s(np.linspace(100, 150, 60))
    out = ind.macd(close)
    expected = ind.ema(close, 12) - ind.ema(close, 26)
    pd.testing.assert_series_equal(out["macd"], expected, check_names=False)
    assert out["histogram"].iloc[-1] == pytest.approx(out["macd"].iloc[-1] - out["signal"].iloc[-1])


def test_bollinger_constant_series_collapses():
    out = ind.bollinger(s([7.0] * 25))
    assert out.iloc[-1].tolist() == [7.0, 7.0, 7.0]


def test_bollinger_known_width():
    close = s([1, 2, 3, 4, 5])
    out = ind.bollinger(close, n=5, k=2)
    sd = np.std([1, 2, 3, 4, 5])  # population std
    assert out["upper"].iloc[-1] == pytest.approx(3 + 2 * sd)


def test_true_range_uses_previous_close_gaps():
    tr = ind.true_range(s([10, 20]), s([9, 19]), s([9.5, 19.5]))
    assert tr.iloc[1] == pytest.approx(20 - 9.5)


def test_atr_constant_range():
    n = 30
    out = ind.atr(s([11] * n), s([9] * n), s([10] * n), 14)
    assert out.iloc[-1] == pytest.approx(2)


def test_adx_strong_for_steady_trend_and_bounded():
    close = s(np.arange(100, 200, 1.0))
    out = ind.adx(close + 0.5, close - 0.5, close)
    assert out.iloc[-1] > 50
    assert out.dropna().between(0, 100).all()


def test_obv():
    out = ind.obv(s([1, 2, 2, 1]), s([100, 10, 20, 5]))
    assert out.tolist() == [0, 10, 10, 5]


def test_realized_volatility_zero_for_constant_growth():
    close = s(100 * 1.01 ** np.arange(30))
    assert ind.realized_volatility(close, 20).iloc[-1] == pytest.approx(0, abs=1e-12)


def test_momentum():
    assert ind.momentum(s([100, 110, 121]), 2).iloc[-1] == pytest.approx(0.21)


@pytest.mark.parametrize("args,label", [
    ((110, 105, 100, 30), "strong_uptrend"),
    ((110, 105, 100, 22), "uptrend"),
    ((90, 95, 100, 30), "strong_downtrend"),
    ((90, 95, 100, 22), "downtrend"),
    ((110, 95, 100, 30), "mixed"),
    ((110, 105, 100, 10), "range_bound"),
    ((110, 105, float("nan"), 30), "insufficient_data"),
])
def test_classify_trend(args, label):
    assert ind.classify_trend(*args) == label
