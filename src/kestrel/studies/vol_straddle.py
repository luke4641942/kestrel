"""Do straddles pay in the volatile regime? (note do-straddles-pay-in-the-volatile-regime, v1).
Hypothetical: we have no route to options. A raw-effect study, run once; a PROCEED is
recorded as needs-shorting's counterpart for options, never traded.

Each Sunday close (the daily bar opening Sunday 00:00 UTC), on BTC and ETH: a 7-day European
at-the-money straddle, strike the close S, priced by Black-Scholes (rate 0, T = 7/365) at the
coin's DVOL close for the same bar plus 1 point for the ask; payoff |S7 - S| at the close 7
days later; Deribit's fees (0.03% of the underlying per option at entry, 0.015% at delivery,
each capped at 12.5% of the option's price). Return on premium: (payoff - premium - fees) /
premium.

A straddle is a signal straddle when its own coin's regime state that day is the volatile
one; a signal Sunday is one with at least one. Each group is averaged per Sunday (over the
coins in it), then over Sundays; 5,000 bootstrap resamples of Sundays, seed 0.
"""

from __future__ import annotations

import itertools
import json
import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kestrel.atomic import write_atomically

DAYS = 7
YEAR = 365
ASK_POINTS = 1.0
ENTRY_FEE = 0.0003
DELIVERY_FEE = 0.00015
FEE_CAP = 0.125
SHORT_DATED = 1.1
"""Reported only: priced at DVOL x 1.1 (short-dated options often trade above the index)."""
FIRST = date(2021, 5, 2)
LAST = date(2025, 10, 19)
MIN_SUNDAYS = 30
P_NEEDED = 0.90
RESAMPLES = 5000
SEED = 0


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def call_price(spot: float, vol: float, years: float) -> float:
    """At-the-money European call, rate 0 (equal to the put)."""
    half = vol * math.sqrt(years) / 2
    return spot * (2 * _cdf(half) - 1)


@dataclass(frozen=True)
class Straddle:
    coin: str
    day: date
    volatile: bool
    volatile_4h: bool | None
    dvol: float
    realised: float | None
    """Annualised volatility of the 7 daily log returns to expiry."""
    ret: float
    """Return on premium after fees, at DVOL + 1 point."""
    ret_short_dated: float
    ret_no_ask: float


def straddle_return(spot: float, expiry: float, vol: float) -> float:
    """Return on premium of a 7-day ATM straddle bought at ``vol`` and held to expiry."""
    leg = call_price(spot, vol, DAYS / YEAR)
    premium = 2 * leg
    entry = 2 * min(ENTRY_FEE * spot, FEE_CAP * leg)
    call, put = max(expiry - spot, 0.0), max(spot - expiry, 0.0)
    delivery = sum(min(DELIVERY_FEE * expiry, FEE_CAP * v) for v in (call, put) if v > 0)
    return (call + put - premium - entry - delivery) / premium


def straddles(
    coin: str,
    closes: dict[date, float],
    dvol: dict[date, float],
    volatile: dict[date, bool],
    volatile_4h: dict[date, bool],
) -> list[Straddle]:
    """Every Sunday from FIRST to LAST with a close 7 days later, a DVOL close and a state."""
    out: list[Straddle] = []
    d = FIRST
    while d <= LAST:
        later = d + timedelta(days=DAYS)
        path = [closes.get(d + timedelta(days=k)) for k in range(DAYS + 1)]
        if all(p is not None for p in path) and d in dvol and d in volatile:
            spot, expiry = closes[d], closes[later]
            vol = dvol[d] / 100
            known = [p for p in path if p is not None]
            logs = [math.log(b / a) for a, b in itertools.pairwise(known)]
            out.append(
                Straddle(
                    coin=coin,
                    day=d,
                    volatile=volatile[d],
                    volatile_4h=volatile_4h.get(d),
                    dvol=dvol[d],
                    realised=statistics.stdev(logs) * math.sqrt(YEAR) if len(logs) > 1 else None,
                    ret=straddle_return(spot, expiry, vol + ASK_POINTS / 100),
                    ret_short_dated=straddle_return(
                        spot, expiry, vol * SHORT_DATED + ASK_POINTS / 100
                    ),
                    ret_no_ask=straddle_return(spot, expiry, vol),
                )
            )
        d += timedelta(days=7)
    return out


def by_sunday(rows: list[Straddle], field: str = "ret") -> list[float]:
    groups: dict[date, list[float]] = defaultdict(list)
    for r in rows:
        groups[r.day].append(getattr(r, field))
    return [statistics.fmean(v) for _, v in sorted(groups.items())]


def interval(
    xs: list[float], resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[float, float] | None:
    if len(xs) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choice(xs) for _ in xs) for _ in range(resamples))
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


def p_greater(
    a: list[float], b: list[float], resamples: int = RESAMPLES, seed: int = SEED
) -> float | None:
    if len(a) < 2 or len(b) < 2:
        return None
    rng = random.Random(seed)
    wins = 0
    for _ in range(resamples):
        wins += statistics.fmean(rng.choice(a) for _ in a) > statistics.fmean(
            rng.choice(b) for _ in b
        )
    return wins / resamples


