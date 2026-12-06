"""Does a network ensemble's doubt flag trend-vol-target's bad weeks (note
does-a-network-ensemble-s-doubt-flag-trend-vol; ``kestrel doubt-study``; a study, not a trial).

Five small neural networks, alike but for their random starting weights, forecast a coin's
next week. Their disagreement on a day is the ensemble's doubt (a practical stand-in for a
Bayesian network's uncertainty about its own forecast; Lakshminarayanan et al. 2017). The
study asks whether trend-vol-target's coin does worse over the next week when doubt is high,
on the days the rule holds it, beyond the volatility the rule already sizes on.

Everything is the frozen note's, fixed before this code existed:
- inputs on day t (closed bars <= t): log returns over 7, 30 and 90 days and the log of
  30-day volatility, standardised by the training window;
- target for row d: log(open[d+8] / open[d+1]) (the next week, traded as the engine trades),
  divided by the training window's standard deviation;
- each member: 4 inputs, 8 tanh units, one linear output; mean squared error plus 0.001
  times the squared weights; Adam at 0.01 for 300 full-batch epochs; starting weights
  normal with standard deviation 1/sqrt(fan-in); seeds 0 to 4;
- refit on each month's first day on the rows d in the 730 days before it whose week has
  ended (d <= t - 8): no row's outcome is unknown at the refit;
- doubt = the members' standard deviation; ranked against the coin's own earlier
  out-of-sample doubts (90 needed); high doubt is the top third.

Written in numpy, like the regime model (``kestrel.regimes``): no ML library, every line
here can be read and defended.
"""

from __future__ import annotations

import json
import math
import random
from bisect import bisect_left, insort
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from kestrel.atomic import write_atomically

COINS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
LAGS = (7, 30, 90)
VOL_DAYS = 30
HIDDEN = 8
DECAY = 0.001
LEARNING_RATE = 0.01
EPOCHS = 300
MEMBERS = 5
WINDOW = 730
HORIZON = 8
"""A row's week runs from the open of d+1 to the open of d+8: known once d+8 has opened."""
HIGH = 2 / 3
MIN_RANKED = 90
RESAMPLES = 2000
SEED = 0
T_BAR = -2.0
COIN_BREADTH = 2


# ---------- the network ----------


class Net:
    """One member: inputs -> 8 tanh units -> one linear output."""

    def __init__(self, inputs: int, seed: int) -> None:
        rng = np.random.default_rng(seed)
        self.w1 = rng.normal(0.0, 1 / math.sqrt(inputs), (inputs, HIDDEN))
        self.b1 = np.zeros(HIDDEN)
        self.w2 = rng.normal(0.0, 1 / math.sqrt(HIDDEN), HIDDEN)
        self.b2 = 0.0

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(np.tanh(x @ self.w1 + self.b1) @ self.w2 + self.b2)

    def loss(self, x: np.ndarray, y: np.ndarray) -> float:
        err = self.predict(x) - y
        return float(np.mean(err**2) + DECAY * (np.sum(self.w1**2) + np.sum(self.w2**2)))

    def fit(self, x: np.ndarray, y: np.ndarray, epochs: int = EPOCHS) -> None:
        """Full-batch Adam on mean squared error plus weight decay (biases not decayed)."""
        params = [self.w1, self.b1, self.w2, np.array([self.b2])]
        m = [np.zeros_like(p) for p in params]
        v = [np.zeros_like(p) for p in params]
        b1_, b2_, eps = 0.9, 0.999, 1e-8
        n = len(y)
        for step in range(1, epochs + 1):
            h = np.tanh(x @ self.w1 + self.b1)
            err = h @ self.w2 + self.b2 - y
            d_out = 2 * err / n
            g_w2 = h.T @ d_out + 2 * DECAY * self.w2
            g_b2 = np.array([d_out.sum()])
            d_h = np.outer(d_out, self.w2) * (1 - h**2)
            g_w1 = x.T @ d_h + 2 * DECAY * self.w1
            g_b1 = d_h.sum(axis=0)
            grads = [g_w1, g_b1, g_w2, g_b2]
            for i, (p, g) in enumerate(zip(params, grads, strict=True)):
                m[i] = b1_ * m[i] + (1 - b1_) * g
                v[i] = b2_ * v[i] + (1 - b2_) * g**2
                m_hat = m[i] / (1 - b1_**step)
                v_hat = v[i] / (1 - b2_**step)
                p -= LEARNING_RATE * m_hat / (np.sqrt(v_hat) + eps)
            self.b2 = float(params[3][0])


