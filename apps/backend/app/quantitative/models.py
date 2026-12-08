"""Forecast models. Each predicts the distribution of the log return over a horizon from data up to bar t.

Versions are part of the model identity; change the version whenever behaviour changes.
"""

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


MODELS = {m.name: m for m in (RandomWalk(), HistoricalDrift(), RidgeFeatures())}
BASELINE = "random_walk"


def eligible_training(ctx: Context, t: int) -> np.ndarray:
    """Training rows usable at origin t: features defined and the target fully observed by bar t (purged)."""
    first = WARMUP + 60
    J = np.where(ctx.target < 0, np.iinfo(np.int64).max, ctx.target)
    end = int(np.searchsorted(J, t, side="right"))  # targets are non-decreasing in i
    return np.arange(first, end) if end > first else np.arange(0)