@dataclass
class Result:
    rows: list[Straddle]
    signal: list[float]
    """Per signal Sunday, the mean return of its signal straddles."""
    other: list[float]
    signal_interval: tuple[float, float] | None
    p_difference: float | None

    @property
    def signal_mean(self) -> float | None:
        return statistics.fmean(self.signal) if self.signal else None

    @property
    def other_mean(self) -> float | None:
        return statistics.fmean(self.other) if self.other else None

    @property
    def test1(self) -> bool:
        return len(self.signal) >= MIN_SUNDAYS

    @property
    def test2(self) -> bool:
        m, ci = self.signal_mean, self.signal_interval
        return m is not None and ci is not None and m > 0 and ci[0] > 0

    @property
    def test3(self) -> bool:
        return (
            self.signal_mean is not None
            and self.other_mean is not None
            and self.signal_mean > self.other_mean
            and self.p_difference is not None
            and self.p_difference >= P_NEEDED
        )

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def run(rows: list[Straddle]) -> Result:
    signal = by_sunday([r for r in rows if r.volatile])
    other = by_sunday([r for r in rows if not r.volatile])
    return Result(
        rows=rows,
        signal=signal,
        other=other,
        signal_interval=interval(signal),
        p_difference=p_greater(signal, other),
    )


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:+.1%}"


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def _group(name: str, rows: list[Straddle]) -> list[str]:
    if not rows:
        return [f"    {name}: none"]
    rets = sorted(r.ret for r in rows)
    real = [r.realised for r in rows if r.realised is not None]
    return [
        f"    {name}: {len(rows)} straddles on {len({r.day for r in rows})} Sundays; return on "
        f"premium {_pct(_mean(by_sunday(rows)))} by Sunday, "
        f"median {_pct(statistics.median(rets))}; "
        f"lost more than half {sum(x < -0.5 for x in rets) / len(rets):.0%}",
        f"      DVOL {statistics.fmean(r.dvol for r in rows):.0f} against realised "
        f"{(statistics.fmean(real) * 100 if real else float('nan')):.0f} (annualised %); "
        f"at DVOL x {SHORT_DATED} {_pct(_mean(by_sunday(rows, 'ret_short_dated')))}, "
        f"without the ask {_pct(_mean(by_sunday(rows, 'ret_no_ask')))}",
    ]


def format_result(r: Result) -> str:
    mark = {True: "pass", False: "FAIL"}
    ci = (
        "n/a"
        if r.signal_interval is None
        else f"[{r.signal_interval[0]:+.1%}, {r.signal_interval[1]:+.1%}]"
    )
    p = "n/a" if r.p_difference is None else f"{r.p_difference:.1%}"
    signal_rows = [x for x in r.rows if x.volatile]
    other_rows = [x for x in r.rows if not x.volatile]
    best = sorted(by_sunday(signal_rows))
    lines = [
        "Straddles in the volatile regime (hypothetical)  ·  BTC and ETH, 7-day at-the-money, "
        f"Sunday closes {FIRST} to {LAST}  ·  priced at DVOL + {ASK_POINTS:.0f} point, "
        "Deribit's fees",
        "",
        f"  1. Sundays       {len(r.signal)} signal Sundays ({MIN_SUNDAYS} needed): "
        f"{mark[r.test1]}",
        f"  2. Pays          signal straddles {_pct(r.signal_mean)} on premium, 95% interval "
        f"{ci}: {mark[r.test2]}",
        f"  3. Beats others  other Sundays {_pct(r.other_mean)}; P(signal > other) {p} "
        f"({P_NEEDED:.0%} needed): {mark[r.test3]}",
        "",
        f"  Verdict: {r.verdict}"
        + (
            ": recorded as needing options (a licensed route); never traded."
            if r.verdict == "PROCEED"
            else ": too few signal Sundays."
            if r.verdict == "INSUFFICIENT"
            else ": the volatile regime doesn't make straddles pay at DVOL's prices."
        ),
        "",
        "  Reported, deciding nothing:",
        *_group("All straddles (the cost of buying volatility)", r.rows),
        *_group("Signal (coin volatile)", signal_rows),
        *_group("Other", other_rows),
        *_group("BTC signal", [x for x in signal_rows if x.coin == "BTCUSDT"]),
        *_group("ETH signal", [x for x in signal_rows if x.coin == "ETHUSDT"]),
        *_group("4h model volatile", [x for x in r.rows if x.volatile_4h]),
        *_group("4h model calm", [x for x in r.rows if x.volatile_4h is False]),
        f"    Signal without its best Sunday: {_pct(_mean(best[:-1]))}",
    ]
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    """The study's result (``<data>/studies/vol-straddle.json``)."""
    out = {
        "name": "vol-straddle",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "hypothetical": True,
        "verdict": r.verdict,
        "signal_sundays": len(r.signal),
        "signal_mean": r.signal_mean,
        "signal_interval": list(r.signal_interval) if r.signal_interval else None,
        "other_mean": r.other_mean,
        "p_difference": r.p_difference,
        "tests": {"sundays": r.test1, "pays": r.test2, "beats_other": r.test3},
        "report": report,
    }
    target = Path(data_dir) / "studies" / "vol-straddle.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(out, indent=2)))
    return target
