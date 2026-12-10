"""Forecast models. Each predicts the distribution of the log return over a horizon from data up to bar t.

Versions are part of the model identity; change the version whenever behaviour changes.
"""

import hashlib
import math
from dataclasses import dataclass

import numpy as np

from app.quantitative.features import WARMUP

Z10 = -1.2815515655446004  # standard normal 10th percentile


def norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


@dataclass(frozen=True)
class Distribution:
    mu: float  # expected log return
    sigma: float  # std of log return over the horizon
    q10: float
    q50: float
    q90: float
    p_pos: float  # probability the horizon return is > 0


@dataclass
class Context:
    """Arrays aligned by bar index for one instrument and one horizon."""

    log_ret: np.ndarray  # daily log returns (nan at 0)
    vol: np.ndarray  # EWMA daily vol
    X: np.ndarray  # features (n x k), nan where undefined
    y: np.ndarray  # horizon log return starting at bar i, nan when not yet observed
    target: np.ndarray  # index of the bar that ends the horizon, -1 if unknown
    horizon_bars: int


def _normal(mu: float, sigma: float) -> Distribution:
    sigma = max(sigma, 1e-9)
    return Distribution(mu, sigma, mu + Z10 * sigma, mu, mu - Z10 * sigma, 1 - norm_cdf(-mu / sigma))


class RandomWalk:
    name, version = "random_walk", "1"
    description = "Baseline: zero expected return; volatility from EWMA (lambda 0.94) of daily log returns."

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        if np.isnan(ctx.vol[t]):
            return None
        d = _normal(0.0, ctx.vol[t] * math.sqrt(ctx.horizon_bars))
        return Distribution(d.mu, d.sigma, d.q10, d.q50, d.q90, 0.5)


class HistoricalDrift:
    name, version = "historical_drift", "1"
    description = "Mean daily log return of the trailing 252 bars, scaled to the horizon; EWMA volatility."
    lookback = 252

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        window = ctx.log_ret[max(1, t - self.lookback + 1): t + 1]
        if len(window) < self.lookback or np.isnan(ctx.vol[t]):
            return None
        return _normal(float(np.nanmean(window)) * ctx.horizon_bars, ctx.vol[t] * math.sqrt(ctx.horizon_bars))


class RidgeFeatures:
    name, version = "ridge_features", "1"
    description = ("Ridge regression (alpha 10, standardized features) of the horizon log return on technical "
                   "features; intervals and P(up) from the empirical training residuals.")
    alpha, min_train, max_train = 10.0, 252, 756

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        train = train[-self.max_train:]
        if len(train) < self.min_train or np.isnan(ctx.X[t]).any():
            return None
        X, y = ctx.X[train], ctx.y[train]
        mean, std = X.mean(axis=0), X.std(axis=0)
        std[std == 0] = 1
        Z = (X - mean) / std
        y_mean = y.mean()
        beta = np.linalg.solve(Z.T @ Z + self.alpha * np.eye(Z.shape[1]), Z.T @ (y - y_mean))
        resid = y - (Z @ beta + y_mean)
        resid *= math.sqrt(len(y) / max(1, len(y) - Z.shape[1] - 1))  # degrees-of-freedom correction
        mu = float(((ctx.X[t] - mean) / std) @ beta + y_mean)
        q10, q50, q90 = (mu + float(q) for q in np.quantile(resid, [0.1, 0.5, 0.9]))
        return Distribution(mu, float(resid.std()), q10, q50, q90, float(np.mean(mu + resid > 0)))


class AR1:
    name, version = "ar1", "1"
    description = ("AR(1) on daily log returns (OLS over the trailing 756 bars, coefficient capped at ±0.99); "
                   "horizon mean is the sum of the recursive daily forecasts; EWMA volatility.")
    min_bars, max_bars = 252, 756

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        w = ctx.log_ret[max(1, t - self.max_bars + 1): t + 1]
        if len(w) < self.min_bars or np.isnan(w).any() or np.isnan(ctx.vol[t]):
            return None
        x, y = w[:-1], w[1:]
        var = float(x.var())
        phi = float(np.clip(np.mean((x - x.mean()) * (y - y.mean())) / var, -0.99, 0.99)) if var > 0 else 0.0
        c = float(y.mean() - phi * x.mean())
        r, mu = float(w[-1]), 0.0
        for _ in range(ctx.horizon_bars):
            r = c + phi * r
            mu += r
        return _normal(mu, ctx.vol[t] * math.sqrt(ctx.horizon_bars))