def ensemble(x: np.ndarray, y: np.ndarray, members: int = MEMBERS) -> list[Net]:
    nets = []
    for seed in range(members):
        net = Net(x.shape[1], seed)
        net.fit(x, y)
        nets.append(net)
    return nets


# ---------- one coin's days ----------


@dataclass(frozen=True)
class Day:
    day: date
    open: float
    close: float


def features(days: dict[date, Day], t: date) -> list[float] | None:
    """The note's 4 inputs at t's close, or None if a bar they need is missing."""
    now = days.get(t)
    if now is None:
        return None
    out = []
    for lag in LAGS:
        past = days.get(t - timedelta(days=lag))
        if past is None:
            return None
        out.append(math.log(now.close / past.close))
    rets = []
    for k in range(VOL_DAYS):
        a, b = days.get(t - timedelta(days=k + 1)), days.get(t - timedelta(days=k))
        if a is None or b is None:
            return None
        rets.append(math.log(b.close / a.close))
    mean = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
    if vol <= 0:
        return None
    out.append(math.log(vol))
    return out


def week(days: dict[date, Day], d: date) -> float | None:
    """log(open[d+8] / open[d+1]), or None if either bar is missing."""
    a, b = days.get(d + timedelta(days=1)), days.get(d + timedelta(days=HORIZON))
    if a is None or b is None:
        return None
    return math.log(b.open / a.open)


def volatility(days: dict[date, Day], t: date) -> float | None:
    f = features(days, t)
    return None if f is None else math.exp(f[-1])


@dataclass(frozen=True)
class Forecast:
    coin: str
    day: date
    doubt: float
    """The members' standard deviation, in units of the target's training-window sd."""
    mean: float
    """The members' mean forecast, as a log return."""
    vol: float
    outcome: float | None
    """The coin's next week; None if it isn't in the data (the last 8 days)."""
    holds: bool
    """trend-vol-target's target weight at t's close is above zero."""
    doubt_rank: float | None = None
    vol_rank: float | None = None


def month_starts(first: date, last: date) -> list[date]:
    out, m = [], date(first.year, first.month, 1)
    while m <= last:
        out.append(m)
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return out


def forecasts(coin: str, days: dict[date, Day], holds: dict[date, bool],
              members: int = MEMBERS) -> list[Forecast]:  # fmt: skip
    """Walk forward: refit on each month's first day, forecast that month's days."""
    ordered = sorted(days)
    valid = [t for t in ordered if features(days, t) is not None]
    if not valid:
        return []
    first_input = valid[0]
    out: list[Forecast] = []
    for start in month_starts(ordered[0], ordered[-1]):
        if start - timedelta(days=WINDOW) < first_input:
            continue  # the 730-day window isn't full of inputs yet
        inputs: list[list[float]] = []
        targets: list[float] = []
        d = start - timedelta(days=WINDOW)
        while d <= start - timedelta(days=HORIZON):
            row, target = features(days, d), week(days, d)
            if row is not None and target is not None:
                inputs.append(row)
                targets.append(target)
            d += timedelta(days=1)
        if len(targets) < MIN_RANKED:
            continue
        x = np.array(inputs)
        y = np.array(targets)
        mu, sd = x.mean(axis=0), x.std(axis=0)
        sd[sd == 0] = 1.0
        y_sd = float(y.std()) or 1.0
        nets = ensemble((x - mu) / sd, y / y_sd, members)
        nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
        t = start
        while t < nxt:
            f = features(days, t)
            if f is not None and t in days:
                z = (np.array([f]) - mu) / sd
                preds = np.array([net.predict(z)[0] for net in nets])
                mean = float(preds.mean()) * y_sd
                out.append(Forecast(coin, t, float(preds.std()), mean, math.exp(f[-1]),
                                    week(days, t), holds.get(t, False)))  # fmt: skip
            t += timedelta(days=1)
    return out


