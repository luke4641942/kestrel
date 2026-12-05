"""Do month-end hedge flows move currencies into the 4pm fix? (note
do-month-end-hedge-flows-move-currencies-into; a raw-effect study, run once, not a trial).

On each month's last weekday T, for the 7 non-USD currencies of the forex universe:

- the signal R_c: the log change of c's local stock index from its last close of the month
  before to its last close on or before T-1, minus the same for the S&P 500;
- the fix-hour return r_c: the log change of the mid over the OANDA hourly bar ending at
  16:00 London on T, signed so that positive is c rising against USD.

Melvin and Prins: hedgers of foreign equities sell the currency whose stocks outperformed,
so the slope of r_c on R_c should be negative. The trade: where |R_c| > 2%, sell c against
USD if R_c > 0, buy it if R_c < 0, one unit, in at the bar's open and out at its close,
paying the ask to buy and receiving the bid to sell; never held overnight, so no financing.

Tests (all needed): (1) the pooled OLS slope of r_c on R_c over month-ends 2015-02 to
2022-12 is negative with t <= -2, standard errors clustered by month; (2) the mean net
return per trade, 2007-04 to 2022-12, has a 95% interval above zero, resampled by month;
(3) the mean net per trade is above zero in 2007-04 to 2014-12 and in 2015-01 to 2022-12;
(4) without the calendar year with the highest net total it stays above zero; (5) with
each currency left out in turn it stays above zero; (6) at least 60 trades.
"""

from __future__ import annotations

import bisect
import json
import math
import random
import statistics
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.studies.economic_momentum import PAIRS

CURRENCIES = ("EUR", "JPY", "GBP", "CHF", "CAD", "AUD", "NZD")
WIDER = ("NOK", "SEK", "SGD", "ZAR", "MXN", "TRY")
"""The revival's 6 more currencies (note the-month-end-hedge-flow-on-13-currencies)."""
ALL_PAIRS: dict[str, tuple[str, int]] = {
    **PAIRS,
    **{c: (f"USD{c}", -1) for c in WIDER},
}
"""Each currency's USD pair and whether it quotes USD per unit (+1) or units per USD (-1)."""
LONDON = ZoneInfo("Europe/London")
FIRST_MONTH = date(2007, 4, 1)
LAST_MONTH = date(2022, 12, 1)
REFORM = date(2015, 2, 1)
"""Test 1 reads month-ends from here (the WM fix window widened in February 2015)."""
HALF = date(2015, 1, 1)
"""Test 3's second half starts here."""
THRESHOLD = 0.02
T_BAR = -2.0
MIN_TRADES = 60
RESAMPLES = 10_000
SEED = 20261205
CHF_FLOOR = (date(2011, 9, 1), date(2015, 1, 1))


# ---------- dates ----------