class TrendEWMA:
    name, version = "trend_ewma", "1"
    description = ("Trend following: exponentially weighted mean (half-life 60 bars) of daily log returns, "
                   "shrunk 50% toward zero and scaled to the horizon; EWMA volatility.")
    halflife, window, shrink = 60, 504, 0.5

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        w = ctx.log_ret[max(1, t - self.window + 1): t + 1]
        if len(w) < 252 or np.isnan(w).any() or np.isnan(ctx.vol[t]):
            return None
        weights = 0.5 ** (np.arange(len(w))[::-1] / self.halflife)  # newest bar has weight 1
        drift = float(weights @ w / weights.sum())
        return _normal(self.shrink * drift * ctx.horizon_bars, ctx.vol[t] * math.sqrt(ctx.horizon_bars))


_GARCH_FITS: dict[bytes, tuple[float, float, float]] = {}  # keyed by a digest of the fit window's data


class GARCH:
    name, version = "garch", "1"
    description = ("GARCH(1,1) volatility with zero expected return: parameters by grid maximum likelihood "
                   "(variance targeting) on up to 1000 daily returns, refitted every 63 bars; horizon variance "
                   "from the GARCH term structure. P(up) is 0.5, so it is judged on interval coverage, "
                   "not on direction.")
    refit, fit_window, min_fit, lags = 63, 1000, 500, 400
    GRID = [(a, p - a) for p in (0.90, 0.95, 0.98, 0.99) for a in (0.03, 0.06, 0.10, 0.15)]

    def _params(self, ctx: Context, t: int) -> tuple[float, float, float] | None:
        """(omega, alpha, beta) fitted on data up to the last refit origin <= t, so no data after t is used."""
        origin = (t // self.refit) * self.refit
        r = ctx.log_ret[max(1, origin - self.fit_window + 1): origin + 1]
        if len(r) < self.min_fit or np.isnan(r).any():
            return None
        key = hashlib.blake2b(r.tobytes(), digest_size=16).digest()  # same data -> same fit, across horizons
        if key not in _GARCH_FITS:
            if len(_GARCH_FITS) > 4096:
                _GARCH_FITS.clear()
            _GARCH_FITS[key] = self._fit(r)
        return _GARCH_FITS[key]

    def _fit(self, r: np.ndarray) -> tuple[float, float, float]:
        a = np.array([g[0] for g in self.GRID])
        b = np.array([g[1] for g in self.GRID])
        r2 = r ** 2
        var = float(r2.mean())
        omega = var * (1 - a - b)
        s2, nll = np.full(len(a), var), np.zeros(len(a))
        for x in r2:  # Gaussian negative log-likelihood (x2), all grid points at once
            nll += np.log(s2) + x / s2
            s2 = omega + a * x + b * s2
        i = int(np.argmin(nll))
        return float(omega[i]), float(a[i]), float(b[i])

    def predict(self, ctx: Context, t: int, train: np.ndarray) -> Distribution | None:
        params = self._params(ctx, t)
        if params is None:
            return None
        omega, a, b = params
        r2 = ctx.log_ret[max(1, t - self.lags + 1): t + 1] ** 2
        long_run = omega / (1 - a - b)
        # next-day variance from the ARCH(inf) form, truncated at `lags` bars (weight b^lags is negligible)
        s2_next = omega / (1 - b) + a * float((b ** np.arange(len(r2))) @ r2[::-1])
        k = np.arange(ctx.horizon_bars)
        total = float(np.sum(long_run + (a + b) ** k * (s2_next - long_run)))
        return _normal(0.0, math.sqrt(max(total, 1e-12)))


MODELS = {m.name: m for m in (RandomWalk(), HistoricalDrift(), RidgeFeatures(), AR1(), TrendEWMA(), GARCH())}
BASELINE = "random_walk"


def eligible_training(ctx: Context, t: int) -> np.ndarray:
    """Training rows usable at origin t: features defined and the target fully observed by bar t (purged)."""
    first = WARMUP + 60
    J = np.where(ctx.target < 0, np.iinfo(np.int64).max, ctx.target)
    end = int(np.searchsorted(J, t, side="right"))  # targets are non-decreasing in i
    return np.arange(first, end) if end > first else np.arange(0)
