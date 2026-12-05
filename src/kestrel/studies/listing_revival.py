"""The perp-listing short on the holdout year (note the-perp-listing-short-on-the-holdout-year):
a revival of shorting-new-perp-listings-hedged-with-btc (findings 18) for "too weak to tell",
whose one change is more data, the holdout year's new perp listings.

The rule and the simulator are the original's (kestrel.studies.shorting.listing_short_result),
unchanged. This module finds the new perps in Binance's archive (every funding symbol ever,
delisted ones included), splits events into the original set and the new set, and scores the
pooled run with the original's six tests (the years test kept at two thirds over 2020-2026,
so 5 of 7) plus the note's added test: the new events' own mean trade above zero.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import numpy as np

from kestrel.data.binance_vision import Month
from kestrel.data.universe import ArchiveListing
from kestrel.studies.shorting import (
    Grid,
    ListingShortResult,
    Sim,
    growth,
    listing_short_result,
    listing_slots,
)

NOTE = "the-perp-listing-short-on-the-holdout-year"
IMPLEMENTATION = "study:short-perp-listing-2"
FUNDING_PREFIX = "data/futures/um/monthly/fundingRate/"
YEAR_START = datetime(2025, 11, 1, tzinfo=UTC)
YEAR_END = datetime(2026, 11, 1, tzinfo=UTC)
"""New events: perps whose first funding settles in [YEAR_START, YEAR_END)."""
YEARS_2026 = (2020, 2021, 2022, 2023, 2024, 2025, 2026)
MIN_NEW_EVENTS = 10
MULTIPLIER = re.compile(r"^(1000000|1000|1M)(?=[A-Z])")


def funding_symbols(listing: ArchiveListing) -> list[str]:
    """Every USDT-M perp with monthly funding files in Binance's archive, ever."""
    prefix = re.escape(FUNDING_PREFIX)
    found = listing._list(FUNDING_PREFIX, rf"<Prefix>{prefix}([^/<]+)/</Prefix>")
    return sorted(s for s in found if s.endswith("USDT"))


def funding_months(listing: ArchiveListing, perp: str) -> list[Month]:
    """The months of funding files the archive has for one perp."""
    prefix = f"{FUNDING_PREFIX}{perp}/"
    name = re.escape(f"{perp}-fundingRate-")
    found = listing._list(prefix, rf"<Key>{re.escape(prefix)}({name}\d{{4}}-\d{{2}}\.zip)</Key>")
    return sorted({Month.parse(f[-11:-4]) for f in found}, key=str)


def spot_of(perp: str, spot: Collection[str]) -> str | None:
    """The spot pair a perp tracks: itself, or without a 1000/1000000/1M multiplier."""
    if perp in spot:
        return perp
    bare = MULTIPLIER.sub("", perp)
    return bare if bare != perp and bare in spot else None


@dataclass
class Revival:
    pooled: ListingShortResult
    years: dict[int, float]
    old_events: int
    new_events: int
    old_trades: list[float]
    new_trades: list[float]
    new_skipped: int
    new_coins: list[tuple[str, date]]
    tests: dict[str, bool] = field(default_factory=dict)

    @property
    def insufficient(self) -> bool:
        return self.new_events < MIN_NEW_EVENTS

    @property
    def verdict(self) -> str:
        if self.insufficient:
            return "INSUFFICIENT"
        return "NEEDS-SHORTING" if all(self.tests.values()) else "DROP"


def score(
    g: Grid,
    old: Sequence[tuple[str, date]],
    new: Sequence[tuple[str, date]],
    fee: float,
    btc_returns: np.ndarray,
) -> tuple[Revival, Sim]:
    """The original simulator on both sets together, split back into each set's trades."""
    events = [*old, *new]
    pooled, sim = listing_short_result(g, events, fee, btc_returns)
    trades, _ = listing_slots(g, events)
    new_keys = {(c, d) for c, d in new}
    taken = [(g.symbols[j], g.days[i]) for j, i in trades]
    new_trades = [
        r for (c, d), r in zip(taken, pooled.per_trade, strict=True) if (c, d) in new_keys
    ]
    old_trades = [
        r for (c, d), r in zip(taken, pooled.per_trade, strict=True) if (c, d) not in new_keys
    ]
    years_of = np.array([d.year for d in sim.days])
    years = {y: growth(sim.total[years_of == y]) for y in YEARS_2026 if (years_of == y).any()}
    rev = Revival(
        pooled=pooled, years=years, old_events=len(old), new_events=len(new),
        old_trades=old_trades, new_trades=new_trades,
        new_skipped=len(new) - len(new_trades), new_coins=sorted(new, key=lambda e: e[1]),
    )  # fmt: skip
    p = pooled
    rev.tests = {
        "mean trade > 0 (P >= 95%)": p.mean_trade > 0 and p.p >= 0.95,
        "near market-neutral (|beta| <= 0.3)": abs(p.beta) <= 0.3,
        "positive in 5 of 7 years": sum(v > 0 for v in years.values()) >= 5,
        "drawdown within 50%": p.max_drawdown >= -0.5,
        "break-even cost >= 2x": (p.break_even or 0) >= 2,
        "at least 30 trades": p.trades >= 30,
        "the new events' mean trade > 0": bool(new_trades) and float(np.mean(new_trades)) > 0,
    }
    return rev, sim


def format_revival(r: Revival) -> str:
    p = r.pooled

    def mean(x: list[float]) -> str:
        return f"{np.mean(x):+.2%}" if x else "n/a"

    lines = [
        f"The perp-listing short on the holdout year (note {NOTE})",
        "",
        f"Events: {r.old_events} original + {r.new_events} new (first funding 2025-11 to "
        f"2026-10); trades taken {p.trades}, skipped for a full book {p.skipped} "
        f"({r.new_skipped} of them new)",
        f"Pooled, {p.first} to {p.last}: {p.ret:+.1%} on equity, Sharpe {p.sharpe:.2f}, "
        f"drawdown {p.max_drawdown:.1%}, beta {p.beta:+.2f}, mean trade {p.mean_trade:+.2%} "
        f"(P > 0 {p.p:.0%}), break-even {p.break_even or 0:.1f}x costs, {p.close_outs} close-outs, "
        f"funding {p.funding:+.1%}",
        "  By year: " + ", ".join(f"{y} {v:+.1%}" for y, v in r.years.items()),
        f"  Mean trade: original events {mean(r.old_trades)} ({len(r.old_trades)} trades), "
        f"new events {mean(r.new_trades)} ({len(r.new_trades)} trades)",
        f"  Unhedged (short alone): {p.unhedged_ret:+.1%} on equity, mean trade "
        f"{p.unhedged_mean_trade:+.2%}",
        "  New events: " + (", ".join(f"{c} {d}" for c, d in r.new_coins) or "none"),
    ]
    lines += [f"    {'PASS' if ok else 'FAIL'}  {name}" for name, ok in r.tests.items()]
    lines.append(f"\nVerdict: {r.verdict}")
    return "\n".join(lines)