def ranked(fs: Sequence[Forecast]) -> list[Forecast]:
    """Each day's doubt and volatility as percentiles of the coin's earlier forecasts only
    (strictly before t), once 90 exist."""
    out = []
    doubts: list[float] = []
    vols: list[float] = []
    for f in sorted(fs, key=lambda f: f.day):
        if len(doubts) >= MIN_RANKED:
            dr = bisect_left(doubts, f.doubt) / len(doubts)
            vr = bisect_left(vols, f.vol) / len(vols)
            out.append(Forecast(f.coin, f.day, f.doubt, f.mean, f.vol, f.outcome, f.holds,
                                dr, vr))  # fmt: skip
        insort(doubts, f.doubt)
        insort(vols, f.vol)
    return out


# ---------- the tests ----------


def month_of(d: date) -> date:
    return date(d.year, d.month, 1)


def gap(fs: Sequence[Forecast]) -> float:
    """Mean outcome on high-doubt days minus mean on the rest."""
    high = [f.outcome for f in fs if f.outcome is not None and (f.doubt_rank or 0) >= HIGH]
    rest = [f.outcome for f in fs if f.outcome is not None and (f.doubt_rank or 0) < HIGH]
    if not high or not rest:
        return math.nan
    return sum(high) / len(high) - sum(rest) / len(rest)


def gap_interval(fs: Sequence[Forecast], resamples: int = RESAMPLES,
                 seed: int = SEED) -> tuple[float, float]:  # fmt: skip
    """95% interval of the gap, resampling calendar months (all their days, every coin)."""
    by_month: dict[date, list[Forecast]] = {}
    for f in fs:
        by_month.setdefault(month_of(f.day), []).append(f)
    keys = sorted(by_month)
    if not keys:
        return math.nan, math.nan
    rnd = random.Random(seed)
    gaps = []
    for _ in range(resamples):
        draw: list[Forecast] = []
        for _k in keys:
            draw.extend(by_month[keys[rnd.randrange(len(keys))]])
        g = gap(draw)
        if not math.isnan(g):
            gaps.append(g)
    if not gaps:
        return math.nan, math.nan
    gaps.sort()
    return gaps[int(0.025 * len(gaps))], gaps[int(0.975 * len(gaps)) - 1]


def clustered_ols(x: np.ndarray, y: np.ndarray, groups: Sequence[Any]
                  ) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """OLS coefficients and their t-statistics, standard errors clustered by group."""
    xtx_inv = np.linalg.inv(x.T @ x)
    beta = xtx_inv @ x.T @ y
    u = y - x @ beta
    k = x.shape[1]
    meat = np.zeros((k, k))
    idx: dict[Any, list[int]] = {}
    for i, g in enumerate(groups):
        idx.setdefault(g, []).append(i)
    for rows in idx.values():
        s = (x[rows] * u[rows, None]).sum(axis=0)
        meat += np.outer(s, s)
    g, n = len(idx), len(y)
    adjust = g / (g - 1) * (n - 1) / (n - k) if g > 1 else 1.0
    cov = adjust * xtx_inv @ meat @ xtx_inv
    se = np.sqrt(np.diag(cov))
    return beta, beta / se


def correlation(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) < 3:
        return math.nan
    return float(np.corrcoef(np.array(a), np.array(b))[0, 1])


@dataclass
class Result:
    sample: list[Forecast]
    """Ranked days the rule held the coin, with a known outcome."""
    every: list[Forecast]
    """Every ranked day with a known outcome (in the market or not)."""
    gap: float
    interval: tuple[float, float]
    by_coin: dict[str, float]
    halves: tuple[float, float]
    split: date | None
    doubt_coef: float
    doubt_t: float
    vol_coef: float
    vol_t: float
    tests: dict[str, bool] = field(default_factory=dict)

    @property
    def verdict(self) -> str:
        return "PROCEED" if self.tests and all(self.tests.values()) else "KILL"

    def calibration(self) -> float:
        """Correlation of doubt with the mean forecast's absolute error (every day)."""
        rows = [(f.doubt, abs(f.mean - f.outcome)) for f in self.every if f.outcome is not None]
        return correlation([r[0] for r in rows], [r[1] for r in rows])

    def forecast_skill(self) -> float:
        rows = [(f.mean, f.outcome) for f in self.every if f.outcome is not None]
        return correlation([r[0] for r in rows], [r[1] for r in rows])