def last_weekday(month: date) -> date:
    nxt = date(month.year + month.month // 12, month.month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def previous_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def fix_hour(day: date) -> datetime:
    """The UTC open of the hourly bar ending at 16:00 London on ``day``."""
    return datetime(day.year, day.month, day.day, 15, tzinfo=LONDON).astimezone(UTC)


def months() -> list[date]:
    out, m = [], FIRST_MONTH
    while m <= LAST_MONTH:
        out.append(m)
        m = date(m.year + m.month // 12, m.month % 12 + 1, 1)
    return out


# ---------- inputs ----------


@dataclass(frozen=True)
class Bar:
    open_mid: float
    close_mid: float
    bid_open: float
    ask_open: float
    bid_close: float
    ask_close: float


def bars_by_hour(frame: pl.DataFrame) -> dict[datetime, Bar]:
    return {
        row["open_time"]: Bar(
            row["open"],
            row["close"],
            row["bid_open"],
            row["ask_open"],
            row["bid_close"],
            row["ask_close"],
        )
        for row in frame.iter_rows(named=True)
    }


class IndexCloses:
    """Closes per currency with a sorted index for fast 'on or before' lookups."""

    def __init__(self, closes: Mapping[str, Mapping[date, float]]) -> None:
        self.closes = {c: dict(v) for c, v in closes.items()}
        self.days = {c: sorted(v) for c, v in closes.items()}

    def at(self, currency: str, day: date, not_before: date) -> float | None:
        """The last close dated on or before ``day``, if it is not before ``not_before``."""
        days = self.days.get(currency)
        if not days:
            return None
        i = bisect.bisect_right(days, day) - 1
        if i < 0 or days[i] < not_before:
            return None
        return self.closes[currency][days[i]]


def equity_gap(ix: IndexCloses, currency: str, month: date, through: date) -> float | None:
    """R_c: c's index log change from the last close of the month before ``month`` to the
    last close on or before ``through``, minus the S&P 500's over the same days."""
    prev_end = month - timedelta(days=1)
    window = date(prev_end.year, prev_end.month, 1)
    out = []
    for c in (currency, "USD"):
        a = ix.at(c, prev_end, window)
        b = ix.at(c, through, month)
        if a is None or b is None:
            return None
        out.append(math.log(b / a))
    return out[0] - out[1]


# ---------- observations and trades ----------


@dataclass(frozen=True)
class Obs:
    month: date
    currency: str
    gap: float
    """R_c."""
    move: float
    """r_c: the fix-hour mid log return, positive when c rises against USD."""
    after: float | None
    """The same over the next hour (the reversal check)."""
    net: float | None
    """The trade's net log return, when |R_c| > THRESHOLD."""
    gross: float | None
    usd_per_aud: float | None
    """AUDUSD mid at the fix (the AUD view)."""


def _signed(bar: Bar, sign: int) -> float:
    return sign * math.log(bar.close_mid / bar.open_mid)


def trade_net(bar: Bar, sign: int, buy_currency: bool) -> float:
    """Net log return of buying (or selling) the currency through its pair over the bar,
    paying the ask to buy and receiving the bid to sell."""
    buy_pair = buy_currency == (sign > 0)
    if buy_pair:
        return math.log(bar.bid_close / bar.ask_open)
    return math.log(bar.bid_open / bar.ask_close)


@dataclass
class Data:
    hours: dict[str, dict[datetime, Bar]]
    """Pair -> hourly bars by UTC open."""
    index: IndexCloses


def observe(data: Data, through_shift: int = 1, day_of: Callable[[date], date] = last_weekday,
            currencies: Sequence[str] = CURRENCIES) -> tuple[list[Obs], Counter[str]]:  # fmt: skip
    """Every currency-month with a fix bar and both index closes; what was left out, why."""
    out: list[Obs] = []
    left: Counter[str] = Counter()
    aud = data.hours.get("AUDUSD", {})
    for m in months():
        day = day_of(m)
        through = day
        for _ in range(through_shift):
            through = previous_weekday(through)
        hour = fix_hour(day)
        for c in currencies:
            pair, sign = ALL_PAIRS[c]
            bar = data.hours.get(pair, {}).get(hour)
            if bar is None:
                left[f"{c}: no fix-hour bar"] += 1
                continue
            gap = equity_gap(data.index, c, m, through)
            if gap is None:
                left[f"{c}: an index close missing"] += 1
                continue
            nxt = data.hours.get(pair, {}).get(hour + timedelta(hours=1))
            net = gross = None
            if abs(gap) > THRESHOLD:
                buy = gap < 0
                net = trade_net(bar, sign, buy)
                gross = (1 if buy else -1) * _signed(bar, sign)
            aud_bar = aud.get(hour)
            out.append(Obs(m, c, gap, _signed(bar, sign),
                           None if nxt is None else _signed(nxt, sign), net, gross,
                           None if aud_bar is None else aud_bar.close_mid))  # fmt: skip
    return out, left


# ---------- statistics ----------


def clustered_slope(obs: Sequence[Obs]) -> tuple[float, float, int]:
    """OLS of r_c on R_c (with a constant): slope, its t with standard errors clustered by
    month, and the number of observations."""
    if len(obs) < 3:
        return math.nan, math.nan, len(obs)
    x = np.column_stack([np.ones(len(obs)), [o.gap for o in obs]])
    y = np.array([o.move for o in obs])
    xtx_inv = np.linalg.inv(x.T @ x)
    beta = xtx_inv @ x.T @ y
    u = y - x @ beta
    meat = np.zeros((2, 2))
    groups: dict[date, list[int]] = {}
    for i, o in enumerate(obs):
        groups.setdefault(o.month, []).append(i)
    for idx in groups.values():
        s = (x[idx] * u[idx, None]).sum(axis=0)
        meat += np.outer(s, s)
    g, n, k = len(groups), len(obs), 2
    adjust = g / (g - 1) * (n - 1) / (n - k) if g > 1 else 1.0
    cov = adjust * xtx_inv @ meat @ xtx_inv
    se = math.sqrt(cov[1, 1])
    return float(beta[1]), (float(beta[1] / se) if se > 0 else math.nan), n


def trades(obs: Sequence[Obs]) -> list[Obs]:
    return [o for o in obs if o.net is not None]


def mean_net(obs: Sequence[Obs]) -> float:
    t = [o.net for o in obs if o.net is not None]
    return statistics.fmean(t) if t else math.nan


def month_interval(obs: Sequence[Obs], resamples: int = RESAMPLES, seed: int = SEED
                   ) -> tuple[float, float]:  # fmt: skip
    """95% interval of the mean net per trade, resampling months (all their trades)."""
    by_month: dict[date, list[float]] = {}
    for o in obs:
        if o.net is not None:
            by_month.setdefault(o.month, []).append(o.net)
    keys = list(by_month)
    if not keys:
        return math.nan, math.nan
    rnd = random.Random(seed)
    means = []
    for _ in range(resamples):
        total, n = 0.0, 0
        for _k in keys:
            got = by_month[keys[rnd.randrange(len(keys))]]
            total += sum(got)
            n += len(got)
        means.append(total / n)
    means.sort()
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


# ---------- the study ----------


@dataclass
class Result:
    obs: list[Obs]
    left_out: Counter[str]
    slope_post: tuple[float, float, int]
    slope_pre: tuple[float, float, int]
    slope_all: tuple[float, float, int]
    interval: tuple[float, float]
    halves: tuple[float, float]
    best_year: tuple[int, float]
    leave_one_out: dict[str, float]
    second_last: tuple[float, int] = (math.nan, 0)
    overlap: dict[str, tuple[float, int]] = field(default_factory=dict)

    @property
    def trades(self) -> list[Obs]:
        return trades(self.obs)

    @property
    def tests(self) -> list[bool]:
        slope, t, _ = self.slope_post
        return [
            slope < 0 and t <= T_BAR,
            self.interval[0] > 0,
            self.halves[0] > 0 and self.halves[1] > 0,
            self.best_year[1] > 0,
            all(v > 0 for v in self.leave_one_out.values()),
            len(self.trades) >= MIN_TRADES,
        ]

    @property
    def verdict(self) -> str:
        return "PROCEED" if all(self.tests) else "KILL"

    def monthly_pnl(self) -> dict[date, float]:
        """Net P&L per month at one unit per trade (USD terms, as log returns summed)."""
        out: dict[date, float] = {}
        for o in self.trades:
            out[o.month] = out.get(o.month, 0.0) + (o.net or 0.0)
        return out


def study(data: Data) -> Result:
    obs, left = observe(data)
    post = [o for o in obs if o.month >= REFORM]
    pre = [o for o in obs if o.month < REFORM]
    t = trades(obs)
    by_year: dict[int, float] = {}
    for o in t:
        by_year[o.month.year] = by_year.get(o.month.year, 0.0) + (o.net or 0.0)
    best = max(by_year, key=lambda y: (by_year[y], y)) if by_year else 0
    second, _ = observe(data, through_shift=1,
                        day_of=lambda m: previous_weekday(last_weekday(m)))  # fmt: skip
    second_trades = trades(second)
    return Result(
        obs=obs,
        left_out=left,
        slope_post=clustered_slope(post),
        slope_pre=clustered_slope(pre),
        slope_all=clustered_slope(obs),
        interval=month_interval(obs),
        halves=(
            mean_net([o for o in t if o.month < HALF]),
            mean_net([o for o in t if o.month >= HALF]),
        ),
        best_year=(best, mean_net([o for o in t if o.month.year != best])),
        leave_one_out={c: mean_net([o for o in t if o.currency != c]) for c in CURRENCIES},
        second_last=(mean_net(second_trades), len(second_trades)),
    )


def correlation(pnl: Mapping[date, float], theirs: Mapping[date, float]) -> tuple[float, int]:
    """Monthly P&L (zero in months without a trade) against another monthly series."""
    common = [m for m in theirs if FIRST_MONTH <= m <= LAST_MONTH]
    if len(common) < 3:
        return math.nan, len(common)
    a = [pnl.get(m, 0.0) for m in common]
    b = [theirs[m] for m in common]
    if statistics.pstdev(a) == 0 or statistics.pstdev(b) == 0:
        return math.nan, len(common)
    return float(np.corrcoef(a, b)[0, 1]), len(common)


def format_result(r: Result) -> str:
    def bp(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x * 1e4:+.1f} bps"

    mark = {True: "pass", False: "FAIL"}
    tests = r.tests
    t = r.trades
    s, st, sn = r.slope_post
    lo, hi = r.interval
    lines = [
        "Month-end fix flow  ·  7 currencies against USD, the hour before the London 4pm fix, "
        f"months {FIRST_MONTH:%Y-%m} to {LAST_MONTH:%Y-%m}",
        "",
        f"  1. Slope after the reform  {s:+.4f} per unit of R (t {st:+.2f}, clustered by month; "
        f"{sn} currency-months from {REFORM:%Y-%m}; -2 needed): {mark[tests[0]]}",
        f"  2. Net per trade    {bp(mean_net(t))} over {len(t)} trades, 95% interval "
        f"[{bp(lo)}, {bp(hi)}] by month: {mark[tests[1]]}",
        f"  3. Halves           {bp(r.halves[0])} (2007-14), {bp(r.halves[1])} (2015-22): "
        f"{mark[tests[2]]}",
        f"  4. Not one year     without {r.best_year[0]} (the best), {bp(r.best_year[1])}: "
        f"{mark[tests[3]]}",
        "  5. Leave one out    "
        + ", ".join(f"{c} {bp(v)}" for c, v in r.leave_one_out.items())
        + f": {mark[tests[4]]}",
        f"  6. Trades           {len(t)} (60 needed): {mark[tests[5]]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
    ]
    ps, pt, pn = r.slope_pre
    a_s, a_t, a_n = r.slope_all
    lines.append(f"    Slope before the reform {ps:+.4f} (t {pt:+.2f}, {pn}); whole span "
                 f"{a_s:+.4f} (t {a_t:+.2f}, {a_n})")  # fmt: skip
    gross = [o.gross for o in t if o.gross is not None]
    if gross:
        spread = statistics.fmean(o.gross - o.net for o in t if o.gross is not None
                                  and o.net is not None)  # fmt: skip
        lines.append(f"    Gross (mid) per trade {bp(statistics.fmean(gross))}; spread paid "
                     f"{bp(spread)} a round trip")  # fmt: skip
    after = [(1 if o.gap < 0 else -1) * o.after for o in t if o.after is not None]
    if after:
        lines.append(f"    The hour after the fix, same direction: {bp(statistics.fmean(after))} "
                     f"(negative is a reversal; {len(after)} trades)")  # fmt: skip
    lines.append(f"    The second-last weekday's fix (equities through the day before): "
                 f"{bp(r.second_last[0])} net over {r.second_last[1]} trades")  # fmt: skip
    usd = [-o.move for o in r.obs]
    lines.append(
        f"    Unconditional: the dollar over the month-end fix hour "
        f"{bp(statistics.fmean(usd))} against the 7 ({len(usd)} currency-months)"
    )
    per_c = Counter(o.currency for o in t)
    lines.append("    Trades by currency: " + ", ".join(f"{c} {per_c[c]}" for c in CURRENCIES))
    per_y: dict[int, list[float]] = {}
    for o in t:
        per_y.setdefault(o.month.year, []).append(o.net or 0.0)
    lines.append("    By year (trades, net per trade): " + ", ".join(
        f"{y} {len(v)} {bp(statistics.fmean(v))}" for y, v in sorted(per_y.items())))  # fmt: skip
    no_floor = [o for o in t if not (o.currency == "CHF"
                                     and CHF_FLOOR[0] <= o.month <= CHF_FLOOR[1])]  # fmt: skip
    lines.append(f"    Without CHF over 2011-09 to 2015-01: {bp(mean_net(no_floor))} over "
                 f"{len(no_floor)} trades")  # fmt: skip
    pnl = r.monthly_pnl()
    years = len(months()) / 12
    total = sum(pnl.values())
    aud = sum((o.net or 0.0) / o.usd_per_aud for o in t if o.usd_per_aud)
    lines.append(f"    At one unit per trade: {total:+.3f} USD a unit over {years:.1f} years "
                 f"({total / years:+.4f} a year); {aud:+.3f} AUD")  # fmt: skip
    for name, (c, n) in r.overlap.items():
        lines.append(f"    Correlation of monthly P&L with {name}: "
                     f"{'n/a' if math.isnan(c) else f'{c:+.2f}'} over {n} months")  # fmt: skip
    if r.left_out:
        lines.append(
            "    Left out (currency-months): "
            + ", ".join(f"{k} {v}" for k, v in sorted(r.left_out.items()))
        )
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    doc: dict[str, Any] = {
        "name": "month-end-fix",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "tests": r.tests,
        "trades": len(r.trades),
        "slope_post": list(r.slope_post),
        "net_per_trade": mean_net(r.trades),
        "interval": list(r.interval),
        "halves": list(r.halves),
        "best_year": list(r.best_year),
        "leave_one_out": r.leave_one_out,
        "report": report,
    }
    target = Path(data_dir) / "studies" / "month-end-fix.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
