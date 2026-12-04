"""Cash-and-carry on OKX's retail perps (note cash-and-carry-on-okx-s-retail-perps).

The rule of findings 17's note, unchanged: BTC, ETH and SOL each get a third of equity. At
each Sunday close, a coin whose last 21 funding settlements averaged above zero is hedged
for the week: spot long S and swap short S, S = 2/3 of its third (the rest is the swap's
margin at 2:1); otherwise that third is cash.

What this version changes, toward OKX's retail terms:
- Both legs are priced on OKX's own daily candles (open to the next Monday's open), so the
  basis is modelled: a held week earns S x (spot return - swap return) plus the funding
  settled from Monday 00:00 to the next Monday 00:00.
- Funding is OKX's wherever its archive has a settlement (from 2021-09, with a gap from
  2021-10 to mid 2022-01); Binance's at every other settlement hour, flagged: the share of
  held settlements from each source is reported.
- The swap's margin is apart from the spot (separate OKX entities): if a week's swap high
  reaches 1.45x its Monday open, the short is called and both legs pay a round trip twice
  (closed and reopened), as in the original.
- OKX's regular-tier taker fees, 10 bps spot and 5 bps swap, plus kestrel's half-spread
  band on each leg, each time a hedge opens or closes; hedges under OKX's minimum swap size
  are counted as refused (and not held).
- A coin without OKX prices for a week (SOL's swap lists 2021-01-22) is in cash that week.

Weekly fractions are reset each week at no cost, as in the original.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import numpy as np
import polars as pl

from kestrel.studies.shorting import (
    MARGIN_CALL,
    STABLECOIN_YIELD,
    YEARS,
    growth,
    max_drawdown,
    p_positive,
)

NOTE = "cash-and-carry-on-okx-s-retail-perps"
IMPLEMENTATION = "study:cash-and-carry-okx"
COINS = ("BTC", "ETH", "SOL")
SPOT_FEE = 0.0010
SWAP_FEE = 0.0005
CONTRACT = {"BTC": 0.01, "ETH": 0.1, "SOL": 1.0}
"""Coins per swap contract (OKX's ctVal)."""
MIN_CONTRACTS = 0.01
SETTLEMENTS = 21
DEFAULT_BAND = 0.0015
CASH = 330.0


def spot_inst(coin: str) -> str:
    return f"{coin}-USDT"


def swap_inst(coin: str) -> str:
    return f"{coin}-USDT-SWAP"


@dataclass(frozen=True)
class Leg:
    """One coin's inputs: OKX daily candles (open_time, open, high, close) for spot and swap,
    its funding settlements (time, rate) from each source, and its half-spread band by day."""

    spot: pl.DataFrame
    swap: pl.DataFrame
    okx_funding: pl.DataFrame
    binance_funding: pl.DataFrame
    band: Mapping[date, float]


def settlements(leg: Leg, source: str = "okx") -> pl.DataFrame:
    """(time, rate, okx): OKX's settlements wherever its archive has them, Binance's at every
    other settlement hour (before OKX's archive starts, and in its gaps: 2021-10 to mid
    2022-01) ("okx"); or Binance's throughout ("binance")."""
    binance = leg.binance_funding.select("time", "rate").with_columns(okx=pl.lit(False))
    if source == "binance" or leg.okx_funding.is_empty():
        return binance.sort("time")
    okx = leg.okx_funding.select("time", "rate").with_columns(okx=pl.lit(True))
    slot = pl.col("time").dt.truncate("1h")
    covered = okx.select(slot.alias("_slot")).unique()
    fill = binance.with_columns(_slot=slot).join(covered, on="_slot", how="anti").drop("_slot")
    return pl.concat([fill, okx]).sort("time")


@dataclass
class CarryOkx:
    weeks: int
    first: date
    last: date
    returns: np.ndarray
    mean_weekly: float
    p: float
    annual: float
    years: dict[int, float]
    max_drawdown: float
    trades: int
    margin_calls: int
    refused: int
    held_share: dict[str, float]
    funding: float
    """Funding earned, summed over weeks (fractions of equity)."""
    basis: float
    """Spot return less swap return on held weeks, summed (fractions of equity)."""
    costs: float
    okx_share: float
    """Share of the settlements earned on held weeks that are OKX's own."""
    unpriced_weeks: dict[str, int]
    tests: dict[str, bool] = field(default_factory=dict)

    @property
    def passes(self) -> bool:
        return all(self.tests.values())


def _by_day(frame: pl.DataFrame) -> dict[date, tuple[float, float, float]]:
    return {
        t.date(): (o, h, c)
        for t, o, h, c in frame.select("open_time", "open", "high", "close").iter_rows()
    }


def simulate(
    legs: Mapping[str, Leg],
    start: datetime,
    end: datetime,
    source: str = "okx",
    cash: float = CASH,
) -> CarryOkx:
    """The rule over weeks whose Monday opens are in [start, end) and whose next Monday
    open is before ``end``."""
    coins = list(legs)
    m = len(coins)
    spot = {c: _by_day(legs[c].spot) for c in coins}
    swap = {c: _by_day(legs[c].swap) for c in coins}
    settle = {c: settlements(legs[c], source) for c in coins}
    first_monday = start.date() + timedelta(days=(1 - start.isoweekday()) % 7)
    mondays = []
    d = first_monday
    while d + timedelta(days=7) < end.date():
        mondays.append(d)
        d += timedelta(days=7)
    held = dict.fromkeys(coins, False)
    held_weeks = dict.fromkeys(coins, 0)
    unpriced = dict.fromkeys(coins, 0)
    out: list[float] = []
    trades = calls = refused = 0
    earned = basis = paid_costs = 0.0
    okx_n = all_n = 0
    equity = cash
    hedge = 2 / 3 / m
    for monday in mondays:
        nxt = monday + timedelta(days=7)
        at = datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
        week = 0.0
        for c in coins:
            f = settle[c]
            recent = f.filter(pl.col("time") < at).tail(SETTLEMENTS)["rate"]
            want = recent.len() == SETTLEMENTS and float(recent.mean()) > 0  # type: ignore[arg-type]
            s0, s1, w0, w1 = (
                spot[c].get(monday),
                spot[c].get(nxt),
                swap[c].get(monday),
                swap[c].get(nxt),
            )
            if want and None in (s0, s1, w0, w1):
                unpriced[c] += 1
                want = False
            if want:
                assert w0 is not None
                notional = equity * hedge
                if notional < MIN_CONTRACTS * CONTRACT.get(c, 1.0) * w0[0]:
                    refused += 1
                    want = False
            band = float(legs[c].band.get(monday - timedelta(days=1), DEFAULT_BAND))
            trip = (SPOT_FEE + band) + (SWAP_FEE + band)
            if want != held[c]:
                week -= hedge * trip
                paid_costs += hedge * trip
                trades += want
            held[c] = want
            if not want:
                continue
            assert s0 is not None
            assert s1 is not None
            assert w0 is not None
            assert w1 is not None
            held_weeks[c] += 1
            gap = s1[0] / s0[0] - w1[0] / w0[0]
            window = f.filter((pl.col("time") >= at) & (pl.col("time") < at + timedelta(days=7)))
            paid = float(window["rate"].sum())
            okx_n += int(window["okx"].sum())
            all_n += window.height
            week += hedge * (gap + paid)
            basis += hedge * gap
            earned += hedge * paid
            highs = [swap[c][monday + timedelta(days=k)][1] for k in range(7)
                     if monday + timedelta(days=k) in swap[c]]  # fmt: skip
            if highs and max(highs) >= MARGIN_CALL * w0[0]:
                calls += 1
                week -= hedge * 2 * trip
                paid_costs += hedge * 2 * trip
        out.append(week)
        equity *= 1 + week
    r = np.array(out)
    n = len(r)
    years = np.array([w.year for w in mondays])
    res = CarryOkx(
        weeks=n,
        first=mondays[0] if mondays else start.date(),
        last=mondays[-1] if mondays else start.date(),
        returns=r,
        mean_weekly=float(r.mean()) if n else 0.0,
        p=p_positive(r, block=1),
        annual=float(np.prod(1 + r) ** (52 / n) - 1) if n else 0.0,
        years={int(y): growth(r[years == y]) for y in sorted(set(years.tolist()))},
        max_drawdown=max_drawdown(r),
        trades=trades,
        margin_calls=calls,
        refused=refused,
        held_share={c: held_weeks[c] / max(1, n) for c in coins},
        funding=earned,
        basis=basis,
        costs=paid_costs,
        okx_share=okx_n / all_n if all_n else 0.0,
        unpriced_weeks=unpriced,
    )
    return res


def part1_tests(r: CarryOkx) -> dict[str, bool]:
    """The original note's five tests (2020-2025)."""
    in_years = {y: v for y, v in r.years.items() if y in YEARS}
    return {
        "mean weekly > 0 (P >= 95%)": r.mean_weekly > 0 and r.p >= 0.95,
        "beats a 4% stablecoin yield": r.annual > STABLECOIN_YIELD,
        "positive in 4 of 6 years": sum(v > 0 for v in in_years.values()) >= 4,
        "drawdown within 50%": r.max_drawdown >= -0.5,
        "at least 30 trades": r.trades >= 30,
    }


def part2_tests(r: CarryOkx, part1_drawdown: float) -> dict[str, bool]:
    """The holdout year: above 4% for the year, drawdown within twice Part 1's."""
    return {
        "beats a 4% stablecoin yield for the year": growth(r.returns) > STABLECOIN_YIELD,
        "drawdown within twice Part 1's": r.max_drawdown >= 2 * part1_drawdown,
    }


def sharpe_weekly(r: np.ndarray) -> float:
    sd = float(np.std(r, ddof=1)) if len(r) > 1 else 0.0
    return float(r.mean()) / sd * float(np.sqrt(52)) if sd > 0 else 0.0


def _pct(x: float) -> str:
    return f"{x:+.1%}"


def format_result(title: str, r: CarryOkx, binance: CarryOkx | None = None) -> str:
    p = _pct
    lines = [
        title,
        "",
        f"{r.first} to {r.last}: {r.weeks} weeks",
        f"  {p(r.annual)} a year on equity (mean week {r.mean_weekly:+.3%}, P > 0 {r.p:.0%}); "
        f"drawdown {r.max_drawdown:.1%}; {r.trades} trades; {r.margin_calls} margin calls; "
        f"{r.refused} refused",
        "  By year: " + ", ".join(f"{y} {p(v)}" for y, v in r.years.items()),
        f"  Where it came from: funding {p(r.funding)}, basis {p(r.basis)}, costs "
        f"{p(-r.costs)} (summed weekly, fractions of equity)",
        "  Weeks held: "
        + ", ".join(f"{c} {v:.0%}" for c, v in r.held_share.items())
        + "; weeks wanted but unpriced on OKX: "
        + ", ".join(f"{c} {v}" for c, v in r.unpriced_weeks.items()),
        f"  Funding source on held weeks: {r.okx_share:.0%} OKX's own, the rest Binance's",
    ]
    if binance is not None:
        lines.append(
            f"  The same on Binance's funding throughout: {p(binance.annual)} a year, drawdown "
            f"{binance.max_drawdown:.1%}"
        )
    lines += [f"    {'PASS' if ok else 'FAIL'}  {name}" for name, ok in r.tests.items()]
    return "\n".join(lines)
