"""The go-live rule: may a paper account trade real money?

Note go-live-rule-for-real-money v1 (frozen 2026-12-03, before any paper result was read)
fixes every number here. One candidate, pursued-mix (account ``pmix``); four gates, judged
at its 395th paper day. A pass means "trades as modelled and not falsified", never "proven":
every pursued strategy fails the luck test, and a year's Sharpe has a standard error near 1.

1. Execution: the account's decisions match its sim model replay on every day; every halt
   was resumed (``kestrel paper resume`` needs a reason, so each is explained); at most
   ``MAX_MISSED`` of the days were missed.
2. Not decayed: the decay check (kestrel.validation.decay, unchanged) at each review in
   ``REVIEWS``, on the replay's first that-many daily returns. A flag at 90 or 182 days ends
   the candidacy unless a reason is recorded (``kestrel paper clear-flag``) before the next
   review is due; a flag at 395 days fails.
3. The edge is still there: the replay's Sharpe less its coins' Sharpe held, over the paper
   days, against the 5th percentile of the same gap on the backtest's paths of the same
   length (circular blocks drawn on the same days for both series, as the decay check
   draws them). Holding "at the strategy's exposure" has the same Sharpe as holding in full
   (a constant scale), so the gap uses holding's Sharpe directly. A basket's coins are held
   equally, rebalanced daily.
4. Costs: the cost model's figure per fill on the paper days (from the replay, at the
   prices the account decided on) at most ``COST_LIMIT`` times the backtest's own average.
   The note says only "within the backtest's cost model"; this reading, fixed in code
   before any verdict, uses the same 2x as its live stop rule. Real slippage is not
   measurable on testnet and is the first live stage's job.

Before the 395th day the verdict is "pending" unless a gate has already failed. Nothing here
trades, halts or changes a decision.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

import polars as pl

from kestrel.execution.tracking import Tracking
from kestrel.validation.decay import RESAMPLES, SEED, sharpe, sharpe_band

NOTE = "go-live-rule-for-real-money"
CANDIDATE = "pmix"
REVIEWS = (90, 182, 395)
VERDICT_DAYS = REVIEWS[-1]
MAX_MISSED = 0.10
PERCENTILE = 5
COST_LIMIT = 2
CLEARANCES = "go-live.jsonl"

Status = Literal["pass", "fail", "pending"]


@dataclass(frozen=True)
class Gate:
    name: str
    status: Status
    detail: str


@dataclass(frozen=True)
class Review:
    days: int
    sharpe: float
    floor: float
    flagged: bool
    cleared: str | None
    """The recorded reason, if a flag was cleared in time."""


@dataclass(frozen=True)
class GoLive:
    account: str
    days: int
    gates: list[Gate]
    reviews: list[Review] = field(default_factory=list)

    @property
    def verdict(self) -> Status:
        if any(g.status == "fail" for g in self.gates):
            return "fail"
        if self.days < VERDICT_DAYS or any(g.status == "pending" for g in self.gates):
            return "pending"
        return "pass"


# ---------- clearances ----------


def clearances(account_dir: Path) -> dict[int, tuple[datetime, str]]:
    """Recorded false-alarm reasons, by review day: (when recorded, why)."""
    path = account_dir / CLEARANCES
    if not path.exists():
        return {}
    found: dict[int, tuple[datetime, str]] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            e = json.loads(line)
            found[int(e["review"])] = (datetime.fromisoformat(e["at"]), str(e["reason"]))
    return found


def clear_flag(account_dir: Path, review: int, reason: str, at: datetime) -> None:
    """Record why a decay flag at ``review`` days was a false alarm (append-only)."""
    if review not in REVIEWS[:-1]:
        raise ValueError(f"only the {REVIEWS[0]}- and {REVIEWS[1]}-day flags can be cleared")
    if not reason.strip():
        raise ValueError("record why the flag was a false alarm")
    if review in clearances(account_dir):
        raise ValueError(f"the {review}-day flag already has a recorded reason")
    with (account_dir / CLEARANCES).open("a") as f:
        f.write(json.dumps({"review": review, "at": at.isoformat(), "reason": reason.strip()}))
        f.write("\n")


# ---------- the gates ----------


def execution(t: Tracking, events: Sequence[dict[str, Any]], final: bool) -> Gate:
    """Gate 1. ``final``: the verdict day has come (an open halt then fails)."""
    days = len(t.days)
    if t.decision_mismatches:
        return Gate(
            "execution", "fail", f"{t.decision_mismatches} decisions differ from the replay"
        )
    missed = t.missed / days if days else 0.0
    open_halt: str | None = None
    halts = 0
    for e in events:
        if e["type"] == "halt":
            open_halt, halts = str(e["reason"]), halts + 1
        elif e["type"] == "resume":
            open_halt = None
    detail = (
        f"decisions match on all {days} days; {t.missed} missed ({missed:.0%}, limit "
        f"{MAX_MISSED:.0%}); {halts} halt(s)"
    )
    if final and missed > MAX_MISSED:
        return Gate("execution", "fail", detail)
    if open_halt is not None:
        return Gate(
            "execution", "fail" if final else "pending", f"{detail}, halted now: {open_halt}"
        )
    if not final:
        return Gate("execution", "pending", detail)
    return Gate("execution", "pass", detail)


def decay_reviews(
    returns: Sequence[float],
    reference: Sequence[float],
    trade_from: datetime,
    cleared: dict[int, tuple[datetime, str]],
    now: datetime,
) -> tuple[Gate, list[Review]]:
    """Gate 2: the decay check at each review reached so far."""
    reviews: list[Review] = []
    status: Status = "pass"
    notes: list[str] = []
    for i, days in enumerate(REVIEWS):
        if len(returns) < days:
            status = "pending" if status == "pass" else status
            break
        floor, _ = sharpe_band(reference, days)
        got = sharpe(returns[:days])
        flagged = got < floor
        reason: str | None = None
        if flagged and days != VERDICT_DAYS:
            deadline = trade_from + timedelta(days=REVIEWS[i + 1])
            when = cleared.get(days)
            if when is not None and when[0] < deadline:
                reason = when[1]
            elif now >= deadline:
                status = "fail"
                notes.append(f"{days}-day flag not cleared before {deadline:%Y-%m-%d}")
            else:
                status = "pending" if status == "pass" else status
                notes.append(f"{days}-day flag: clear it before {deadline:%Y-%m-%d} or it fails")
        elif flagged:
            status = "fail"
            notes.append(f"{days}-day flag")
        reviews.append(Review(days, got, floor, flagged, reason))
    shown = ", ".join(
        f"{r.days}d {r.sharpe:.2f} vs {r.floor:.2f}" + (" (flag cleared)" if r.cleared else "")
        for r in reviews
    )
    detail = "; ".join(x for x in [shown or f"no review yet ({len(returns)} days)", *notes] if x)
    return Gate("not decayed", status, detail), reviews


def held_returns(prices: pl.DataFrame, bars: Sequence[datetime]) -> list[float | None]:
    """Each coin in ``prices`` (open_time, symbol, close) held equally, rebalanced at each
    bar: the return from one bar's close to the next's. None where no coin has both."""
    closes: dict[datetime, dict[str, float]] = {}
    for t, sym, c in prices.select("open_time", "symbol", "close").iter_rows():
        closes.setdefault(t, {})[sym] = float(c)
    out: list[float | None] = []
    for a, b in pairwise(bars):
        ca, cb = closes.get(a, {}), closes.get(b, {})
        both = [cb[s] / ca[s] - 1 for s in ca if s in cb and ca[s] > 0]
        out.append(sum(both) / len(both) if both else None)
    return out


def paired(
    strategy: Sequence[float], held: Sequence[float | None]
) -> tuple[list[float], list[float]]:
    """The days both series have, in order."""
    kept = [(s, h) for s, h in zip(strategy, held, strict=True) if h is not None]
    return [s for s, _ in kept], [h for _, h in kept]


def gap_band(
    strategy: Sequence[float],
    held: Sequence[float],
    days: int,
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> tuple[float, float]:
    """(the PERCENTILEth percentile, the median) of Sharpe(strategy) - Sharpe(held) over
    ``days``-day paths, each path's blocks drawn on the same days for both."""
    n = len(strategy)
    if n < 2 or days < 2 or len(held) != n:
        raise ValueError("the two series need the same length, at least 2 days")
    block = max(1, round(n ** (1 / 3)))
    rng = random.Random(seed)
    found: list[float] = []
    for _ in range(resamples):
        idx: list[int] = []
        while len(idx) < days:
            start = rng.randrange(n)
            idx.extend((start + i) % n for i in range(block))
        idx = idx[:days]
        found.append(sharpe([strategy[i] for i in idx]) - sharpe([held[i] for i in idx]))
    found.sort()

    def at(q: float) -> float:
        return found[min(len(found) - 1, int(q / 100 * len(found)))]

    return at(PERCENTILE), at(50)