def study(per_coin: dict[str, list[Forecast]]) -> Result:
    every = [f for fs in per_coin.values() for f in ranked(fs) if f.outcome is not None]
    sample = [f for f in every if f.holds]
    g = gap(sample)
    lo, hi = gap_interval(sample)
    by_coin = {c: gap([f for f in sample if f.coin == c]) for c in per_coin}
    dates = sorted(f.day for f in sample)
    split = dates[len(dates) // 2] if dates else None
    if split is not None:
        halves = (gap([f for f in sample if f.day < split]),
                  gap([f for f in sample if f.day >= split]))  # fmt: skip
    else:
        halves = (math.nan, math.nan)
    if len(sample) > 3:
        x: np.ndarray = np.array(
            [[1.0, f.doubt_rank or 0.0, f.vol_rank or 0.0] for f in sample], dtype=float
        )
        y = np.array([f.outcome for f in sample], dtype=float)
        beta, t = clustered_ols(x, y, [month_of(f.day) for f in sample])
        dc, dt, vc, vt = float(beta[1]), float(t[1]), float(beta[2]), float(t[2])
    else:
        dc = dt = vc = vt = math.nan
    r = Result(sample, every, g, (lo, hi), by_coin, halves, split, dc, dt, vc, vt)
    r.tests = {
        "1. High-doubt weeks worse, month-bootstrap 95% interval below zero": g < 0 and hi < 0,
        f"2. Worse on at least {COIN_BREADTH} of the {len(per_coin)} coins": sum(
            1 for v in by_coin.values() if v < 0
        )
        >= COIN_BREADTH,
        "3. Worse in both halves": halves[0] < 0 and halves[1] < 0,
        "4. Beyond volatility: doubt rank's coefficient below zero, clustered t <= -2": dc < 0
        and dt <= T_BAR,
    }
    return r


def _pct(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:+.2%}"


def format_result(r: Result, first: dict[str, date | None]) -> str:
    mark = {True: "pass", False: "FAIL"}
    lo, hi = r.interval
    months = len({month_of(f.day) for f in r.sample})
    lines = [
        "Ensemble doubt and trend-vol-target's weeks  ·  BTC, ETH, SOL daily, before the holdout",
        "",
        f"  Sample: {len(r.sample)} days the rule held the coin ({months} months), "
        f"of {len(r.every)} ranked days with a known week",
    ]  # fmt: skip
    for c in COINS:
        if c in r.by_coin:
            n = sum(1 for f in r.sample if f.coin == c)
            start = first.get(c)
            lines.append(f"    {c}: {n} days from {start or 'n/a'}; gap {_pct(r.by_coin[c])}")
    lines += [
        "",
        f"  Gap (high doubt minus the rest, next week): {_pct(r.gap)}, 95% interval "
        f"[{_pct(lo)}, {_pct(hi)}]",
        f"  Halves (split {r.split}): {_pct(r.halves[0])} then {_pct(r.halves[1])}",
        f"  Regression on doubt rank and vol rank: doubt {r.doubt_coef:+.4f} (t {r.doubt_t:+.2f}), "
        f"vol {r.vol_coef:+.4f} (t {r.vol_t:+.2f})",
        "",
        "  Tests:",
    ]  # fmt: skip
    lines += [f"    {mark[ok]:4}  {name}" for name, ok in r.tests.items()]
    lines += [
        "",
        "  Information only:",
        "    Doubt vs the mean forecast's absolute error (every day): correlation "
        f"{r.calibration():+.3f}",
        f"    Mean forecast vs the outcome (every day): correlation {r.forecast_skill():+.3f}",
        f"    Gap on every ranked day (in the market or not): {_pct(gap(r.every))}",
        "",
        f"  Verdict: {r.verdict}",
    ]  # fmt: skip
    if r.verdict == "KILL" and r.gap < 0 and not hi < 0:
        lines.append(
            "  (The gap points the predicted way but its interval includes zero: too weak to tell.)"
        )
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    doc: dict[str, Any] = {
        "name": "ensemble-doubt",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "tests": r.tests,
        "sample_days": len(r.sample),
        "gap": r.gap,
        "interval": list(r.interval),
        "by_coin": r.by_coin,
        "halves": list(r.halves),
        "doubt_coef": r.doubt_coef,
        "doubt_t": r.doubt_t,
        "vol_coef": r.vol_coef,
        "vol_t": r.vol_t,
        "calibration": r.calibration(),
        "forecast_skill": r.forecast_skill(),
        "report": report,
    }
    target = Path(data_dir) / "studies" / "ensemble-doubt.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2, default=str)))
    return target
