"""Two direction studies from the 2026-12-03 deep research, each run once from its frozen note.

**Absorbed buying** (note does-absorbed-taker-buying-lead-the-next-week): on BTC and ETH,
Sunday closes from 2017-08 to 2020-08, a week whose return is at or below zero while its
taker-buy share of quote volume is in the top fifth of the coin's previous 52 weeks, against
the other flat or down weeks: is the next week better?

**Market-wide negative funding** (note does-market-wide-negative-funding-mark-a-bottom): on
BTC, 2020-01 to 2025-10, a day whose mean funding (per 8 hours) is in the bottom tenth of the
previous 180 days' daily means (a run counts once, its first day, at least 7 days after the
last), against days with ordinary funding and a 3-day return within 25% of the event's own:
is the next day (and week) better?

Statistics: means and bootstrap resamples (5,000, seed 0). Nothing is computed across a gap;
a missing day of funding is skipped, never filled.
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import polars as pl

RESAMPLES = 5000
SEED = 0
CONFIDENCE = 0.90
HURDLE_WEEK = math.log1p(0.0022)
HURDLE_DAY = math.log1p(0.0017)


def _boot_means(values: list[float], resamples: int = RESAMPLES, seed: int = SEED) -> list[float]:
    rng = random.Random(seed)
    return sorted(statistics.fmean(rng.choice(values) for _ in values) for _ in range(resamples))


def p_greater(
    a: list[float], b: list[float], resamples: int = RESAMPLES, seed: int = SEED
) -> float | None:
    """P(mean of a > mean of b), each resampled on its own."""
    if len(a) < 2 or len(b) < 2:
        return None
    rng = random.Random(seed)
    wins = 0
    for _ in range(resamples):
        wins += statistics.fmean(rng.choice(a) for _ in a) > statistics.fmean(
            rng.choice(b) for _ in b
        )
    return wins / resamples


# ---------- absorbed buying ----------

WEEK_FIRST = date(2017, 8, 1)
WEEK_LAST = date(2020, 8, 30)
"""Weeks ending (Sunday) on or before this: findings 14 read taker flow from 2020-09."""
V2_COINS = tuple(
    f"{c}USDT"
    for c in ("BNB", "EOS", "LTC", "LINK", "NEO", "ETC", "ONT", "FET", "IOTA", "ZRX", "ONG")
)  # fmt: skip
"""Version 2's added coins: every exploration-half coin with daily bars before 2019-03."""
FIXED_COST = 0.0022
"""BTC's and ETH's round trip, as version 1."""
LOOKBACK_WEEKS = 52
TOP = 0.8
MIN_EVENTS = 30


@dataclass(frozen=True)
class Week:
    market: str
    end: date
    """The Sunday whose daily bar closes the week."""
    ret: float
    share: float
    nxt: float | None
    """Log return over the following week."""
    cost: float = FIXED_COST
    """The round trip this coin pays that week (fraction)."""


def weeks(
    daily: pl.DataFrame, market: str, cost: Callable[[float | None], float] | None = None
) -> list[Week]:
    """Sunday-close weeks of seven consecutive daily bars, with their taker-buy share.
    ``cost``: the round trip for a 30-day median quote volume (None: FIXED_COST)."""
    rows = daily.sort("open_time")
    t = rows["open_time"].to_list()
    c = rows["close"].to_list()
    qv = rows["quote_volume"].to_list()
    tb = rows["taker_buy_quote_volume"].to_list()
    out: list[Week] = []
    ends = [i for i, x in enumerate(t) if x.weekday() == 6 and i >= 7]
    for i in ends:
        if t[i] - t[i - 7] != timedelta(days=7):
            continue
        q = sum(qv[i - 6 : i + 1])
        if q <= 0:
            continue
        nxt = (
            math.log(c[i + 7] / c[i])
            if i + 7 < len(c) and t[i + 7] - t[i] == timedelta(days=7)
            else None
        )
        median = statistics.median(qv[max(0, i - 30) : i]) if i >= 30 else None
        trip = FIXED_COST if cost is None else cost(median)
        share = sum(tb[i - 6 : i + 1]) / q
        out.append(Week(market, t[i].date(), math.log(c[i] / c[i - 7]), share, nxt, trip))
    return out


