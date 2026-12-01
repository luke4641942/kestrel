"""Do crowded shorts predict squeezes? (note do-crowded-shorts-predict-squeezes, v1). A
raw-effect study, run once; long-only, so a PROCEED only allows a strategy note.

A crowded-short day t: the coin's perp funding, normalised to 8 hours and averaged per UTC
day, averages -0.05% or less over days t-2 to t, and its open interest (contracts, at day
t's close) is up at least 10% on day t-7. A coin's next event counts only after more than
7 days without the condition. Each event's spot is bought at day t+1's open and sold at day
t+8's open, net of a round trip; a squeeze is any spot high from day t+1 to t+7 at least
1.30 x the entry. Controls: on the same day, the 5 unflagged coins nearest in spot return
over the 7 days to day t's close, traded the same way.

Four tests: at least 30 event dates (else INSUFFICIENT); the events' squeeze rate at least
1.5 x the controls' with the 95% interval of the ratio above 1; the mean net excess over
the controls above zero with its 95% interval above zero; the events' own mean net above
zero. Statistics are by date (a date's events averaged first; 5,000 resamples of dates,
seed 0). Nothing is computed across a gap, and a missing day of funding or open interest
is skipped, never filled.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kestrel.atomic import write_atomically

FUNDING_MAX = -0.0005
"""3-day mean funding per 8 hours, at most (-0.05%)."""
FUNDING_DAYS = 3
OI_RISE = 0.10
OI_DAYS = 7
RETURN_DAYS = 7
HOLD = 7
SQUEEZE = 1.30
BIG_SQUEEZE = 1.50
CRASH = 0.70
CONTROLS = 5
VOLUME_FLOOR = 1e6
VOLUME_DAYS = 30
RATIO_NEEDED = 1.5
MIN_DATES = 30
RESAMPLES = 5000
SEED = 0
FIRST = date(2021, 12, 8)
LAST = date(2025, 10, 23)
INFO_COINS = frozenset({"BTCUSDT", "ETHUSDT", "SOLUSDT"})
"""Reported apart as well; in the verdict like every other coin (the note's universe)."""


@dataclass(frozen=True)
class Bar:
    open_time: datetime
    open: float
    high: float
    close: float
    quote_volume: float
    half_spread: float
    """The coin's half-spread band (fraction), known at the bar's close."""
    low: float | None = None
    """Reported only (the down tail); nothing scored reads it."""


@dataclass(frozen=True)
class CoinDay:
    """A scorable day: inputs known, above the volume floor, a whole trade window after it."""

    coin: str
    day: date
    flagged: bool
    """The crowded-short condition holds (an event or a later day of the same run)."""
    event: bool
    r7: float
    net: float
    squeeze: bool
    big_squeeze: bool
    spot_volume: float
    crash: bool | None = None
    """Any spot low from day t+1 to t+7 at most 0.70 x the entry; None without lows."""


def daily_funding(rows: list[tuple[datetime, int, float]]) -> dict[date, float]:
    """Each UTC day's mean funding rate per 8 hours: (time, interval hours, rate) rows."""
    by_day: dict[date, list[float]] = defaultdict(list)
    for t, hours, rate in rows:
        by_day[t.date()].append(rate * 8 / hours)
    return {d: statistics.fmean(xs) for d, xs in by_day.items()}


def conditions(funding: dict[date, float], oi: dict[date, float]) -> dict[date, bool]:
    """The crowded-short condition on every day both inputs are known (else absent)."""
    out: dict[date, bool] = {}
    for d in sorted(oi):
        days = [d - timedelta(days=k) for k in range(FUNDING_DAYS)]
        if not all(x in funding for x in days):
            continue
        before = oi.get(d - timedelta(days=OI_DAYS))
        if not before or before <= 0 or oi[d] <= 0:
            continue
        f3 = statistics.fmean(funding[x] for x in days)
        out[d] = f3 <= FUNDING_MAX and oi[d] / before - 1 >= OI_RISE
    return out


def event_days(condition: dict[date, bool]) -> set[date]:
    """First days of each run: flagged, with no flagged day in the 7 days before."""
    out: set[date] = set()
    last: date | None = None
    for d in sorted(d for d, on in condition.items() if on):
        if last is None or (d - last).days > HOLD:
            out.add(d)
        last = d
    return out


def coin_days(
    coin: str,
    bars: list[Bar],
    funding: dict[date, float],
    oi: dict[date, float],
    fee: float,
    holdout: datetime,
) -> tuple[list[CoinDay], int]:
    """Every scorable day of one coin, and how many events weren't scorable (the volume
    floor, a gap, or no spot trading on the entry day)."""
    condition = conditions(funding, oi)
    events = event_days(condition)
    index = {b.open_time.date(): i for i, b in enumerate(bars)}
    out: list[CoinDay] = []
    scored_events = 0
    for d, flagged in sorted(condition.items()):
        if not FIRST <= d <= LAST or d not in index:
            continue
        i = index[d]
        t = bars[i].open_time
        if i < VOLUME_DAYS or bars[i - VOLUME_DAYS].open_time != t - timedelta(days=VOLUME_DAYS):
            continue
        if bars[i - RETURN_DAYS].open_time != t - timedelta(days=RETURN_DAYS):
            continue
        buy, sell = i + 1, i + 1 + HOLD
        if sell >= len(bars) or bars[sell].open_time != t + timedelta(days=HOLD + 1):
            continue
        if bars[sell].open_time >= holdout:
            continue
        volume = statistics.median(b.quote_volume for b in bars[i - VOLUME_DAYS : i])
        if volume < VOLUME_FLOOR or bars[buy].quote_volume <= 0 or bars[buy].open <= 0:
            continue
        entry = bars[buy].open
        high = max(b.high for b in bars[buy:sell])
        cost = 2 * (fee + bars[i].half_spread)
        out.append(
            CoinDay(
                coin=coin,
                day=d,
                flagged=flagged,
                event=d in events,
                r7=bars[i].close / bars[i - RETURN_DAYS].close - 1,
                net=bars[sell].open / entry * (1 - cost) - 1,
                squeeze=high >= SQUEEZE * entry,
                big_squeeze=high >= BIG_SQUEEZE * entry,
                spot_volume=bars[i].quote_volume,
                crash=_crash(bars[buy:sell], entry),
            )
        )
        scored_events += d in events
    in_window = sum(FIRST <= d <= LAST for d in events)
    return out, in_window - scored_events


def _crash(window: list[Bar], entry: float) -> bool | None:
    lows = [b.low for b in window]
    if any(x is None for x in lows):
        return None
    return min(x for x in lows if x is not None) <= CRASH * entry


@dataclass(frozen=True)
class Event:
    day: CoinDay
    controls: tuple[CoinDay, ...]

    @property
    def excess(self) -> float:
        return self.day.net - statistics.fmean(c.net for c in self.controls)


@dataclass
class Result:
    events: list[Event]
    unmatched: int
    unscorable: int
    dates: int
    ratio: float | None
    ratio_interval: tuple[float, float] | None
    excess: float | None
    excess_interval: tuple[float, float] | None
    net: float | None
    event_rate: float | None
    control_rate: float | None
    base_rate: float | None
    coin_days: int
    coins: int
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def test1(self) -> bool:
        return self.dates >= MIN_DATES

    @property
    def test2(self) -> bool:
        return (
            self.ratio is not None
            and self.ratio_interval is not None
            and self.ratio >= RATIO_NEEDED
            and self.ratio_interval[0] > 1
        )

    @property
    def test3(self) -> bool:
        return (
            self.excess is not None
            and self.excess_interval is not None
            and self.excess > 0
            and self.excess_interval[0] > 0
        )

    @property
    def test4(self) -> bool:
        return self.net is not None and self.net > 0

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 and self.test4 else "KILL"


def match(days: list[CoinDay]) -> tuple[list[Event], int]:
    """Each event against the same day's unflagged coins nearest in 7-day return."""
    pool: dict[date, list[CoinDay]] = defaultdict(list)
    for d in days:
        if not d.flagged:
            pool[d.day].append(d)
    out: list[Event] = []
    unmatched = 0
    for e in sorted((d for d in days if d.event), key=lambda d: (d.day, d.coin)):
        near = sorted(pool[e.day], key=lambda c: (abs(c.r7 - e.r7), c.coin))[:CONTROLS]
        if not near:
            unmatched += 1
            continue
        out.append(Event(e, tuple(near)))
    return out, unmatched


@dataclass(frozen=True)
class DateGroup:
    events: int
    squeezes: int
    controls: int
    control_squeezes: int
    excess: float
    net: float


def by_date(events: list[Event]) -> list[DateGroup]:
    groups: dict[date, list[Event]] = defaultdict(list)
    for e in events:
        groups[e.day.day].append(e)
    return [
        DateGroup(
            events=len(es),
            squeezes=sum(e.day.squeeze for e in es),
            controls=sum(len(e.controls) for e in es),
            control_squeezes=sum(c.squeeze for e in es for c in e.controls),
            excess=statistics.fmean(e.excess for e in es),
            net=statistics.fmean(e.day.net for e in es),
        )
        for _, es in sorted(groups.items())
    ]


def ratio(groups: list[DateGroup]) -> float | None:
    """The events' squeeze rate over the controls' (pooled over events)."""
    n, k = sum(g.events for g in groups), sum(g.squeezes for g in groups)
    m, j = sum(g.controls for g in groups), sum(g.control_squeezes for g in groups)
    if n == 0 or m == 0:
        return None
    if j == 0:
        return math.inf if k else None
    return (k / n) / (j / m)


def bootstrap(
    groups: list[DateGroup], resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    """95% intervals of the squeeze ratio and of the mean excess, resampling dates."""
    if len(groups) < 2:
        return None, None
    rng = random.Random(seed)
    ratios: list[float] = []
    excess: list[float] = []
    for _ in range(resamples):
        drawn = [rng.choice(groups) for _ in groups]
        r = ratio(drawn)
        ratios.append(1.0 if r is None else r)  # no squeeze on either side: no difference
        excess.append(statistics.fmean(g.excess for g in drawn))
    ratios.sort()
    excess.sort()
    lo, hi = int(0.025 * resamples), int(0.975 * resamples) - 1
    return (ratios[lo], ratios[hi]), (excess[lo], excess[hi])


def run(days_by_coin: dict[str, list[CoinDay]], unscorable: int = 0) -> Result:
    days = [d for ds in days_by_coin.values() for d in ds]
    events, unmatched = match(days)
    groups = by_date(events)
    ratio_ci, excess_ci = bootstrap(groups)
    n = sum(g.events for g in groups)
    m = sum(g.controls for g in groups)
    return Result(
        events=events,
        unmatched=unmatched,
        unscorable=unscorable,
        dates=len(groups),
        ratio=ratio(groups),
        ratio_interval=ratio_ci,
        excess=statistics.fmean(g.excess for g in groups) if groups else None,
        excess_interval=excess_ci,
        net=statistics.fmean(g.net for g in groups) if groups else None,
        event_rate=sum(g.squeezes for g in groups) / n if n else None,
        control_rate=sum(g.control_squeezes for g in groups) / m if m else None,
        base_rate=statistics.fmean(d.squeeze for d in days) if days else None,
        coin_days=len(days),
        coins=sum(bool(ds) for ds in days_by_coin.values()),
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.2%}"


def _rate(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def _split(name: str, es: list[Event]) -> str:
    if not es:
        return f"    {name}: none"
    squeezes = sum(e.day.squeeze for e in es) / len(es)
    controls = [c for e in es for c in e.controls]
    rate = sum(c.squeeze for c in controls) / len(controls)
    return (
        f"    {name}: {len(es)} events, squeezes {squeezes:.1%} (controls {rate:.1%}), "
        f"net {_pct(statistics.fmean(e.day.net for e in es))}, excess "
        f"{_pct(statistics.fmean(e.excess for e in es))}"
    )


def format_result(
    r: Result,
    market_down: set[date] | None = None,
    tagged: Callable[[str, date], bool] | None = None,
    in_market: dict[str, dict[tuple[str, date], bool]] | None = None,
    perp_volume: dict[tuple[str, date], float] | None = None,
) -> str:
    mark = {True: "pass", False: "FAIL"}
    rci = (
        "n/a"
        if r.ratio_interval is None
        else f"[{r.ratio_interval[0]:.2f}, {r.ratio_interval[1]:.2f}]"
    )
    eci = (
        "n/a"
        if r.excess_interval is None
        else f"[{r.excess_interval[0]:+.2%}, {r.excess_interval[1]:+.2%}]"
    )
    ratio_text = "n/a" if r.ratio is None else f"{r.ratio:.2f}x"
    lines = [
        f"Crowded shorts  ·  {r.coins} coins with funding and open interest  ·  "
        f"{FIRST} to {LAST}  ·  spot bought at the next open, held {HOLD} days, after costs",
        "",
        f"  Events           {len(r.events)} on {r.dates} dates ({r.unmatched} without a "
        f"control, {r.unscorable} not scorable: volume floor, gap or no trading)",
        f"  1. Dates         {r.dates} ({MIN_DATES} needed): {mark[r.test1]}",
        f"  2. Prediction    squeezes {_rate(r.event_rate)} against the controls' "
        f"{_rate(r.control_rate)}: {ratio_text}, 95% interval by date {rci} "
        f"({RATIO_NEEDED}x and above 1 needed): {mark[r.test2]}",
        f"  3. Money         excess over the controls {_pct(r.excess)} an event, 95% interval "
        f"{eci}: {mark[r.test3]}",
        f"  4. Absolute      events' mean net {_pct(r.net)}: {mark[r.test4]}",
        "",
    ]
    if r.verdict == "PROCEED":
        verdict = (
            ": crowded shorts squeeze more often and pay after costs; a strategy note may follow."
        )
    elif r.verdict == "INSUFFICIENT":
        verdict = ": too few dates to judge."
    elif r.test2:
        verdict = ": predicts squeezes but doesn't pay."
    else:
        verdict = ": crowded shorts squeeze no more often than matched falls."
    lines += [f"  Verdict: {r.verdict}{verdict}", "", "  Reported, deciding nothing:"]
    lines.append(
        f"    Base rate: squeezes on {_rate(r.base_rate)} of all {r.coin_days} scorable coin-days"
    )
    es = r.events
    if es:
        big = sum(e.day.big_squeeze for e in es) / len(es)
        cbig = [c.big_squeeze for e in es for c in e.controls]
        lines.append(f"    At +50%: events {big:.1%}, controls {sum(cbig) / len(cbig):.1%}")
        nets = sorted(e.day.net for e in es)
        lines.append(
            f"    Median event net {_pct(statistics.median(nets))}; "
            f"{sum(x < -0.2 for x in nets) / len(nets):.0%} lost more than 20%; "
            f"best {_pct(nets[-1])}, worst {_pct(nets[0])}"
        )
    years: dict[int, list[Event]] = defaultdict(list)
    for e in es:
        years[e.day.day.year].append(e)
    for y in sorted(years):
        lines.append(_split(str(y), years[y]))
    lines.append(_split("BTC, ETH, SOL", [e for e in es if e.day.coin in INFO_COINS]))
    if tagged is not None:
        lines.append(
            _split("Monitoring Tag in force", [e for e in es if tagged(e.day.coin, e.day.day)])
        )
    if market_down is not None:
        lines.append(_split("BTC fell that day", [e for e in es if e.day.day in market_down]))
        lines.append(_split("BTC rose that day", [e for e in es if e.day.day not in market_down]))
    if perp_volume is not None:
        ratios = {
            (e.day.coin, e.day.day): perp_volume[(e.day.coin, e.day.day)] / e.day.spot_volume
            for e in es
            if (e.day.coin, e.day.day) in perp_volume and e.day.spot_volume > 0
        }
        if ratios:
            mid = statistics.median(ratios.values())
            thin = [e for e in es if ratios.get((e.day.coin, e.day.day), -1) > mid]
            thick = [e for e in es if 0 <= ratios.get((e.day.coin, e.day.day), -1) <= mid]
            lines.append(
                f"    Perp over spot volume (stored for {len(ratios)} events), median {mid:.1f}x:"
            )
            lines.append(_split("  thin spot (above)", thin))
            lines.append(_split("  thick spot (at or below)", thick))
        else:
            lines.append("    Perp over spot volume: no event has stored perp bars")
    for name, held in (in_market or {}).items():
        known = [held[(e.day.coin, e.day.day)] for e in es if (e.day.coin, e.day.day) in held]
        if known:
            lines.append(
                f"    {name} on the same coin was in the market on {sum(known) / len(known):.0%} "
                f"of {len(known)} event days"
            )
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    """The study's result (``<data>/studies/crowded-shorts.json``)."""
    doc = {
        "name": "crowded-shorts",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "events": len(r.events),
        "dates": r.dates,
        "unmatched": r.unmatched,
        "unscorable": r.unscorable,
        "event_rate": r.event_rate,
        "control_rate": r.control_rate,
        "ratio": r.ratio,
        "ratio_interval": list(r.ratio_interval) if r.ratio_interval else None,
        "excess": r.excess,
        "excess_interval": list(r.excess_interval) if r.excess_interval else None,
        "net": r.net,
        "base_rate": r.base_rate,
        "tests": {
            "dates": r.test1,
            "prediction": r.test2,
            "money": r.test3,
            "absolute": r.test4,
        },
        "report": report,
    }
    target = Path(data_dir) / "studies" / "crowded-shorts.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
