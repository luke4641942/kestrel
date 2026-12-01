"""A holdout test over several coins in one recorded run (note
does-the-btc-regime-rule-pass-a-holdout-year-on, v1).

The one-coin holdout test (kestrel.validation.holdout) scores a strategy on one coin against
holding it. A note may instead fix a list of coins and a rival strategy in advance; this runs
both on each coin over the same days and judges the note's two counts:

- A: the strategy passes the holdout edge rule (and the 50% drawdown limit) on at least
  ``need`` coins; a coin it never held in the year counts as a fail ("never in");
- B: the strategy's return beats the rival's on at least ``need`` coins.

A coin with a missing day runs on its latest unbroken history; one that can't be scored
counts as a fail in both, and is listed. The record is written before any result is shown
(``<data>/holdout/<note>.json``, the same log as the one-coin test) and refuses a second
run. Holdout runs are never trials.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from kestrel.atomic import write_atomically
from kestrel.validation import rules
from kestrel.validation.holdout import HoldoutLog, HoldoutResult


@dataclass(frozen=True)
class Plan:
    strategy: str
    rival: str
    coins: tuple[str, ...]
    warmup_start: datetime
    start: datetime
    end: datetime
    """Exclusive."""
    need: int
    also_without: tuple[str, ...] = ()
    """Coins left out of a second, information-only count."""


PLANS: dict[str, Plan] = {
    "does-the-btc-regime-rule-pass-a-holdout-year-on": Plan(
        strategy="btc-regime-trend",
        rival="trend-vol-target",
        coins=tuple(
            f"{c}USDT"
            for c in ("BNB", "DOGE", "ZEC", "ENA", "LINK", "PEPE", "TAO", "LTC", "CAKE", "PENGU")
        ),
        warmup_start=datetime(2025, 6, 1, tzinfo=UTC),
        start=datetime(2025, 11, 1, tzinfo=UTC),
        end=datetime(2026, 11, 1, tzinfo=UTC),
        need=6,
        also_without=("BNBUSDT", "DOGEUSDT", "LINKUSDT", "LTCUSDT"),
    )
}
"""Each note's coins and counts, exactly as frozen in the note."""


@dataclass(frozen=True)
class CoinResult:
    symbol: str
    mine: HoldoutResult | None
    rival: HoldoutResult | None
    problem: str | None = None
    first_bar: datetime | None = None
    """Where the run started, when a gap moved it later than the plan's warm-up."""

    @property
    def never_in(self) -> bool:
        return self.mine is not None and self.mine.exposure == 0

    @property
    def a(self) -> bool:
        return self.mine is not None and not self.never_in and self.mine.passes

    @property
    def b(self) -> bool:
        return (
            self.mine is not None
            and self.rival is not None
            and self.mine.mine.total_return > self.rival.mine.total_return
        )


@dataclass
class Result:
    plan: Plan
    coins: list[CoinResult]

    def count(self, test: str, without: tuple[str, ...] = ()) -> int:
        return sum(getattr(c, test) for c in self.coins if c.symbol not in without)

    @property
    def passes(self) -> bool:
        return self.count("a") >= self.plan.need and self.count("b") >= self.plan.need


def latest_unbroken(bars: pl.DataFrame, step: timedelta) -> pl.DataFrame:
    """The bars after the last gap of a bar or more (the whole frame if there is none)."""
    times = bars["open_time"].to_list()
    cut = 0
    for i in range(1, len(times)):
        if times[i] - times[i - 1] > step:
            cut = i
    return bars.slice(cut)


def run(
    plan: Plan,
    load: Callable[[str, str], pl.DataFrame],
    test: Callable[[str, str, pl.DataFrame], HoldoutResult],
) -> Result:
    """``load(strategy, symbol)``: the coin's daily bars from the warm-up start to the end,
    with that strategy's features; ``test(strategy, symbol, bars)``: its holdout test."""
    out: list[CoinResult] = []
    for symbol in plan.coins:
        try:
            runs: dict[str, HoldoutResult] = {}
            first: datetime | None = None
            for key in (plan.strategy, plan.rival):
                bars = load(key, symbol)
                whole = latest_unbroken(bars, timedelta(days=1))
                if whole.height < bars.height:
                    first = whole["open_time"].min()  # type: ignore[assignment]
                if whole.is_empty() or whole["open_time"].min() >= plan.start:  # type: ignore[operator]
                    raise ValueError("no unbroken history from before the scored year")
                runs[key] = test(key, symbol, whole)
            out.append(CoinResult(symbol, runs[plan.strategy], runs[plan.rival], None, first))
        except ValueError as e:
            out.append(CoinResult(symbol, None, None, str(e)))
    return Result(plan, out)


def record(log: HoldoutLog, slug: str, version: int, result: Result) -> Path:
    """Written before the result is shown; refuses a second run of the same note."""
    if log.used(slug):
        raise ValueError(f"{slug} has already used the holdout; it is used once")

    def coin(c: CoinResult) -> dict[str, Any]:
        return {
            "symbol": c.symbol,
            "problem": c.problem,
            "first_bar": c.first_bar,
            "mine": asdict(c.mine) if c.mine else None,
            "rival": asdict(c.rival) if c.rival else None,
            "never_in": c.never_in,
            "a": c.a,
            "b": c.b,
        }

    doc = {
        "research": slug,
        "version": version,
        "recorded_at": datetime.now(UTC).isoformat(),
        "kind": "coins",
        "plan": asdict(result.plan),
        "coins": [coin(c) for c in result.coins],
        "a": result.count("a"),
        "b": result.count("b"),
        "passes": result.passes,
    }
    log.root.mkdir(parents=True, exist_ok=True)
    target = log.root / f"{slug}.json"
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2, default=str)))
    return target


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.1%}"