@dataclass
class AbsorbedResult:
    events: list[Week]
    controls: list[Week]
    p_vs_control: float | None
    all_weeks: list[Week]

    @property
    def event_mean(self) -> float | None:
        xs = [w.nxt for w in self.events if w.nxt is not None]
        return statistics.fmean(xs) if xs else None

    @property
    def control_mean(self) -> float | None:
        xs = [w.nxt for w in self.controls if w.nxt is not None]
        return statistics.fmean(xs) if xs else None

    @property
    def test1(self) -> bool:
        return len(self.events) >= MIN_EVENTS

    @property
    def test2(self) -> bool:
        return (
            self.event_mean is not None and self.control_mean is not None
            and self.event_mean > self.control_mean
            and self.p_vs_control is not None and self.p_vs_control >= CONFIDENCE
        )  # fmt: skip

    @property
    def hurdle(self) -> float:
        """The events' mean round trip, as a log return."""
        costs = [w.cost for w in self.events]
        return math.log1p(statistics.fmean(costs)) if costs else HURDLE_WEEK

    @property
    def test3(self) -> bool:
        return self.event_mean is not None and self.event_mean > self.hurdle

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def absorbed(markets: dict[str, list[Week]]) -> AbsorbedResult:
    events: list[Week] = []
    controls: list[Week] = []
    scored: list[Week] = []
    for _market, ws in markets.items():
        for k, w in enumerate(ws):
            if k < LOOKBACK_WEEKS or not WEEK_FIRST <= w.end <= WEEK_LAST or w.nxt is None:
                continue
            past = sorted(x.share for x in ws[k - LOOKBACK_WEEKS : k])
            line = past[int(TOP * len(past))]
            scored.append(w)
            if w.ret > 0:
                continue
            (events if w.share > line else controls).append(w)
    return AbsorbedResult(
        events,
        controls,
        p_greater(
            [w.nxt for w in events if w.nxt is not None],
            [w.nxt for w in controls if w.nxt is not None],
        ),
        scored,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{math.expm1(x):+.2%}"


def format_absorbed(r: AbsorbedResult) -> str:
    mark = {True: "pass", False: "FAIL"}
    p = "n/a" if r.p_vs_control is None else f"{r.p_vs_control:.0%}"
    lines = [
        f"Absorbed taker buying  ·  {len({w.market for w in r.all_weeks})} coins, Sunday closes "
        "2017-08 to 2020-08  ·  flat or down "
        "weeks with a top-fifth taker-buy share, against the other flat or down weeks",
        "",
        f"  1. Events        {len(r.events)} weeks ({MIN_EVENTS} needed): {mark[r.test1]}",
        f"  2. Next week     events {_pct(r.event_mean)} vs control {_pct(r.control_mean)} "
        f"({len(r.controls)} weeks); P(events > control) {p}: {mark[r.test2]}",
        f"  3. Pays          events {_pct(r.event_mean)} against their mean round trip "
        f"{math.expm1(r.hurdle):.2%}: {mark[r.test3]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
    ]
    for market in sorted({w.market for w in r.all_weeks}):
        ev = [w.nxt for w in r.events if w.market == market and w.nxt is not None]
        ct = [w.nxt for w in r.controls if w.market == market and w.nxt is not None]
        lines.append(
            f"    {market}: events {len(ev)}, next week "
            f"{_pct(statistics.fmean(ev) if ev else None)}; "
            f"control {_pct(statistics.fmean(ct) if ct else None)}"
        )
    old = [w.nxt for w in r.events if w.market in ("BTCUSDT", "ETHUSDT") and w.nxt is not None]
    new = [w.nxt for w in r.events if w.market not in ("BTCUSDT", "ETHUSDT") and w.nxt is not None]
    lines.append(
        f"    Version 1's coins (BTC, ETH): {len(old)} events, "
        f"{_pct(statistics.fmean(old) if old else None)}; the new coins: {len(new)} events, "
        f"{_pct(statistics.fmean(new) if new else None)}"
    )
    xs = [w.share for w in r.all_weeks]
    ys = [w.nxt for w in r.all_weeks if w.nxt is not None]
    if len(xs) == len(ys) and len(xs) > 2:
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        var = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / var if var else 0.0
        sd = statistics.pstdev(xs)
        lines.append(
            f"    Across all {len(xs)} weeks: next week per 1 SD of taker share "
            f"{slope * sd:+.3%} (log)"
        )
    return "\n".join(lines)


# ---------- market-wide negative funding ----------

FUNDING_WINDOW = 180
BOTTOM = 0.10
GAP_DAYS = 7
MATCH = 0.25
MIN_FUNDING_EVENTS = 30


@dataclass(frozen=True)
class FundingDay:
    day: date
    funding: float
    bottom: bool | None
    """In the bottom tenth of the previous 180 days' means (None: too little history)."""
    ret3: float | None
    next1: float | None
    next7: float | None


def funding_days(funding: dict[date, float], daily: pl.DataFrame) -> list[FundingDay]:
    rows = daily.sort("open_time")
    t = [x.date() for x in rows["open_time"].to_list()]
    c = rows["close"].to_list()
    index = {d: i for i, d in enumerate(t)}
    days = sorted(funding)
    out = []
    for k, d in enumerate(days):
        past = [
            funding[x]
            for x in days[max(0, k - FUNDING_WINDOW) : k]
            if (d - x).days <= FUNDING_WINDOW
        ]
        bottom = None
        if len(past) >= FUNDING_WINDOW:
            line = sorted(past)[int(BOTTOM * len(past))]
            bottom = funding[d] <= line
        i = index.get(d)

        def back(n: int, i: int | None = i) -> float | None:
            if i is None or i - n < 0 or (t[i] - t[i - n]).days != n:
                return None
            return float(c[i] / c[i - n] - 1)

        def ahead(n: int, i: int | None = i) -> float | None:
            if i is None or i + n >= len(c) or (t[i + n] - t[i]).days != n:
                return None
            return math.log(c[i + n] / c[i])

        out.append(FundingDay(d, funding[d], bottom, back(3), ahead(1), ahead(7)))
    return out


@dataclass(frozen=True)
class FundingEvent:
    day: FundingDay
    matched1: float | None
    matched7: float | None
    n_matched: int


@dataclass
class FundingResult:
    events: list[FundingEvent]
    all_bottom_next1: list[float]
    interval: tuple[float, float] | None

    def _excess(self, horizon: int) -> list[float]:
        out = []
        for e in self.events:
            own = e.day.next1 if horizon == 1 else e.day.next7
            m = e.matched1 if horizon == 1 else e.matched7
            if own is not None and m is not None:
                out.append(own - m)
        return out

    @property
    def excess1(self) -> float | None:
        xs = self._excess(1)
        return statistics.fmean(xs) if xs else None

    @property
    def excess7(self) -> float | None:
        xs = self._excess(7)
        return statistics.fmean(xs) if xs else None

    @property
    def next1(self) -> float | None:
        xs = [e.day.next1 for e in self.events if e.day.next1 is not None]
        return statistics.fmean(xs) if xs else None

    @property
    def test1(self) -> bool:
        return len(self.events) >= MIN_FUNDING_EVENTS

    @property
    def test2(self) -> bool:
        return self.excess1 is not None and self.interval is not None and self.interval[0] > 0

    @property
    def test3(self) -> bool:
        return self.next1 is not None and self.next1 > HURDLE_DAY

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def negative_funding(days: list[FundingDay], last: date) -> FundingResult:
    """Events (first day of each bottom-tenth run, 7+ days after the last) up to ``last``,
    each against ordinary-funding days with a 3-day return within 25% of its own."""
    pool = [d for d in days if d.bottom is False and d.ret3 is not None]
    events: list[FundingEvent] = []
    previous: date | None = None
    for d in days:
        if d.bottom is not True or d.day > last:
            continue
        first = previous is None or (d.day - previous).days > GAP_DAYS
        previous = d.day
        if not first or d.ret3 is None or d.next1 is None:
            continue
        lo, hi = sorted((d.ret3 * (1 - MATCH), d.ret3 * (1 + MATCH)))
        near = [p for p in pool if p.ret3 is not None and lo <= p.ret3 <= hi]
        m1 = [p.next1 for p in near if p.next1 is not None]
        m7 = [p.next7 for p in near if p.next7 is not None]
        events.append(
            FundingEvent(
                d,
                statistics.fmean(m1) if m1 else None,
                statistics.fmean(m7) if m7 else None,
                len(near),
            )
        )
    result = FundingResult(
        events,
        [d.next1 for d in days if d.bottom is True and d.next1 is not None and d.day <= last],
        None,
    )
    xs = result._excess(1)
    if len(xs) >= 2:
        means = _boot_means(xs)
        result.interval = (means[int(0.025 * RESAMPLES)], means[int(0.975 * RESAMPLES) - 1])
    return result


def format_funding(r: FundingResult, market: str, extra: list[str]) -> str:
    mark = {True: "pass", False: "FAIL"}
    ci = (
        "n/a"
        if r.interval is None
        else f"[{math.expm1(r.interval[0]):+.2%}, {math.expm1(r.interval[1]):+.2%}]"
    )
    headline = statistics.fmean(r.all_bottom_next1) if r.all_bottom_next1 else None
    lines = [
        f"Market-wide negative funding  ·  {market}, 2020 to the holdout  ·  bottom tenth of 180 "
        "days, first day of a run, against matched falls",
        "",
        f"  The paper's headline on our data: every bottom-tenth day ({len(r.all_bottom_next1)}), "
        f"next 24h {_pct(headline)} (unmatched)",
        "",
        f"  1. Events        {len(r.events)} ({MIN_FUNDING_EVENTS} needed): {mark[r.test1]}",
        f"  2. Excess        next day {_pct(r.excess1)} over matched falls, 95% interval {ci}: "
        f"{mark[r.test2]}",
        f"  3. Pays          next day {_pct(r.next1)} against a {math.expm1(HURDLE_DAY):.2%} round "
        f"trip: {mark[r.test3]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
        f"    Next 7 days: excess over matched falls {_pct(r.excess7)}",
        *extra,
    ]
    return "\n".join(lines)


def to_date(t: datetime) -> date:
    return t.date()
