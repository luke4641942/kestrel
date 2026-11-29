"""Do coins heavily used for their price earn more? (note
do-coins-heavily-used-for-their-price-earn-more). A raw-effect study, run once.

Ten own-chain coins, fixed by the note. At each month-end (the last day's close), a coin's
value is its mean active addresses over the month's last 30 days divided by its market cap
that day (Coin Metrics). Its next-month return runs from the next month's first open to that
month's last close. The note says "to the next month's first open"; the last close is the
same instant (23:59:59.999 against 00:00), and ending there means the final month, October
2025, never reads the holdout's first bar. Nothing is computed across a missing day.

Four tests, all needed: (1) the mean monthly Spearman correlation between value and
next-month return is above zero with a Newey-West t (3 lags) above 2; (2) in a Fama-MacBeth
regression of return ranks on value and past 12-month return ranks, value's mean coefficient
is above zero with a Newey-West t above 2; (3) long only after costs, the top 3 by value beat
all qualifying coins equally weighted on mean monthly return and in at least 4 of the 7 years
2019-2025; (4) at least 60 qualifying months.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from kestrel.atomic import write_atomically

COINS = ("BTC", "ETH", "BNB", "LTC", "NEO", "ETC", "ZEC", "DASH", "DOGE", "XTZ")
MIGRATED = ("BNB", "NEO")
"""Chains that migrated (addresses may not count alike across it): reported without them."""
WINDOW = 30
MIN_COINS = 6
MIN_MONTHS = 60
TOP = 3
LAGS = 3
YEARS = tuple(range(2019, 2026))
MIN_YEARS = 4
FIRST_MONTH_END = date(2019, 1, 31)
LAST_MONTH_END = date(2025, 9, 30)
PAST_DAYS = 365


@dataclass(frozen=True)
class Coin:
    """One coin's inputs, keyed by UTC day."""

    addresses: dict[date, float]
    market_cap: dict[date, float]
    opens: dict[date, float]
    closes: dict[date, float]
    half_spread: dict[date, float]
    """Each day's half-spread (a fraction), known at that day's open."""


@dataclass(frozen=True)
class Row:
    coin: str
    value: float
    ret: float
    """Gross, next month's first open to its last close."""
    past: float | None
    """The 365 days to the month-end close, where known."""


@dataclass(frozen=True)
class Month:
    end: date
    rows: tuple[Row, ...]

    @property
    def held(self) -> date:
        """The first day of the month the return is earned in."""
        return self.end + timedelta(days=1)


def month_ends(first: date = FIRST_MONTH_END, last: date = LAST_MONTH_END) -> list[date]:
    out, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        out.append(nxt - timedelta(days=1))
        y, m = nxt.year, nxt.month
    return out


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def value_at(coin: Coin, end: date, lag: int = 0) -> float | None:
    """Mean active addresses over the 30 days to ``end - lag`` over that day's market cap;
    None unless all 30 days and the market cap are known."""
    last = end - timedelta(days=lag)
    window = _days(last - timedelta(days=WINDOW - 1), last)
    if any(d not in coin.addresses for d in window) or last not in coin.market_cap:
        return None
    cap = coin.market_cap[last]
    if cap <= 0:
        return None
    return statistics.fmean(coin.addresses[d] for d in window) / cap


def next_return(coin: Coin, end: date) -> float | None:
    first = end + timedelta(days=1)
    last = date(first.year + (first.month == 12), first.month % 12 + 1, 1) - timedelta(days=1)
    if any(d not in coin.opens or d not in coin.closes for d in _days(first, last)):
        return None
    return coin.closes[last] / coin.opens[first] - 1


def past_return(coin: Coin, end: date) -> float | None:
    start = end - timedelta(days=PAST_DAYS)
    if any(d not in coin.closes for d in _days(start, end)):
        return None
    return coin.closes[end] / coin.closes[start] - 1