def edge(
    strategy: Sequence[float],
    held: Sequence[float],
    reference: Callable[[], tuple[Sequence[float], Sequence[float]]],
    final: bool,
) -> Gate:
    """Gate 3. ``reference`` (the backtest's paired daily returns) runs only when needed."""
    if len(strategy) < REVIEWS[0]:
        return Gate("edge", "pending", f"too early ({len(strategy)} days)")
    ref_s, ref_h = reference()
    floor, median = gap_band(ref_s, ref_h, len(strategy))
    gap = sharpe(strategy) - sharpe(held)
    detail = (
        f"Sharpe {sharpe(strategy):.2f} less holding's {sharpe(held):.2f} = {gap:+.2f}, against "
        f"the backtest's {PERCENTILE}th percentile {floor:+.2f} (median {median:+.2f})"
    )
    if gap < floor:
        return Gate("edge", "fail" if final else "pending", detail + ("" if final else ": below"))
    return Gate("edge", "pass" if final else "pending", detail)


def costs(t: Tracking, backtest_bps: float | None, final: bool) -> Gate:
    """Gate 4: the model's cost per fill on the paper days against the backtest's."""
    paper = t.mean_cost(expected=True)
    if paper is None or backtest_bps is None:
        return Gate("costs", "pending", "no fills to compare yet")
    limit = COST_LIMIT * backtest_bps
    detail = (
        f"model cost {float(paper):.1f} bps a fill on paper, backtest {backtest_bps:.1f} "
        f"(limit {limit:.1f})"
    )
    if float(paper) > limit:
        return Gate("costs", "fail" if final else "pending", detail)
    return Gate("costs", "pass" if final else "pending", detail)


