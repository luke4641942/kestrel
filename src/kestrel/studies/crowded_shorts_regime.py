"""Do crowded shorts squeeze when the market trends up? (note
do-crowded-shorts-squeeze-when-the-market-trends, v1). A cheap kill test on findings 45's
seen events, run once: a pass only allows a note judged on data not yet looked at.

Findings 45's events and controls (kestrel.studies.crowded_shorts, unchanged) split two ways:

- A (the verdict): BTC's filter on at day t's close, BTC's spot close above the mean of its
  last 50 daily closes, day t included (btc-regime-trend's BTC filter); off otherwise.
- B (reported with its own tests, deciding nothing): dates with 3 or more events against
  dates with 1 or 2 (Luke's lead from findings 45).

A: at least 30 filter-on dates (else INSUFFICIENT); then all needed for PROCEED: the
filter-on mean net excess above zero with its 95% interval above zero; the filter-on mean
net above zero; filter-on minus filter-off excess above zero with P(difference > 0) at least
90% (each group's dates resampled separately). B: the first three tests on its 3+ dates.
"""

from __future__ import annotations

import json
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kestrel.atomic import write_atomically
from kestrel.strategies.conditions import above_average
from kestrel.studies import crowded_shorts as cs

BTC_DAYS = 50
MANY = 3
P_NEEDED = 0.90


def btc_filter(closes: list[tuple[datetime, float]]) -> dict[date, bool]:
    """BTC's filter on each day its last 50 daily closes are all known (no gap)."""
    out: dict[date, bool] = {}
    for i in range(BTC_DAYS - 1, len(closes)):
        window = closes[i - BTC_DAYS + 1 : i + 1]
        if window[-1][0] - window[0][0] != timedelta(days=BTC_DAYS - 1):
            continue
        got = above_average("BTC", "BTCUSDT", [c for _, c in window], BTC_DAYS)
        if got is not None:
            out[window[-1][0].date()] = got.met
    return out


@dataclass(frozen=True)
class Summary:
    events: int
    dates: int
    excess: float | None
    interval: tuple[float, float] | None
    net: float | None
    squeeze: float | None
    control_squeeze: float | None
    crash: float | None
    control_crash: float | None
    median_net: float | None
    event_net: float | None
    event_excess: float | None
    without_best: float | None
    """Event-weighted net without the single best event."""

    @property
    def test1(self) -> bool:
        return self.dates >= cs.MIN_DATES

    @property
    def test2(self) -> bool:
        return (
            self.excess is not None
            and self.interval is not None
            and self.excess > 0
            and self.interval[0] > 0
        )

    @property
    def test3(self) -> bool:
        return self.net is not None and self.net > 0

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def _rate(xs: list[bool | None]) -> float | None:
    known = [x for x in xs if x is not None]
    return sum(known) / len(known) if known else None


def summarise(events: list[cs.Event]) -> Summary:
    groups = cs.by_date(events)
    _, interval = cs.bootstrap(groups)
    controls = [c for e in events for c in e.controls]
    nets = sorted(e.day.net for e in events)
    return Summary(
        events=len(events),
        dates=len(groups),
        excess=statistics.fmean(g.excess for g in groups) if groups else None,
        interval=interval,
        net=statistics.fmean(g.net for g in groups) if groups else None,
        squeeze=_rate([e.day.squeeze for e in events]),
        control_squeeze=_rate([c.squeeze for c in controls]),
        crash=_rate([e.day.crash for e in events]),
        control_crash=_rate([c.crash for c in controls]),
        median_net=statistics.median(nets) if nets else None,
        event_net=statistics.fmean(nets) if nets else None,
        event_excess=statistics.fmean(e.excess for e in events) if events else None,
        without_best=statistics.fmean(nets[:-1]) if len(nets) > 1 else None,
    )


def difference_p(
    a: list[cs.Event], b: list[cs.Event], resamples: int = cs.RESAMPLES, seed: int = cs.SEED
) -> float | None:
    """P(mean excess of a > mean excess of b), each group's dates resampled separately."""
    ga, gb = cs.by_date(a), cs.by_date(b)
    if len(ga) < 2 or len(gb) < 2:
        return None
    rng = random.Random(seed)
    wins = 0
    for _ in range(resamples):
        ma = statistics.fmean(rng.choice(ga).excess for _ in ga)
        mb = statistics.fmean(rng.choice(gb).excess for _ in gb)
        wins += ma > mb
    return wins / resamples


@dataclass
class Result:
    on: Summary
    off: Summary
    unknown: int
    """Events on a day BTC's filter couldn't be read (left out of A)."""
    difference: float | None
    p_difference: float | None
    many: Summary
    few: Summary
    both: Summary
    """Filter on and 3 or more events on the date."""

    @property
    def test4(self) -> bool:
        return (
            self.difference is not None
            and self.p_difference is not None
            and self.difference > 0
            and self.p_difference >= P_NEEDED
        )

    @property
    def verdict(self) -> str:
        if not self.on.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.on.test2 and self.on.test3 and self.test4 else "KILL"