def _num(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def format_result(r: Result) -> str:
    p = r.plan
    lines = [
        f"HOLDOUT TEST  ·  {p.strategy} on {len(p.coins)} coins, against holding and "
        f"{p.rival}  ·  {p.start:%Y-%m-%d} to {p.end:%Y-%m-%d} (exclusive)",
        "",
        f"  {'coin':<6} {'return':>8} {'Sharpe':>7} {'worst DD':>9} {'exp.':>5} "
        f"{'held':>8} {'held@exp':>9} {p.rival:>17} {'A':>5} {'B':>5}",
    ]
    for c in r.coins:
        name = c.symbol.removesuffix("USDT")
        if c.mine is None or c.rival is None:
            lines.append(f"  {name:<6} not scored: {c.problem} (fails A and B)")
            continue
        m = c.mine
        mark_a = "never" if c.never_in else ("pass" if c.a else "FAIL")
        lines.append(
            f"  {name:<6} {_pct(m.mine.total_return):>8} {_num(m.mine.sharpe):>7} "
            f"{m.mine.max_drawdown:>9.1%} {m.exposure:>5.0%} {_pct(m.held.total_return):>8} "
            f"{_pct(m.matched_return):>9} {_pct(c.rival.mine.total_return):>17} {mark_a:>5} "
            f"{'pass' if c.b else 'FAIL':>5}"
        )
        if c.first_bar is not None:
            lines.append(
                f"         (a gap: run from {c.first_bar:%Y-%m-%d}, its latest unbroken history)"
            )
    a, b, n = r.count("a"), r.count("b"), len(p.coins)
    lines += [
        "",
        f"  A. Beats holding (the holdout edge rule, drawdown within 50%): {a} of {n} "
        f"({p.need} needed): {'PASS' if a >= p.need else 'FAIL'}",
        f"  B. Beats {p.rival} on return: {b} of {n} ({p.need} needed): "
        f"{'PASS' if b >= p.need else 'FAIL'}",
        "",
        f"  Verdict: {'PASSES' if r.passes else 'FAILS'} the holdout test"
        + (" (support beyond ETH and SOL, not proof)." if r.passes else "."),
        "",
        "  Reported, deciding nothing:",
    ]
    scored = [c for c in r.coins if c.mine is not None and c.rival is not None]
    if scored:
        never = [c.symbol.removesuffix("USDT") for c in scored if c.never_in]
        lines.append(f"    Never in during the year: {', '.join(never) if never else 'none'}")

        def mean(f: Callable[[CoinResult], float]) -> float:
            return statistics.fmean(f(c) for c in scored)

        lines.append(
            f"    Equal-weight book over the {len(scored)} scored coins: {p.strategy} "
            f"{_pct(mean(lambda c: c.mine.mine.total_return))}, holding "  # type: ignore[union-attr]
            f"{_pct(mean(lambda c: c.mine.held.total_return))}, {p.rival} "  # type: ignore[union-attr]
            f"{_pct(mean(lambda c: c.rival.mine.total_return))}"  # type: ignore[union-attr]
        )
    if p.also_without:
        left = len(p.coins) - len(p.also_without)
        names = ", ".join(s.removesuffix("USDT") for s in p.also_without)
        lines.append(
            f"    Without {names}: A {r.count('a', p.also_without)} of {left}, "
            f"B {r.count('b', p.also_without)} of {left}"
        )
    lines.append(
        "    A falling year flatters a rule that steps aside; B asks it to beat another rule "
        "that does too."
    )
    return "\n".join(lines)


def as_rows(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """A recorded test as one-coin holdout records (the shape kestrel.validation.holdout
    writes), one per scored coin: how the API lists it. A coin's ``passes`` is count A's
    (a coin never in fails it); unscored coins are left out. A study's holdout record lists
    nothing (it isn't a strategy test), though the funnel still counts it as a use."""
    if doc.get("kind") == "study":
        return []  # a study's one read of the holdout (e.g. tag_short_2): no strategy to list
    if doc.get("kind") != "coins":
        return [doc]
    out = []
    for c in doc["coins"]:
        mine = c.get("mine")
        if mine is None:
            continue
        held, own = mine["held"], mine["mine"]
        falling = held["sharpe"] is None or held["sharpe"] <= 0
        edge = (
            own["total_return"] > mine["matched_return"]
            if falling
            else own["sharpe"] is not None and own["sharpe"] >= (held["sharpe"] or 0.0)
        )
        out.append(
            {
                "research": doc["research"],
                "version": doc["version"],
                "recorded_at": doc["recorded_at"],
                **mine,
                "falling_year": falling,
                "edge_passes": edge,
                "drawdown_passes": own["max_drawdown"] >= -rules.MAX_DRAWDOWN,
                "passes": bool(c["a"]),
            }
        )
    return out
