"""Do higher-beta coins trend more after volatility warnings? (note
do-higher-beta-coins-trend-more-after-volatility, v1). A raw-effect study, run once.

On each test coin, an event is a day its 4h volatility model warns, its close is above the
day's VWAP and MACD's histogram is above zero (kestrel.studies.volatile_vwap supplies these per
day). The outcome is the next 7 days' log return less beta times BTC's over the same days
(abnormal), and the raw next 7 days. Beta: the coin's daily log returns regressed on BTC's over
the 90 days to the event (known at its close). Per coin, events at least 7 days apart.
Statistics by date: a date's events averaged first, then 5,000 resamples of dates (seed 0).

Tests: (1) at least 50 event dates, else INSUFFICIENT; (2) the mean abnormal week above zero
with P >= 90%; (3) the mean raw week above a 0.22% round trip with P >= 90%; PROCEED needs (2)
and (3). (4), answered either way: the abnormal week rises with beta (slope over events above
zero, P >= 90% resampling dates): YES or NO.
"""

from __future__ import annotations

import itertools
import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from kestrel.studies.volatile_vwap import Day

COINS = tuple(
    f"{c}USDT"
    for c in ("BNB", "DOGE", "LINK", "LTC", "DOT", "GALA", "ATOM", "AAVE", "ETC", "FET", "ICP",
              "SAND", "HBAR", "CAKE", "GRT")
)  # fmt: skip
"""The note's 15 test coins, fixed by volume before this split was computed."""
SEEN = ("ETHUSDT", "SOLUSDT")
"""Reported beside them, deciding nothing (findings 52 saw their split)."""
BETA_DAYS = 90
HORIZON = 7
HURDLE = math.log1p(0.0022)
MIN_DATES = 50
CONFIDENCE = 0.90
RESAMPLES = 5000
SEED = 0


def betas(coin: dict[date, float], btc: dict[date, float]) -> dict[date, float]:
    """Each day's beta of the coin's daily log returns on BTC's over the 90 days to it
    (both closes present on every one of the 91 days)."""
    days = sorted(set(coin) & set(btc))
    out: dict[date, float] = {}
    rc = {d: math.log(coin[d] / coin[p]) for p, d in itertools.pairwise(days)
          if (d - p).days == 1}  # fmt: skip
    rb = {d: math.log(btc[d] / btc[p]) for p, d in itertools.pairwise(days)
          if (d - p).days == 1}  # fmt: skip
    for d in days:
        window = [date.fromordinal(d.toordinal() - k) for k in range(BETA_DAYS)]
        if not all(x in rc and x in rb for x in window):
            continue
        xs, ys = [rb[x] for x in window], [rc[x] for x in window]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        var = sum((x - mx) ** 2 for x in xs)
        if var > 0:
            out[d] = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / var
    return out


@dataclass(frozen=True)
class Event:
    market: str
    day: date
    beta: float
    abnormal: float
    raw: float


def events(
    rows: list[Day],
    closes: dict[date, float],
    btc: dict[date, float],
    beta: dict[date, float],
    *,
    need_macd: bool = True,
    warning: bool | None = True,
) -> list[Event]:
    """One coin's events, at least HORIZON days apart. ``warning``: True (the 4h model
    warned), False (it didn't) or None (either); ``need_macd``: MACD's histogram above zero."""
    out: list[Event] = []
    last: date | None = None
    for d in rows:
        day = d.time.date()
        if warning is not None and d.flags["4h"] is not warning:
            continue
        if d.vwap_up is not True or (need_macd and d.macd_up is not True):
            continue
        if day not in beta:
            continue
        later = date.fromordinal(day.toordinal() + HORIZON)
        if not all(x in m for m in (closes, btc) for x in (day, later)):
            continue
        if last is not None and (day - last).days < HORIZON:
            continue
        raw = math.log(closes[later] / closes[day])
        market = math.log(btc[later] / btc[day])
        out.append(Event(d.market, day, beta[day], raw - beta[day] * market, raw))
        last = day
    return out


def _by_date(found: list[Event]) -> list[list[Event]]:
    groups: dict[date, list[Event]] = defaultdict(list)
    for e in found:
        groups[e.day].append(e)
    return [g for _, g in sorted(groups.items())]


def _slope(found: list[Event]) -> float | None:
    if len(found) < 3:
        return None
    xs, ys = [e.beta for e in found], [e.abnormal for e in found]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    var = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / var if var else None


@dataclass
class Result:
    events: list[Event]
    dates: int
    abnormal: float | None
    p_abnormal: float | None
    raw: float | None
    p_raw: float | None
    slope: float | None
    p_slope: float | None

    @property
    def test1(self) -> bool:
        return self.dates >= MIN_DATES

    @property
    def test2(self) -> bool:
        return (
            self.abnormal is not None and self.abnormal > 0
            and self.p_abnormal is not None and self.p_abnormal >= CONFIDENCE
        )  # fmt: skip

    @property
    def test3(self) -> bool:
        return (
            self.raw is not None and self.raw > HURDLE
            and self.p_raw is not None and self.p_raw >= CONFIDENCE
        )  # fmt: skip

    @property
    def beta_answer(self) -> str:
        ok = self.slope is not None and self.slope > 0
        return "YES" if ok and self.p_slope is not None and self.p_slope >= CONFIDENCE else "NO"

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def run(found: list[Event], resamples: int = RESAMPLES, seed: int = SEED) -> Result:
    groups = _by_date(found)
    if not groups:
        return Result(found, 0, None, None, None, None, None, None)
    ab = [statistics.fmean(e.abnormal for e in g) for g in groups]
    raw = [statistics.fmean(e.raw for e in g) for g in groups]
    rng = random.Random(seed)
    above_ab = above_raw = above_slope = 0
    for _ in range(resamples):
        pick = [rng.randrange(len(groups)) for _ in groups]
        above_ab += statistics.fmean(ab[i] for i in pick) > 0
        above_raw += statistics.fmean(raw[i] for i in pick) > HURDLE
        s = _slope([e for i in pick for e in groups[i]])
        above_slope += s is not None and s > 0
    return Result(
        found,
        len(groups),
        statistics.fmean(ab),
        above_ab / resamples,
        statistics.fmean(raw),
        above_raw / resamples,
        _slope(found),
        above_slope / resamples,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{math.expm1(x):+.2%}"


def _p(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def format_result(r: Result, coins: int, extra: list[str]) -> str:
    mark = {True: "pass", False: "FAIL"}
    slope = "n/a" if r.slope is None else f"{r.slope * 100:+.2f}% a week per unit of beta"
    return "\n".join(
        [
            f"Higher-beta continuation after volatility warnings  ·  {coins} unseen coins, 1d, "
            "before the holdout  ·  4h warning, close above VWAP, MACD up; next 7 days",
            "",
            f"  1. Dates         {r.dates} event dates ({len(r.events)} events; {MIN_DATES} "
            f"needed): {mark[r.test1]}",
            f"  2. Beats BTC     abnormal week {_pct(r.abnormal)} (P > 0 {_p(r.p_abnormal)}): "
            f"{mark[r.test2]}",
            f"  3. Pays          raw week {_pct(r.raw)} (P above {math.expm1(HURDLE):.2%} "
            f"{_p(r.p_raw)}): {mark[r.test3]}",
            f"  4. Beta question {slope} (P > 0 {_p(r.p_slope)}): {r.beta_answer}",
            "",
            f"  Verdict: {r.verdict}; higher-beta coins trend more: {r.beta_answer}",
            "",
            "  Reported, deciding nothing:",
            *extra,
        ]
    )