def build_months(coins: dict[str, Coin], ends: Sequence[date], lag: int = 0) -> list[Month]:
    """Every month-end's qualifying rows (value and return known); months with fewer than 6
    coins are left out."""
    out = []
    for end in ends:
        rows = []
        for name in sorted(coins):
            c = coins[name]
            v, r = value_at(c, end, lag), next_return(c, end)
            if v is not None and r is not None:
                rows.append(Row(name, v, r, past_return(c, end)))
        if len(rows) >= MIN_COINS:
            out.append(Month(end, tuple(rows)))
    return out


def ranks(xs: Sequence[float]) -> list[float]:
    """Average ranks (1-based), ties sharing their mean rank."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    rx, ry = ranks(xs), ranks(ys)
    if statistics.pstdev(rx) == 0 or statistics.pstdev(ry) == 0:
        return None
    return statistics.correlation(rx, ry)


def newey_west_t(xs: Sequence[float], lags: int = LAGS) -> float | None:
    """The mean over its Newey-West standard error (Bartlett weights)."""
    n = len(xs)
    if n < 2:
        return None
    m = statistics.fmean(xs)
    d = [x - m for x in xs]
    s = sum(x * x for x in d) / n
    for lag in range(1, min(lags, n - 1) + 1):
        gamma = sum(d[i] * d[i - lag] for i in range(lag, n)) / n
        s += 2 * (1 - lag / (lags + 1)) * gamma
    if s <= 0:
        return None
    return m / math.sqrt(s / n)


def _standard(xs: list[float]) -> list[float]:
    m, sd = statistics.fmean(xs), statistics.pstdev(xs)
    return [(x - m) / sd if sd > 0 else 0.0 for x in xs]


def fama_macbeth(months: Sequence[Month]) -> list[tuple[date, float]]:
    """Each month's coefficient on value's rank, controlling for past 12-month return's rank
    (standardised ranks; months with at least 6 coins having both)."""
    out = []
    for m in months:
        rows = [r for r in m.rows if r.past is not None]
        if len(rows) < MIN_COINS:
            continue
        y = _standard(ranks([r.ret for r in rows]))
        x1 = _standard(ranks([r.value for r in rows]))
        x2 = _standard(ranks([r.past for r in rows if r.past is not None]))
        a = np.column_stack([np.ones(len(rows)), x1, x2])
        coef, *_ = np.linalg.lstsq(a, np.array(y), rcond=None)
        out.append((m.end, float(coef[1])))
    return out


Pick = Callable[[Month], list[str]]


def top(m: Month, n: int = TOP) -> list[str]:
    return [r.coin for r in sorted(m.rows, key=lambda r: (-r.value, r.coin))[:n]]


def bottom(m: Month, n: int = TOP) -> list[str]:
    return [r.coin for r in sorted(m.rows, key=lambda r: (r.value, r.coin))[:n]]


def every(m: Month) -> list[str]:
    return [r.coin for r in m.rows]


def portfolio(
    months: Sequence[Month], pick: Pick, coins: dict[str, Coin], fee: float
) -> list[tuple[date, float]]:
    """Each month's net return: equal weights in the picked coins at the month's first open,
    paying fee plus half-spread on every weight changed from the drifted holdings (from cash
    after a month that didn't qualify)."""
    out: list[tuple[date, float]] = []
    drifted: dict[str, float] = {}
    previous: date | None = None
    for m in months:
        if previous is None or m.held != _next_month(previous):
            drifted = {}
        picked = pick(m)
        target = {c: 1 / len(picked) for c in picked}
        cost = 0.0
        for c in set(target) | set(drifted):
            half = _half(coins[c], m.held)
            cost += abs(target.get(c, 0.0) - drifted.get(c, 0.0)) * (fee + half)
        rets = {r.coin: r.ret for r in m.rows}
        gross = sum(w * rets[c] for c, w in target.items())
        out.append((m.held, (1 - cost) * (1 + gross) - 1))
        grown = {c: w * (1 + rets[c]) for c, w in target.items()}
        total = sum(grown.values())
        drifted = {c: g / total for c, g in grown.items()} if total > 0 else {}
        previous = m.held
    return out


def _next_month(first: date) -> date:
    return date(first.year + (first.month == 12), first.month % 12 + 1, 1)


def _half(coin: Coin, day: date) -> float:
    if day in coin.half_spread:
        return coin.half_spread[day]
    earlier = [d for d in coin.half_spread if d <= day]
    return coin.half_spread[max(earlier)] if earlier else max(coin.half_spread.values())


def by_year(series: Sequence[tuple[date, float]]) -> dict[int, float]:
    out: dict[int, float] = defaultdict(lambda: 1.0)
    for d, r in series:
        out[d.year] *= 1 + r
    return {y: g - 1 for y, g in out.items()}


@dataclass
class AddressResult:
    months: list[Month]
    ics: list[tuple[date, float]]
    fm: list[tuple[date, float]]
    top3: list[tuple[date, float]]
    basket: list[tuple[date, float]]
    gaps: dict[str, int] = field(default_factory=dict)

    @property
    def ic_mean(self) -> float | None:
        return statistics.fmean(x for _, x in self.ics) if self.ics else None

    @property
    def ic_t(self) -> float | None:
        return newey_west_t([x for _, x in self.ics])

    @property
    def fm_mean(self) -> float | None:
        return statistics.fmean(x for _, x in self.fm) if self.fm else None

    @property
    def fm_t(self) -> float | None:
        return newey_west_t([x for _, x in self.fm])

    @property
    def top_mean(self) -> float | None:
        return statistics.fmean(x for _, x in self.top3) if self.top3 else None

    @property
    def basket_mean(self) -> float | None:
        return statistics.fmean(x for _, x in self.basket) if self.basket else None

    @property
    def years_won(self) -> int:
        t, b = by_year(self.top3), by_year(self.basket)
        return sum(1 for y in YEARS if y in t and y in b and t[y] > b[y])

    @property
    def test1(self) -> bool:
        m, t = self.ic_mean, self.ic_t
        return m is not None and t is not None and m > 0 and t > 2

    @property
    def test2(self) -> bool:
        m, t = self.fm_mean, self.fm_t
        return m is not None and t is not None and m > 0 and t > 2

    @property
    def test3(self) -> bool:
        a, b = self.top_mean, self.basket_mean
        return a is not None and b is not None and a > b and self.years_won >= MIN_YEARS

    @property
    def test4(self) -> bool:
        return len(self.months) >= MIN_MONTHS

    @property
    def verdict(self) -> str:
        return "PROCEED" if self.test1 and self.test2 and self.test3 and self.test4 else "KILL"


def information(months: Sequence[Month]) -> list[tuple[date, float]]:
    out = []
    for m in months:
        ic = spearman([r.value for r in m.rows], [r.ret for r in m.rows])
        if ic is not None:
            out.append((m.end, ic))
    return out


def run(
    coins: dict[str, Coin], fee: float, gaps: dict[str, int] | None = None, lag: int = 0
) -> AddressResult:
    months = build_months(coins, month_ends(), lag)
    return AddressResult(
        months=months,
        ics=information(months),
        fm=fama_macbeth(months),
        top3=portfolio(months, top, coins, fee),
        basket=portfolio(months, every, coins, fee),
        gaps=gaps or {},
    )


def format_result(
    r: AddressResult, coins: dict[str, Coin], fee: float, lagged: AddressResult | None = None
) -> str:
    def pct(x: float | None) -> str:
        return "n/a" if x is None else f"{x:+.2%}"

    def num(x: float | None, f: str = "+.3f") -> str:
        return "n/a" if x is None else format(x, f)

    mark = {True: "pass", False: "FAIL"}
    t_years, b_years = by_year(r.top3), by_year(r.basket)
    lines = [
        f"Active addresses per market cap  ·  {len(coins)} own-chain coins  ·  month-ends "
        f"{FIRST_MONTH_END:%Y-%m} to {LAST_MONTH_END:%Y-%m}  ·  next month, open to last close",
        "",
        f"  1. Rank correlation  mean {num(r.ic_mean)} over {len(r.ics)} months, Newey-West t "
        f"{num(r.ic_t, '+.2f')} (above 2 needed): {mark[r.test1]}",
        f"  2. Beyond past year  value's Fama-MacBeth coefficient {num(r.fm_mean)} over "
        f"{len(r.fm)} months, t {num(r.fm_t, '+.2f')}: {mark[r.test2]}",
        f"  3. Long only         top 3 {pct(r.top_mean)} a month against all coins "
        f"{pct(r.basket_mean)}, after costs; ahead in {r.years_won} of {len(YEARS)} years "
        f"({MIN_YEARS} needed): {mark[r.test3]}",
        f"  4. Months            {len(r.months)} qualifying ({MIN_MONTHS} needed): {mark[r.test4]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
    ]
    for y in YEARS:
        ics = [x for d, x in r.ics if d.year == y]
        if ics:
            lines.append(
                f"    {y}: rank correlation {statistics.fmean(ics):+.3f} ({len(ics)} months); "
                f"top 3 {pct(t_years.get(y))}, all coins {pct(b_years.get(y))}"
            )
    low = portfolio(r.months, bottom, coins, fee)
    lines.append(
        f"    Bottom 3 by value: {pct(statistics.fmean(x for _, x in low) if low else None)} "
        "a month after costs"
    )
    big = sum(1 for m in r.months if {"BTC", "ETH"} & set(top(m)))
    if r.months:
        lines.append(f"    BTC or ETH in the top 3: {big} of {len(r.months)} months")
    kept = {k: v for k, v in coins.items() if k not in MIGRATED}
    if kept:
        without = run(kept, fee)
        lines.append(
            f"    Without {' and '.join(MIGRATED)}: rank correlation {num(without.ic_mean)} "
            f"(t {num(without.ic_t, '+.2f')}); top 3 {pct(without.top_mean)} against "
            f"{pct(without.basket_mean)}"
        )
    btc = {m.held: next((x.ret for x in m.rows if x.coin == "BTC"), None) for m in r.months}
    pairs = [(t, btc[d]) for d, t in r.top3 if btc.get(d) is not None and btc[d] < 0]  # type: ignore[operator]
    if len(pairs) >= 3:
        xs, ys = [p[0] for p in pairs], [p[1] for p in pairs if p[1] is not None]
        lines.append(
            f"    Months BTC fell ({len(pairs)}): top 3 {pct(statistics.fmean(xs))} against BTC "
            f"{pct(statistics.fmean(ys))}, correlation {statistics.correlation(xs, ys):+.2f}"
        )
    if lagged is not None:
        lines.append(
            f"    Value a day older (known D+2, as the other outside data here): rank "
            f"correlation {num(lagged.ic_mean)} (t {num(lagged.ic_t, '+.2f')}); top 3 "
            f"{pct(lagged.top_mean)} against {pct(lagged.basket_mean)}"
        )
    if r.gaps:
        lines.append(
            "    Coin Metrics days missing (not filled): "
            + ", ".join(f"{k} {v}" for k, v in sorted(r.gaps.items()))
        )
    return "\n".join(lines)


def save(
    r: AddressResult, slug: str, report: str, data_dir: Path | str, commit: str | None
) -> Path:
    doc = {
        "name": "active-addresses",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "months": len(r.months),
        "ic_mean": r.ic_mean,
        "ic_t": r.ic_t,
        "fm_mean": r.fm_mean,
        "fm_t": r.fm_t,
        "top_mean": r.top_mean,
        "basket_mean": r.basket_mean,
        "years_won": r.years_won,
        "tests": [r.test1, r.test2, r.test3, r.test4],
        "report": report,
    }
    target = Path(data_dir) / "studies" / "active-addresses.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
