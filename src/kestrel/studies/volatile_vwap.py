"""Does VWAP tell which way volatile spells go? (note does-vwap-tell-which-way-volatile-spells-go,
v1). A raw-effect study, run once, in findings 9's frame (kestrel.studies.volatile_direction)
with VWAP's side as the signal.

The day's VWAP: from that UTC day's 24 hourly bars, the sum of typical price ((high + low +
close) / 3) times quote volume over the sum of quote volume; a day missing an hour has none.
Signal: up if the daily close is above it, down if below. Volatile days two ways, each its own
verdict: (A) the daily regime's filtered state is the volatile one; (B) the 4h model's warning
at the day's close. Outcome: the log return to the close 7 days later, samples at least 7 days
apart, pooled over the markets.

Three tests on each: (1) direction, as findings 9 (TREND, REBOUND or KILL against a 0.22%
hurdle); (2) the up side: the mean week after an up signal on volatile days is above the hurdle
with P >= 90%, and above the mean week after an up signal on other days; (3) beyond MACD: on
volatile days where VWAP's and MACD's signs disagree, the week in VWAP's direction is above zero
with P >= 90% (fewer than 10 such weeks: INSUFFICIENT). PROCEED needs TREND, (2) and (3).
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

import polars as pl

from kestrel.data.features import REGIME_VOLATILE, REGIME_VOLATILE_4H
from kestrel.indicators import macd
from kestrel.studies.volatile_direction import CONFIDENCE, Sample, Side, compare

HORIZON = 7
HURDLE = math.log1p(0.0022)
"""One round trip as findings 9 used it (0.22%), kept for comparability."""
MIN_DISAGREE = 10
RESAMPLES = 5000
SEED = 0
HOURS = 24

Flag = Literal["daily", "4h"]
COLUMNS: dict[Flag, str] = {"daily": REGIME_VOLATILE, "4h": REGIME_VOLATILE_4H}


def daily_vwap(hourly: pl.DataFrame) -> dict[date, float]:
    """Each UTC day's VWAP from its hourly bars (typical price, quote volume); a day with fewer
    than 24 bars, or no volume, has none."""
    if hourly.is_empty():
        return {}
    days = (
        hourly.with_columns(
            day=pl.col("open_time").dt.date(),
            tp=(pl.col("high") + pl.col("low") + pl.col("close")) / 3,
        )
        .group_by("day")
        .agg(
            n=pl.len(),
            pv=(pl.col("tp") * pl.col("quote_volume")).sum(),
            v=pl.col("quote_volume").sum(),
        )
    )
    return {
        d: pv / v
        for d, n, pv, v in days.select("day", "n", "pv", "v").iter_rows()
        if n == HOURS and v > 0
    }


@dataclass(frozen=True)
class Day:
    market: str
    time: datetime
    vwap_up: bool | None
    macd_up: bool | None
    flags: dict[Flag, bool | None]
    forward: float | None


def days(bars: pl.DataFrame, vwap: dict[date, float], market: str) -> list[Day]:
    """Every daily bar with its signals, flags (None where a flag column is absent or unknown)
    and forward return."""
    closes = bars["close"].to_list()
    times = bars["open_time"].to_list()
    hist = macd(bars["close"]).histogram.to_list()
    flag_values = {
        k: bars[c].to_list() if c in bars.columns else [None] * bars.height
        for k, c in COLUMNS.items()
    }
    out = []
    for i, t in enumerate(times):
        v = vwap.get(t.date())
        side = None if v is None or closes[i] == v else closes[i] > v
        h = hist[i]
        forward = math.log(closes[i + HORIZON] / closes[i]) if i + HORIZON < len(closes) else None
        flags: dict[Flag, bool | None] = {
            k: None if vals[i] is None else vals[i] == 1.0 for k, vals in flag_values.items()
        }
        out.append(Day(market, t, side, None if h is None or h == 0 else h > 0, flags, forward))
    return out


def walk(rows: list[Day]) -> list[Day]:
    """Non-overlapping: a day is used only if it is at least HORIZON days after the last."""
    used: list[Day] = []
    for d in rows:
        if used and (d.time - used[-1].time).days < HORIZON:
            continue
        used.append(d)
    return used


def sample(all_days: dict[str, list[Day]], flag: Flag, volatile: bool) -> list[Sample]:
    out = []
    for market, rows in all_days.items():
        keep = [
            d for d in rows
            if d.flags[flag] is volatile and d.vwap_up is not None and d.forward is not None
        ]  # fmt: skip
        out += [
            Sample(market, d.time, bool(d.vwap_up), d.forward)
            for d in walk(keep)
            if d.forward is not None
        ]
    return out


def p_above(
    values: list[float], level: float, resamples: int = RESAMPLES, seed: int = SEED
) -> float | None:
    if len(values) < 2:
        return None
    rng = random.Random(seed)
    return (
        sum(statistics.fmean(rng.choice(values) for _ in values) > level for _ in range(resamples))
        / resamples
    )


@dataclass(frozen=True)
class Verdict:
    flag: Flag
    volatile: Side
    other: Side
    up_mean: float | None
    up_p: float | None
    other_up_mean: float | None
    disagree: int
    disagree_mean: float | None
    disagree_p: float | None
    macd_on_same: Side
    agreement: float | None

    @property
    def direction(self) -> str:
        v = self.volatile
        if v.spread is None or v.p_positive is None:
            return "KILL"
        if v.p_positive >= CONFIDENCE and v.spread > HURDLE:
            return "TREND"
        if 1 - v.p_positive >= CONFIDENCE and v.spread < -HURDLE:
            return "REBOUND"
        return "KILL"

    @property
    def up_side(self) -> bool:
        return (
            self.up_mean is not None
            and self.up_p is not None
            and self.up_mean > HURDLE
            and self.up_p >= CONFIDENCE
            and (self.other_up_mean is None or self.up_mean > self.other_up_mean)
        )

    @property
    def beyond_macd(self) -> str:
        if self.disagree < MIN_DISAGREE:
            return "INSUFFICIENT"
        ok = (
            self.disagree_mean is not None
            and self.disagree_p is not None
            and self.disagree_mean > 0
            and self.disagree_p >= CONFIDENCE
        )
        return "pass" if ok else "FAIL"

    @property
    def verdict(self) -> str:
        ok = self.direction == "TREND" and self.up_side and self.beyond_macd == "pass"
        return "PROCEED" if ok else "KILL"


def judge(all_days: dict[str, list[Day]], flag: Flag) -> Verdict:
    vol = sample(all_days, flag, True)
    other = sample(all_days, flag, False)
    ups = [s.forward for s in vol if s.up]
    other_ups = [s.forward for s in other if s.up]
    by_time = {(d.market, d.time): d for rows in all_days.values() for d in rows}
    macd_same = [
        Sample(s.market, s.day, bool(by_time[(s.market, s.day)].macd_up), s.forward)
        for s in vol
        if by_time[(s.market, s.day)].macd_up is not None
    ]
    agree = [by_time[(s.market, s.day)].macd_up == s.up for s in vol
             if by_time[(s.market, s.day)].macd_up is not None]  # fmt: skip
    dis: list[float] = []
    for _market, rows in all_days.items():
        keep = [
            d for d in rows
            if d.flags[flag] is True and d.vwap_up is not None and d.macd_up is not None
            and d.vwap_up != d.macd_up and d.forward is not None
        ]  # fmt: skip
        for d in walk(keep):
            if d.forward is not None:
                dis.append(d.forward if d.vwap_up else -d.forward)
    return Verdict(
        flag=flag,
        volatile=compare(vol, RESAMPLES, SEED),
        other=compare(other, RESAMPLES, SEED),
        up_mean=statistics.fmean(ups) if ups else None,
        up_p=p_above(ups, HURDLE),
        other_up_mean=statistics.fmean(other_ups) if other_ups else None,
        disagree=len(dis),
        disagree_mean=statistics.fmean(dis) if dis else None,
        disagree_p=p_above(dis, 0.0),
        macd_on_same=compare(macd_same, RESAMPLES, SEED),
        agreement=sum(agree) / len(agree) if agree else None,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{math.expm1(x):+.2%}"


def _p(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _row(name: str, s: Side) -> str:
    return (
        f"    {name:<22} up {s.n_up:>3} weeks {_pct(s.mean_up):>8}   down {s.n_down:>3} weeks "
        f"{_pct(s.mean_down):>8}   spread {_pct(s.spread):>8}   P(> 0) {_p(s.p_positive)}"
    )


def format_verdict(v: Verdict, title: str) -> list[str]:
    mark = {True: "pass", False: "FAIL"}
    return [
        f"  {title}",
        _row("volatile days", v.volatile),
        _row("other days", v.other),
        _row("MACD, same weeks", v.macd_on_same),
        f"    1. Direction    spread {_pct(v.volatile.spread)}, P {_p(v.volatile.p_positive)} "
        f"(hurdle {math.expm1(HURDLE):.2%}): {v.direction}",
        f"    2. Up side      {_pct(v.up_mean)} a week after up (P above the hurdle "
        f"{_p(v.up_p)}); other days' up weeks {_pct(v.other_up_mean)}: {mark[v.up_side]}",
        f"    3. Beyond MACD  {v.disagree} weeks where they disagree; VWAP's direction "
        f"{_pct(v.disagree_mean)} (P {_p(v.disagree_p)}): {v.beyond_macd}",
        f"    Verdict: {v.verdict}  ·  VWAP and MACD agree on {_p(v.agreement)} of the "
        "volatile weeks",
    ]


def format_result(markets: list[str], a: Verdict, b: Verdict, extra: list[str]) -> str:
    lines = [
        f"VWAP's direction in volatile spells  ·  {', '.join(markets)} 1d, before the holdout  ·  "
        f"next {HORIZON} days after the close above (up) or below (down) the day's VWAP  ·  "
        "non-overlapping weeks",
        "",
        *format_verdict(a, "(A) The daily volatile regime (decides)"),
        "",
        *format_verdict(b, "(B) The 4h model's warning (judged the same; reported)"),
        "",
        f"  Verdict: {a.verdict}"
        + (
            ": VWAP's up side pays in volatile spells and adds to MACD: a strategy note may follow."
            if a.verdict == "PROCEED"
            else ": no long-only edge from VWAP's direction in volatile spells."
        )
        + (" (B) passes all three on its own." if b.verdict == "PROCEED" else ""),
    ]
    if extra:
        lines += ["", "  Reported, deciding nothing:", *extra]
    return "\n".join(lines)