def backtest_cost_bps(fills: Sequence[Any]) -> float | None:
    """The backtest's average cost per fill (fees, spread, impact), in bps of the order."""
    found = [
        float(f.fill.total_cost / (f.fill.quantity * f.fill.reference_price)) * 10_000
        for f in fills
        if f.fill.quantity * f.fill.reference_price > 0
    ]
    return sum(found) / len(found) if found else None


def daily_pairs(equity: pl.DataFrame, prices: pl.DataFrame) -> tuple[list[float], list[float]]:
    """A backtest's daily returns (marks at ``close_time``) paired with holding its coins
    over the same days (bars open a day before their close)."""
    marks = equity.sort("close_time")
    values = [float(x) for x in marks["equity"]]
    bars = [t - timedelta(days=1) for t in marks["close_time"]]
    rets = [b / a - 1 if a > 0 else 0.0 for a, b in pairwise(values)]
    return paired(rets, held_returns(prices, bars))


def model_pairs(t: Tracking, prices: pl.DataFrame) -> tuple[list[float], list[float]]:
    """The model replay's daily returns paired with holding its coins over the same days."""
    equity = [float(d.expected) for d in t.days]
    rets = [b / a - 1 if a > 0 else 0.0 for a, b in pairwise(equity)]
    return paired(rets, held_returns(prices, [d.bar for d in t.days]))


def format_golive(g: GoLive) -> str:
    head = f"GO-LIVE CHECK  ·  {g.account}  ·  {g.days} of {VERDICT_DAYS} paper days"
    lines = [head, ""]
    if g.account != CANDIDATE:
        lines += [f"  Not the candidate ({CANDIDATE}) under {NOTE}: information only.", ""]
    for i, gate in enumerate(g.gates, 1):
        lines.append(f"  Gate {i}, {gate.name}: {gate.status.upper()}  {gate.detail}")
    word = {"pass": "PASSES", "fail": "FAILS", "pending": "PENDING"}[g.verdict]
    lines += [
        "",
        f"  Verdict: {word}"
        + {
            "pass": ": may go live at 330 USDT, labelled not a proven edge (after the personal "
            "trading check)",
            "fail": ": nothing goes live under this note",
            "pending": f" (judged at day {VERDICT_DAYS})",
        }[g.verdict],
    ]
    return "\n".join(lines)