def run(events: list[cs.Event], btc_on: dict[date, bool]) -> Result:
    on = [e for e in events if btc_on.get(e.day.day) is True]
    off = [e for e in events if btc_on.get(e.day.day) is False]
    per_date: dict[date, int] = defaultdict(int)
    for e in events:
        per_date[e.day.day] += 1
    many = [e for e in events if per_date[e.day.day] >= MANY]
    few = [e for e in events if per_date[e.day.day] < MANY]
    s_on, s_off = summarise(on), summarise(off)
    diff = (
        s_on.excess - s_off.excess if s_on.excess is not None and s_off.excess is not None else None
    )
    return Result(
        on=s_on,
        off=s_off,
        unknown=len(events) - len(on) - len(off),
        difference=diff,
        p_difference=difference_p(on, off),
        many=summarise(many),
        few=summarise(few),
        both=summarise([e for e in on if per_date[e.day.day] >= MANY]),
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.2%}"


def _share(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1%}"


def _ci(s: Summary) -> str:
    return "n/a" if s.interval is None else f"[{s.interval[0]:+.2%}, {s.interval[1]:+.2%}]"


def _line(name: str, s: Summary) -> list[str]:
    return [
        f"    {name}: {s.events} events on {s.dates} dates; excess {_pct(s.excess)} {_ci(s)}, "
        f"net {_pct(s.net)} (by date)",
        f"      by event: net {_pct(s.event_net)}, excess {_pct(s.event_excess)}, without the "
        f"best {_pct(s.without_best)}; median {_pct(s.median_net)}",
        f"      +30%: {_share(s.squeeze)} (controls {_share(s.control_squeeze)}); -30%: "
        f"{_share(s.crash)} (controls {_share(s.control_crash)})",
    ]


def format_result(r: Result) -> str:
    mark = {True: "pass", False: "FAIL"}
    p = "n/a" if r.p_difference is None else f"{r.p_difference:.1%}"
    lines = [
        "Crowded shorts by BTC's regime  ·  findings 45's events and controls, unchanged  ·  "
        "spot held 7 days from the next open, after costs",
        "",
        f"  Split A: BTC above its {BTC_DAYS}-day average ({r.unknown} events with the filter "
        "unknown left out)",
        f"  1. Dates         {r.on.dates} filter-on dates ({cs.MIN_DATES} needed): "
        f"{mark[r.on.test1]}",
        f"  2. Excess        {_pct(r.on.excess)} an event over the controls, 95% interval "
        f"{_ci(r.on)}: {mark[r.on.test2]}",
        f"  3. Absolute      filter-on mean net {_pct(r.on.net)}: {mark[r.on.test3]}",
        f"  4. On vs off     {_pct(r.difference)} (off: {_pct(r.off.excess)}), P(> 0) {p} "
        f"({P_NEEDED:.0%} needed): {mark[r.test4]}",
        "",
        f"  Verdict: {r.verdict}"
        + (
            ": crowded shorts against a rising market pay; a note on fresh data may follow."
            if r.verdict == "PROCEED"
            else ": too few filter-on dates."
            if r.verdict == "INSUFFICIENT"
            else ": the market's direction doesn't turn crowding into a long edge."
        ),
        "",
        f"  Split B: dates with {MANY} or more events (deciding nothing): {r.many.verdict} "
        f"(dates {mark[r.many.test1]}, excess {mark[r.many.test2]}, "
        f"absolute {mark[r.many.test3]})",
        "",
        "  Reported, deciding nothing:",
        *_line("Filter on", r.on),
        *_line("Filter off", r.off),
        *_line(f"{MANY}+ events on the date", r.many),
        *_line("1 or 2 events on the date", r.few),
        *_line(f"Filter on and {MANY}+ events", r.both),
    ]
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    """The study's result (``<data>/studies/crowded-shorts-regime.json``)."""

    def doc(s: Summary) -> dict[str, object]:
        return {
            "events": s.events,
            "dates": s.dates,
            "excess": s.excess,
            "interval": list(s.interval) if s.interval else None,
            "net": s.net,
            "verdict": s.verdict,
        }

    out = {
        "name": "crowded-shorts-regime",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "on": doc(r.on),
        "off": doc(r.off),
        "difference": r.difference,
        "p_difference": r.p_difference,
        "many": doc(r.many),
        "tests": {
            "dates": r.on.test1,
            "excess": r.on.test2,
            "absolute": r.on.test3,
            "on_vs_off": r.test4,
        },
        "report": report,
    }
    target = Path(data_dir) / "studies" / "crowded-shorts-regime.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(out, indent=2)))
    return target
