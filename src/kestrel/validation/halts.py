"""Halt odds: how likely each paper account is to trip its [risk] limits, before it does.

A halt is a prompt to look, not a verdict (docs/rules.md), and some strategies cross the
limits in their own backtests. This says in advance whether a halt would be expected or a
surprise (Luke, 2026-12-01; information only: changing a limit or sizing from it is a note).

For one account: its research backtest's daily returns (the decay check's reference, the
same strategy, settings and market from 2020-01 to the holdout), resampled into paths in
circular blocks of about n^(1/3) days (as the decay check). Each path starts at a mark of 1
and applies the live checks (kestrel.execution.safety.check_mark) to each daily mark: a fall
of more than ``max_daily_loss`` since the last mark, or more than ``max_drawdown`` below the
peak of the marks so far. Reported: the share of paths that halt within the horizon, by
which limit; how often the backtest itself would have halted; and, as a cross-check, the
textbook chance a drifting random walk ever falls ``max_drawdown`` below its start,
exp(-2 mu L / sigma^2) on log equity (mu and sigma of daily log returns, L = -ln(1 - D)).
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

HORIZON = 365
RESAMPLES = 5000
SEED = 20261201


@dataclass(frozen=True)
class Breaches:
    daily: bool
    drawdown: bool
    worst_drawdown: float


def walk(returns: Sequence[float], max_daily_loss: float, max_drawdown: float) -> Breaches:
    """The live checks on a path of daily returns from a first mark of 1."""
    equity = peak = 1.0
    daily = drawdown = False
    worst = 0.0
    for r in returns:
        previous = equity
        equity *= 1 + r
        if previous > 0 and equity < previous * (1 - max_daily_loss):
            daily = True
        peak = max(peak, equity)
        worst = max(worst, 1 - equity / peak)
        if equity < peak * (1 - max_drawdown):
            drawdown = True
    return Breaches(daily, drawdown, worst)


@dataclass(frozen=True)
class HaltOdds:
    days: int
    """The backtest's daily returns resampled."""
    horizon: int
    any: float
    """Share of paths that halt within the horizon (either limit)."""
    daily: float
    drawdown: float
    median_worst: float
    """The median path's worst drawdown within the horizon."""
    history: Breaches
    """The backtest itself, start to end."""
    ever_below: float | None
    """Textbook chance of ever falling max_drawdown below the start (None: no variance)."""


def paths(
    returns: Sequence[float], days: int, *, resamples: int = RESAMPLES, seed: int = SEED
) -> list[list[float]]:
    n = len(returns)
    block = max(1, round(n ** (1 / 3)))
    rng = random.Random(seed)
    out = []
    for _ in range(resamples):
        path: list[float] = []
        while len(path) < days:
            start = rng.randrange(n)
            path.extend(returns[(start + i) % n] for i in range(block))
        out.append(path[:days])
    return out


def ever_below(returns: Sequence[float], max_drawdown: float) -> float | None:
    logs = [math.log(1 + r) for r in returns if r > -1]
    if len(logs) < 2:
        return None
    mu, var = statistics.fmean(logs), statistics.variance(logs)
    if var == 0:
        return None
    if mu <= 0:
        return 1.0
    return math.exp(-2 * mu * -math.log(1 - max_drawdown) / var)


def odds(
    returns: Sequence[float],
    max_daily_loss: float,
    max_drawdown: float,
    *,
    horizon: int = HORIZON,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> HaltOdds:
    if len(returns) < 2:
        raise ValueError("the backtest needs at least 2 daily returns")
    walked = [
        walk(p, max_daily_loss, max_drawdown)
        for p in paths(returns, horizon, resamples=resamples, seed=seed)
    ]
    n = len(walked)
    return HaltOdds(
        days=len(returns),
        horizon=horizon,
        any=sum(w.daily or w.drawdown for w in walked) / n,
        daily=sum(w.daily for w in walked) / n,
        drawdown=sum(w.drawdown for w in walked) / n,
        median_worst=statistics.median(w.worst_drawdown for w in walked),
        history=walk(returns, max_daily_loss, max_drawdown),
        ever_below=ever_below(returns, max_drawdown),
    )


def format_odds(rows: list[tuple[str, str, HaltOdds | str]], daily: float, dd: float) -> str:
    lines = [
        f"Halt odds  ·  the [risk] limits: a fall over {daily:.0%} between daily marks, or "
        f"over {dd:.0%} below the peak  ·  each account's backtest (2020-01 to the holdout) "
        f"resampled in blocks, {RESAMPLES:,} paths",
        "",
        f"  {'account':<9} {'strategy':<22} {'halt in 1y':>10} {'daily':>7} {'drawdown':>9} "
        f"{'median DD':>10} {'backtest':>16} {'ever -50%':>10}",
    ]
    for name, strategy, o in rows:
        if isinstance(o, str):
            lines.append(f"  {name:<9} {strategy:<22} {o}")
            continue
        hist = (
            "both"
            if o.history.daily and o.history.drawdown
            else "daily"
            if o.history.daily
            else "drawdown"
            if o.history.drawdown
            else "never"
        )
        ever = "n/a" if o.ever_below is None else f"{o.ever_below:.0%}"
        lines.append(
            f"  {name:<9} {strategy:<22} {o.any:>10.0%} {o.daily:>7.0%} {o.drawdown:>9.0%} "
            f"{-o.median_worst:>10.0%} {hist + f' ({-o.history.worst_drawdown:.0%})':>16} "
            f"{ever:>10}"
        )
    lines += [
        "",
        "  halt in 1y: share of 1-year paths that trip either limit (daily, drawdown: each).",
        "  median DD: the median path's worst drawdown in the year. backtest: which limits the",
        "  backtest itself crossed, with its worst drawdown. ever -50%: the textbook chance a",
        "  random walk with the backtest's drift and volatility ever falls 50% below its start.",
        "  Information only: a halt in an account with high odds is expected; resume once it",
        "  matches its model replay (docs/rules.md).",
    ]
    return "\n".join(lines)
