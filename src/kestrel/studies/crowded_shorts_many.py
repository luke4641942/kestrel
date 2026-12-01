"""Do many crowded shorts on one day squeeze? (note do-many-crowded-shorts-on-one-day-squeeze,
v1), part 1: the history on every stored perp with open interest and funding, information
only, run once. Part 2 (the forward watch) is built separately.

A many-date is a date with 3 or more matched events (kestrel.studies.crowded_shorts,
unchanged). Tests: at least 30 many-dates (else INSUFFICIENT); then the excess over the
controls above zero with its 95% interval above zero and the mean net above zero for PROCEED,
else KILL. Direction check, fixed by the note: if the new many-dates' mean excess (dates not
among findings 46's 8) is at or below zero, the lead is contradicted by the only fresh dates.
Part 1 decides no status.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from kestrel.atomic import write_atomically
from kestrel.studies import crowded_shorts as cs
from kestrel.studies import crowded_shorts_regime as csr

MANY = 3
SEEN = frozenset(
    {
        date(2022, 1, 23),
        date(2022, 5, 12),
        date(2022, 6, 13),
        date(2022, 11, 25),
        date(2024, 2, 5),
        date(2024, 11, 27),
        date(2025, 1, 9),
        date(2025, 4, 19),
    }
)
"""Findings 46's 8 many-dates (the 137 coins of findings 45), fixed before this run."""


@dataclass(frozen=True)
class ManyDate:
    day: date
    coins: tuple[str, ...]
    excess: float
    net: float
    btc_on: bool | None
    new: bool


@dataclass
class Result:
    all: csr.Summary
    new: csr.Summary
    dates: list[ManyDate]

    @property
    def direction(self) -> str:
        if self.new.excess is None:
            return "no new dates"
        return "consistent" if self.new.excess > 0 else "contradicted"


def many_events(events: list[cs.Event]) -> list[cs.Event]:
    per_date: dict[date, int] = defaultdict(int)
    for e in events:
        per_date[e.day.day] += 1
    return [e for e in events if per_date[e.day.day] >= MANY]


def run(events: list[cs.Event], btc_on: dict[date, bool]) -> Result:
    many = many_events(events)
    by_day: dict[date, list[cs.Event]] = defaultdict(list)
    for e in many:
        by_day[e.day.day].append(e)
    rows = [
        ManyDate(
            day=d,
            coins=tuple(sorted(e.day.coin for e in es)),
            excess=statistics.fmean(e.excess for e in es),
            net=statistics.fmean(e.day.net for e in es),
            btc_on=btc_on.get(d),
            new=d not in SEEN,
        )
        for d, es in sorted(by_day.items())
    ]
    return Result(
        all=csr.summarise(many),
        new=csr.summarise([e for e in many if e.day.day not in SEEN]),
        dates=rows,
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.2%}"


def format_result(r: Result, coins: int) -> str:
    mark = {True: "pass", False: "FAIL"}
    s = r.all
    lines = [
        f"Many crowded shorts on one day  ·  {coins} coins with funding and open interest  ·  "
        f"dates with {MANY}+ events, spot held 7 days from the next open, after costs",
        "",
        f"  1. Dates         {s.dates} many-dates ({cs.MIN_DATES} needed): {mark[s.test1]}",
        f"  2. Excess        {_pct(s.excess)} an event over the controls, 95% interval "
        f"{csr._ci(s)}: {mark[s.test2]}",
        f"  3. Absolute      mean net {_pct(s.net)}: {mark[s.test3]}",
        f"  Verdict: {s.verdict} (information only; part 1 decides no status)",
        "",
        f"  Direction check on the new many-dates (not among findings 46's {len(SEEN)}): "
        f"{r.new.dates} dates, {r.new.events} events, excess {_pct(r.new.excess)}, net "
        f"{_pct(r.new.net)}: {r.direction}",
        "",
        "  Reported, deciding nothing:",
        *csr._line("All many-dates", s),
        *csr._line("New many-dates", r.new),
        "    Each many-date (excess, net, BTC's filter):",
    ]
    for m in r.dates:
        btc = {True: "on", False: "off", None: "unknown"}[m.btc_on]
        tag = " new" if m.new else ""
        names = ", ".join(c.removesuffix("USDT") for c in m.coins)
        lines.append(
            f"      {m.day}{tag}: {len(m.coins)} coins ({names}), "
            f"excess {_pct(m.excess)}, net {_pct(m.net)}, BTC filter {btc}"
        )
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    """Part 1's result (``<data>/studies/crowded-shorts-many.json``)."""
    out = {
        "name": "crowded-shorts-many",
        "note": slug,
        "part": 1,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.all.verdict,
        "direction": r.direction,
        "dates": r.all.dates,
        "events": r.all.events,
        "excess": r.all.excess,
        "interval": list(r.all.interval) if r.all.interval else None,
        "net": r.all.net,
        "new": {"dates": r.new.dates, "excess": r.new.excess, "net": r.new.net},
        "many_dates": [
            {
                "day": m.day.isoformat(),
                "coins": list(m.coins),
                "excess": m.excess,
                "net": m.net,
                "btc_on": m.btc_on,
                "new": m.new,
            }
            for m in r.dates
        ],
        "report": report,
    }
    target = Path(data_dir) / "studies" / "crowded-shorts-many.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(out, indent=2)))
    return target
