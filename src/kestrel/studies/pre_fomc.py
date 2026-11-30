"""Do crypto prices rise into Fed statements? (note do-crypto-prices-rise-into-fed-statements)
A raw-effect study, run once.

Each scheduled FOMC statement (kestrel.data.fomc) comes at 14:00 New York time. Its
*statement bar* is the 4h bar (UTC opens 00, 04, ..., 20) whose four hours contain that
instant. An event buys at the open of the bar 12 bars (48 hours) before the statement bar
and sells at the statement bar's close: 13 bars, net of one round trip. A window with a
missing bar is left out and reported, never filled.

Four tests, all needed: (1) BTC's mean net per event above zero with t above 2; (2) above
the 95th percentile of 1,000 sets of random 13-bar windows (seed 0) that never overlap a
statement window; (3) ETH's mean net above zero; (4) at least 50 BTC events.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kestrel.atomic import write_atomically
from kestrel.data.fomc import statement_instant

BAR = timedelta(hours=4)
BEFORE = 12
"""Bars between entry and the statement bar: 48 hours."""
WINDOW = BEFORE + 1
FIRST_DAY = date(2017, 9, 20)
MIN_EVENTS = 50
PLACEBOS = 1000
SEED = 0


@dataclass(frozen=True)
class Bars:
    """One coin's 4h bars, keyed by open time."""

    opens: dict[datetime, float]
    closes: dict[datetime, float]


@dataclass(frozen=True)
class Event:
    day: date
    gross: float
    net: float
    before: float
    """Entry open to the close of the bar before the statement bar."""
    statement: float
    """The statement bar's own open-to-close return."""


def statement_bar(day: date) -> datetime:
    instant = statement_instant(day)
    return instant.replace(hour=instant.hour - instant.hour % 4, minute=0, second=0, microsecond=0)


def window(start: datetime) -> list[datetime]:
    return [start + i * BAR for i in range(WINDOW)]


def measure(bars: Bars, start: datetime, cost: float) -> tuple[float, float] | None:
    """Gross and net return over the 13 bars from ``start``, or None if one is missing."""
    times = window(start)
    if any(t not in bars.opens or t not in bars.closes for t in times):
        return None
    gross = bars.closes[times[-1]] / bars.opens[start] - 1
    return gross, (1 + gross) * (1 - cost) - 1


def events(
    bars: Bars, days: Sequence[date], cost: float, holdout: datetime
) -> tuple[list[Event], list[date]]:
    """Every statement from 2017-09-20 whose window closes before the holdout; the missing."""
    out, missing = [], []
    for day in days:
        bar = statement_bar(day)
        if day < FIRST_DAY or bar + BAR > holdout:
            continue
        start = bar - BEFORE * BAR
        got = measure(bars, start, cost)
        if got is None:
            missing.append(day)
            continue
        gross, net = got
        before = bars.closes[bar - BAR] / bars.opens[start] - 1
        own = bars.closes[bar] / bars.opens[bar] - 1
        out.append(Event(day, gross, net, before, own))
    return out, missing


def placebo_p95(
    bars: Bars,
    found: Sequence[Event],
    cost: float,
    sets: int = PLACEBOS,
    seed: int = SEED,
) -> float | None:
    """The 95th percentile of mean net returns over ``sets`` random sets of 13-bar windows,
    each as many as ``found``, starting between the first and last event's entry and never
    overlapping a statement window."""
    if not found:
        return None
    entries = [statement_bar(e.day) - BEFORE * BAR for e in found]
    blocked: set[datetime] = set()
    for e in found:
        start = statement_bar(e.day) - BEFORE * BAR
        blocked.update(start + i * BAR for i in range(-BEFORE, WINDOW))  # no overlap at all
    first, last = min(entries), max(entries)
    candidates = []
    for t in sorted(bars.opens):
        if first <= t <= last and t not in blocked:
            got = measure(bars, t, cost)
            if got is not None:
                candidates.append(got[1])
    if len(candidates) < len(found):
        return None
    rnd = random.Random(seed)
    means = sorted(statistics.fmean(rnd.sample(candidates, len(found))) for _ in range(sets))
    return means[math.ceil(0.95 * sets) - 1]


def t_stat(xs: Sequence[float]) -> float | None:
    if len(xs) < 2 or statistics.stdev(xs) == 0:
        return None
    return statistics.fmean(xs) / (statistics.stdev(xs) / math.sqrt(len(xs)))


