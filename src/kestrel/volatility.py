"""Volatility forecasters, judged as forecasts (never by trading results).

trend-vol-target sizes by the standard deviation of the last 30 days' log returns. This
module holds that estimator and two others, so they can be compared as *forecasts of the
volatility to come* (research/volatility/compare.py): an exponentially weighted average
(RiskMetrics, lambda 0.94) and a GARCH(1,1) fitted by maximum likelihood (Bollerslev 1986).
A forecaster that predicts better earns, at most, a frozen note that tests it inside a
strategy; nothing here trades, so nothing here is a trial.

Everything works on daily log returns. Every forecast made at day t's close reads returns up
to and including t only (``tests/test_volatility.py`` checks it by truncation). Variances
are per day; annualise with 365 like the rest of Kestrel.

GARCH(1,1): sigma2[t+1] = omega + alpha * r[t]^2 + beta * sigma2[t]. Fitted with variance
targeting (omega = long-run variance x (1 - alpha - beta), the long-run variance being the
training sample's), which leaves two parameters; they are searched in a form that keeps
alpha > 0, beta > 0 and alpha + beta < 1, by a small Nelder-Mead written here (no scipy).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

RISKMETRICS_LAMBDA = 0.94


@dataclass(frozen=True)
class Garch:
    omega: float
    alpha: float
    beta: float

    @property
    def persistence(self) -> float:
        return self.alpha + self.beta

    @property
    def long_run_variance(self) -> float:
        return self.omega / (1.0 - self.persistence)


def garch_variances(model: Garch, r: np.ndarray, start: float) -> np.ndarray:
    """One-step-ahead variances: element t is the variance of r[t] given r[:t].

    ``start`` is the variance assumed for r[0]. Element len(r) (one past the end) is the
    forecast for the day after the last return, so the result has len(r) + 1 entries.
    """
    out = np.empty(len(r) + 1)
    out[0] = start
    for t in range(len(r)):
        out[t + 1] = model.omega + model.alpha * r[t] * r[t] + model.beta * out[t]
    return out


def _negative_log_likelihood(model: Garch, r: np.ndarray, start: float) -> float:
    s2 = garch_variances(model, r, start)[:-1]
    if not np.all(s2 > 0):
        return math.inf
    return float(0.5 * np.sum(np.log(s2) + r * r / s2))


def _from_free(x: np.ndarray, variance: float) -> Garch:
    """Free parameters to a valid model: alpha, beta > 0 and alpha + beta < 1."""
    ea, eb = math.exp(float(x[0])), math.exp(float(x[1]))
    total = 1.0 + ea + eb
    alpha, beta = ea / total, eb / total
    return Garch(variance * (1.0 - alpha - beta), alpha, beta)


def nelder_mead(
    f: Callable[[np.ndarray], float],
    x0: np.ndarray,
    step: float = 0.5,
    iterations: int = 400,
    tol: float = 1e-9,
) -> np.ndarray:
    """Minimise f from x0 with the standard Nelder-Mead simplex (reflect, expand, contract,
    shrink). Small and dependency-free; enough for two parameters."""
    n = len(x0)
    simplex = [x0.astype(float)] + [x0 + step * np.eye(n)[i] for i in range(n)]
    values = [f(x) for x in simplex]
    for _ in range(iterations):
        order = np.argsort(values)
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) <= tol * (abs(values[0]) + tol):
            break
        centroid = np.mean(simplex[:-1], axis=0)
        reflected = centroid + (centroid - simplex[-1])
        fr = f(reflected)
        if fr < values[0]:
            expanded = centroid + 2.0 * (centroid - simplex[-1])
            fe = f(expanded)
            simplex[-1], values[-1] = (expanded, fe) if fe < fr else (reflected, fr)
        elif fr < values[-2]:
            simplex[-1], values[-1] = reflected, fr
        else:
            contracted = centroid + 0.5 * (simplex[-1] - centroid)
            fc = f(contracted)
            if fc < values[-1]:
                simplex[-1], values[-1] = contracted, fc
            else:
                best = simplex[0]
                simplex = [best] + [best + 0.5 * (x - best) for x in simplex[1:]]
                values = [values[0]] + [f(x) for x in simplex[1:]]
    winner: np.ndarray = simplex[int(np.argmin(values))]
    return winner


def fit_garch(r: np.ndarray, start: Garch | None = None) -> Garch:
    """Maximum-likelihood GARCH(1,1) with variance targeting, on (demeaned) returns ``r``.

    ``start`` warm-starts the search (a monthly refit begins from last month's fit).
    """
    if len(r) < 100:
        raise ValueError("GARCH needs at least 100 returns to fit")
    variance = float(np.var(r))
    if start is None:
        x0 = np.array([math.log(0.08 / 0.02), math.log(0.90 / 0.02)])  # alpha .08, beta .90
    else:
        rest = max(1.0 - start.persistence, 1e-6)
        x0 = np.array([math.log(start.alpha / rest), math.log(start.beta / rest)])
    best = nelder_mead(lambda x: _negative_log_likelihood(_from_free(x, variance), r, variance), x0)
    return _from_free(best, variance)


def garch_mean_variance(model: Garch, next_variance: float, horizon: int) -> float:
    """Average daily variance over the next ``horizon`` days, given tomorrow's variance.

    The k-step forecast reverts geometrically: long-run + persistence^(k-1) x (next - long-run).
    """
    lr, p = model.long_run_variance, model.persistence
    ks = np.arange(horizon)
    return float(lr + np.mean(p**ks) * (next_variance - lr))


def rolling_variance(r: np.ndarray, window: int) -> np.ndarray:
    """Sample variance (ddof 1) of the last ``window`` returns ending at each t; NaN before
    the window fills. trend-vol-target's estimator (polars ``rolling_std``, squared)."""
    out = np.full(len(r), np.nan)
    for t in range(window - 1, len(r)):
        out[t] = np.var(r[t - window + 1 : t + 1], ddof=1)
    return out


def ewma_variance(r: np.ndarray, lam: float = RISKMETRICS_LAMBDA, warmup: int = 30) -> np.ndarray:
    """RiskMetrics variance through t: v[t] = lam x v[t-1] + (1 - lam) x r[t]^2, seeded with
    the mean square of the first ``warmup`` returns; NaN until then. Its forecast for every
    future day is v[t] (a random walk in variance)."""
    out = np.full(len(r), np.nan)
    if len(r) < warmup:
        return out
    v = float(np.mean(r[:warmup] ** 2))
    out[warmup - 1] = v
    for t in range(warmup, len(r)):
        v = lam * v + (1.0 - lam) * float(r[t] ** 2)
        out[t] = v
    return out


def realised_variance(r: np.ndarray, horizon: int) -> np.ndarray:
    """What each forecast made at t's close is scored against: the mean of r^2 over days
    t+1 to t+horizon; NaN where those days don't all exist."""
    out = np.full(len(r), np.nan)
    sq = r * r
    for t in range(len(r) - horizon):
        out[t] = float(np.mean(sq[t + 1 : t + 1 + horizon]))
    return out


def qlike(realised: np.ndarray, forecast: np.ndarray) -> np.ndarray:
    """QLIKE loss per forecast: RV/F - log(RV/F) - 1 (0 when exact). Robust to a noisy
    proxy for the true variance (Patton 2011), and punishes under-forecasting more, which is
    the costly error for a strategy that sizes by volatility."""
    ratio = realised / forecast
    loss: np.ndarray = ratio - np.log(ratio) - 1.0
    return loss


def newey_west_t(d: np.ndarray, lags: int) -> float:
    """t-statistic of mean(d) with a Newey-West (Bartlett) standard error: the
    Diebold-Mariano test when d is a loss difference. Overlapping forecast windows make d
    autocorrelated up to the horizon, so ``lags`` should be at least horizon - 1."""
    d = d[~np.isnan(d)]
    n = len(d)
    if n < 2:
        raise ValueError("need at least two loss differences")
    e = d - d.mean()
    s = float(e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        s += 2.0 * (1.0 - k / (lags + 1)) * float(e[k:] @ e[:-k]) / n
    if s <= 0:
        return 0.0 if d.mean() == 0 else math.copysign(math.inf, float(d.mean()))
    return float(d.mean() / math.sqrt(s / n))