@dataclass
class FomcResult:
    btc: list[Event]
    eth: list[Event]
    placebo: float | None
    missing: dict[str, list[date]] = field(default_factory=dict)

    @property
    def btc_mean(self) -> float | None:
        return statistics.fmean(e.net for e in self.btc) if self.btc else None

    @property
    def btc_t(self) -> float | None:
        return t_stat([e.net for e in self.btc])

    @property
    def eth_mean(self) -> float | None:
        return statistics.fmean(e.net for e in self.eth) if self.eth else None

    @property
    def test1(self) -> bool:
        m, t = self.btc_mean, self.btc_t
        return m is not None and t is not None and m > 0 and t > 2

    @property
    def test2(self) -> bool:
        m, p = self.btc_mean, self.placebo
        return m is not None and p is not None and m > p

    @property
    def test3(self) -> bool:
        return self.eth_mean is not None and self.eth_mean > 0

    @property
    def test4(self) -> bool:
        return len(self.btc) >= MIN_EVENTS

    @property
    def verdict(self) -> str:
        return "PROCEED" if self.test1 and self.test2 and self.test3 and self.test4 else "KILL"


def run(
    btc: Bars,
    eth: Bars,
    days: Sequence[date],
    costs: dict[str, float],
    holdout: datetime,
    sets: int = PLACEBOS,
) -> FomcResult:
    b, b_missing = events(btc, days, costs["BTC"], holdout)
    e, e_missing = events(eth, days, costs["ETH"], holdout)
    return FomcResult(
        b, e, placebo_p95(btc, b, costs["BTC"], sets), {"BTC": b_missing, "ETH": e_missing}
    )


def format_result(r: FomcResult) -> str:
    def pct(x: float | None) -> str:
        return "n/a" if x is None else f"{x:+.2%}"

    def mean(xs: Sequence[float]) -> float | None:
        return statistics.fmean(xs) if xs else None

    mark = {True: "pass", False: "FAIL"}
    t = r.btc_t
    lines = [
        "Into Fed statements  ·  BTC 4h, 48 hours before the statement bar to its close  ·  "
        "after costs",
        "",
        f"  1. BTC          {pct(r.btc_mean)} an event over {len(r.btc)}, t "
        f"{'n/a' if t is None else f'{t:+.2f}'} (above 2 needed): {mark[r.test1]}",
        f"  2. Random times {pct(r.btc_mean)} against the 95th percentile of random 52-hour "
        f"holds {pct(r.placebo)}: {mark[r.test2]}",
        f"  3. ETH          {pct(r.eth_mean)} an event over {len(r.eth)}: {mark[r.test3]}",
        f"  4. Events       {len(r.btc)} ({MIN_EVENTS} needed): {mark[r.test4]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
        f"    BTC before costs {pct(mean([e.gross for e in r.btc]))} an event; positive in "
        f"{sum(e.net > 0 for e in r.btc)} of {len(r.btc)}",
        f"    The run-up (12 bars before) {pct(mean([e.before for e in r.btc]))}; the statement "
        f"bar itself {pct(mean([e.statement for e in r.btc]))}",
    ]
    early = [e.net for e in r.btc if e.day.year <= 2019]
    late = [e.net for e in r.btc if e.day.year >= 2020]
    lines.append(
        f"    2017-2019 {pct(mean(early))} ({len(early)}); 2020-2025 {pct(mean(late))} "
        f"({len(late)})"
    )
    years: dict[int, list[float]] = defaultdict(list)
    for e in r.btc:
        years[e.day.year].append(e.net)
    lines.append(
        "    By year: "
        + ", ".join(f"{y} {statistics.fmean(v):+.2%} ({len(v)})" for y, v in sorted(years.items()))
    )
    if r.btc_mean is not None:
        lines.append(
            f"    At 8 statements a year: about {(1 + r.btc_mean) ** 8 - 1:+.1%} a year on BTC, "
            "in the market about 5% of the time"
        )
    for coin, days in r.missing.items():
        if days:
            lines.append(f"    {coin} windows with a missing bar (left out): "
                         + ", ".join(d.isoformat() for d in days))  # fmt: skip
    return "\n".join(lines)


def save(r: FomcResult, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    doc = {
        "name": "pre-fomc",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "events": len(r.btc),
        "btc_mean": r.btc_mean,
        "btc_t": r.btc_t,
        "placebo_p95": r.placebo,
        "eth_mean": r.eth_mean,
        "tests": [r.test1, r.test2, r.test3, r.test4],
        "report": report,
    }
    target = Path(data_dir) / "studies" / "pre-fomc.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
