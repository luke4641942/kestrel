"""Does economic momentum pick currencies? (note does-economic-momentum-pick-currencies; a
raw-effect study, run once, not a trial).

At the close of each month's last daily bar (decisions 2006-01 to 2022-11), the 8 currencies
of the forex universe are ranked on three components read only from the OECD edition of the
month before (``kestrel.data.oecd_revisions``: data as first published):

- inflation momentum: year-on-year CPI inflation minus the same 12 months earlier;
- activity momentum: year-on-year industrial production growth minus the same 12 months
  earlier;
- labour momentum: minus the change in the unemployment rate over 12 months.

A component is missing if its latest observation is more than 9 months before the edition
month or a value it needs is absent. Each component is ranked across the currencies that
have it (average ranks, scaled to 0-1); a currency's score is the mean of its ranks and it
needs 2 of the 3. The book is +0.5 on the 2 highest scores and -0.5 on the 2 lowest (ties
broken by currency code, alphabetically), held to the next month's last close through the
USD pairs; a USD leg is cash.

Gross: each currency's excess return against USD (spot at the mids plus the nightly rate
difference at the month's own rate). Net: the same less the full spread on every weight
change at the month-end close (half the bid/ask on each side) and the broker's markup on
each leg's notional every night. Weights are set on notional at each month-end and not
rebalanced within the month. Returns in USD terms; the AUD account's view is reported.

Tests (all needed): (1) gross mean > 0 with Newey-West t (3 lags) >= 2; (2) net mean > 0;
(3) the intercept of gross on carry and trend factors built the same way is > 0 with
Newey-West t >= 2; (4) gross mean > 0 in both halves; (5) tests 1 and 2 on 00:00 UTC bars;
(6) with each currency left out in turn, the gross mean stays > 0.
"""

from __future__ import annotations

import itertools
import json
import math
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.data import fx

CURRENCIES = ("USD", "EUR", "JPY", "GBP", "CHF", "CAD", "AUD", "NZD")
PAIRS: dict[str, tuple[str, int]] = {
    "EUR": ("EURUSD", 1),
    "GBP": ("GBPUSD", 1),
    "AUD": ("AUDUSD", 1),
    "NZD": ("NZDUSD", 1),
    "JPY": ("USDJPY", -1),
    "CHF": ("USDCHF", -1),
    "CAD": ("USDCAD", -1),
}
"""Each non-USD currency's pair and whether the pair quotes USD per unit (+1) or the
currency per USD (-1)."""
AREAS: dict[str, tuple[str, ...]] = {
    "USD": ("USA",),
    "EUR": ("EA20", "EA19", "EA18"),
    "JPY": ("JPN",),
    "GBP": ("GBR",),
    "CHF": ("CHE",),
    "CAD": ("CAN",),
    "AUD": ("AUS",),
    "NZD": ("NZL",),
}
"""OECD areas per currency, in order of preference: the euro area under whichever code
the edition publishes, the newest first."""
COMPONENTS = ("inflation", "activity", "labour")
MEASURE = {"inflation": "CP", "activity": "PRVM", "labour": "UNEMP"}
UNIT = {"CP": "IX", "PRVM": "IX", "UNEMP": "PT_LF"}
ACTIVITY = {"CP": ("_T", "_Z"), "PRVM": ("BTE", "C"), "UNEMP": ("_T", "_Z")}
FIRST_DECISION = date(2006, 1, 1)
LAST_DECISION = date(2022, 11, 1)
STALE_MONTHS = 9
MIN_COMPONENTS = 2
LEGS = 2
WEIGHT = 0.5
LAGS = 3
T_BAR = 2.0
CHF_FLOOR = (date(2011, 9, 1), date(2015, 1, 1))
"""Decision months excluded from CHF in the reported floor-regime check (inclusive)."""
CRASH = (date(2008, 8, 1), date(2008, 12, 1))
"""Holding months of the reported 2008 window (inclusive)."""
NEW_YORK = ZoneInfo("America/New_York")


def month_index(d: date) -> int:
    return d.year * 12 + d.month - 1


def from_index(i: int) -> date:
    return date(i // 12, i % 12 + 1, 1)


def period_index(period: str) -> int:
    """'2004-01' or '2004-Q1' as the month index of the period's last month."""
    y, rest = int(period[:4]), period[5:]
    month = int(rest[1]) * 3 if rest.startswith("Q") else int(rest)
    return y * 12 + month - 1


# ---------- the signal ----------


Series = dict[int, float]
"""One measure for one economy in one edition: month index -> value."""


@dataclass
class Edition:
    """One edition's series per (currency, measure), and which choices were made."""

    series: dict[tuple[str, str], Series]
    notes: list[str] = field(default_factory=list)


def editions_from(frame: pl.DataFrame) -> dict[str, Edition]:
    """Every edition's chosen series: the currency's area (euro: the newest code present),
    the measure's unit, its preferred activity, monthly where both frequencies exist."""
    out: dict[str, Edition] = {}
    for (edition,), part in frame.group_by(["edition"]):
        ed = Edition({})
        for currency, areas in AREAS.items():
            for measure in MEASURE.values():
                rows = part.filter(
                    (pl.col("measure") == measure) & (pl.col("unit") == UNIT[measure])
                )
                chosen = None
                for area in areas:
                    for activity in ACTIVITY[measure]:
                        for freq in ("M", "Q"):
                            sel = rows.filter(
                                (pl.col("area") == area)
                                & (pl.col("activity") == activity)
                                & (pl.col("freq") == freq)
                            )
                            if not sel.is_empty():
                                chosen = (area, activity, freq, sel)
                                break
                        if chosen:
                            break
                    if chosen:
                        break
                if chosen is None:
                    continue
                area, activity, freq, sel = chosen
                if activity != ACTIVITY[measure][0]:
                    ed.notes.append(f"{currency} {measure}: {activity}")
                ed.series[(currency, measure)] = {
                    period_index(p): float(v) for p, v in sel.select("period", "value").iter_rows()
                }
        out[str(edition)] = ed
    return out


def component(series: Series | None, name: str, edition_month: int) -> tuple[float | None, int]:
    """The component's value from its latest observation, and that observation's month
    index (or -1 when the series is absent). None when stale or a needed value is absent."""
    if not series:
        return None, -1
    latest = max(series)
    if edition_month - latest > STALE_MONTHS:
        return None, latest
    if name == "labour":
        before = series.get(latest - 12)
        return (None if before is None else -(series[latest] - before)), latest
    now, year_ago, two_years = (series.get(latest - k) for k in (0, 12, 24))
    if now is None or year_ago is None or two_years is None or min(now, year_ago, two_years) <= 0:
        return None, latest
    return (now / year_ago - 1) - (year_ago / two_years - 1), latest


@dataclass(frozen=True)
class Signal:
    values: dict[str, dict[str, float]]
    """component -> currency -> value (only the ones present)."""
    observed: dict[tuple[str, str], int]
    """(currency, component) -> month index of the latest observation used."""
    missing: list[tuple[str, str]]


def signal(ed: Edition, edition_month: int) -> Signal:
    values: dict[str, dict[str, float]] = {c: {} for c in COMPONENTS}
    observed: dict[tuple[str, str], int] = {}
    missing = []
    for currency in CURRENCIES:
        for name in COMPONENTS:
            v, latest = component(ed.series.get((currency, MEASURE[name])), name, edition_month)
            if v is None:
                missing.append((currency, name))
            else:
                values[name][currency] = v
                observed[(currency, name)] = latest
    return Signal(values, observed, missing)


def revised_signal(latest: Edition, real_time: Signal) -> Signal:
    """The same components from a later (revised) edition, each ending at the observation
    month the real-time signal used: revisions, never later data."""
    values: dict[str, dict[str, float]] = {c: {} for c in COMPONENTS}
    missing = []
    for (currency, name), month in real_time.observed.items():
        series = latest.series.get((currency, MEASURE[name]), {})
        cut = {k: v for k, v in series.items() if k <= month}
        v, used = component(cut, name, month)
        if v is None or used != month:
            missing.append((currency, name))
        else:
            values[name][currency] = v
    return Signal(values, dict(real_time.observed), missing)


def ranks(values: Mapping[str, float]) -> dict[str, float]:
    """Average ranks scaled to 0-1, the highest value 1."""
    keys = sorted(values, key=lambda k: values[k])
    raw: dict[str, float] = {}
    i = 0
    while i < len(keys):
        j = i
        while j + 1 < len(keys) and values[keys[j + 1]] == values[keys[i]]:
            j += 1
        for k in keys[i : j + 1]:
            raw[k] = (i + j) / 2
        i = j + 1
    n = len(keys)
    return {k: (r / (n - 1) if n > 1 else 0.5) for k, r in raw.items()}


def scores(sig: Signal, among: Iterable[str], components: Sequence[str] = COMPONENTS,
           need: int = MIN_COMPONENTS) -> dict[str, float]:  # fmt: skip
    """Each currency's mean component rank among ``among``; currencies with fewer than
    ``need`` components sit out."""
    pool = set(among)
    per: dict[str, list[float]] = {c: [] for c in pool}
    for name in components:
        present = {c: v for c, v in sig.values[name].items() if c in pool}
        for c, r in ranks(present).items():
            per[c].append(r)
    return {c: statistics.fmean(rs) for c, rs in per.items() if len(rs) >= need}


def book(score: Mapping[str, float]) -> dict[str, float] | None:
    """+0.5 on the top 2, -0.5 on the bottom 2 (ties by currency code); None if fewer than 4."""
    if len(score) < 2 * LEGS:
        return None
    order = sorted(score, key=lambda c: (score[c], c))
    weights = dict.fromkeys(order[:LEGS], -WEIGHT)
    weights.update(dict.fromkeys(order[-LEGS:], WEIGHT))
    return weights


# ---------- the market side ----------


@dataclass(frozen=True)
class Close:
    at: datetime
    """The bar's close time (UTC)."""
    mid: float
    half_spread: float
    """Half the bid/ask at the close, as a share of the mid."""


def month_end_closes(frame: pl.DataFrame, day_end: fx.DayEnd) -> dict[date, tuple[date, Close]]:
    """Per month: the last trading day's bar (its trading date and close)."""
    out: dict[date, tuple[date, Close]] = {}
    for row in frame.sort("open_time").iter_rows(named=True):
        opened: datetime = row["open_time"]
        closed = opened + timedelta(days=1)
        day = closed.astimezone(NEW_YORK).date() if day_end == "ny" else opened.date()
        mid = float(row["close"])
        half = (float(row["ask_close"]) - float(row["bid_close"])) / 2 / mid
        out[date(day.year, day.month, 1)] = (day, Close(closed, mid, half))
    return out


@dataclass
class Market:
    """Month-end closes per pair, the dates they fall on, and nightly rates."""

    closes: dict[str, dict[date, tuple[date, Close]]]
    rate: Callable[[str, datetime], float]
    known_rate: Callable[[str, datetime], float | None]
    markup: float

    def end(self, month: date) -> datetime | None:
        """The month's close time, if every pair has a bar on the same last trading day."""
        got = [self.closes[p].get(month) for p in self.pairs]
        if any(g is None for g in got):
            return None
        days = {g[0] for g in got if g is not None}
        if len(days) != 1:
            return None
        return got[0][1].at  # type: ignore[index]

    @property
    def pairs(self) -> list[str]:
        return [p for p, _ in PAIRS.values()]  # AUDUSD is among them (the AUD view)

    def close(self, currency: str, month: date) -> Close:
        return self.closes[PAIRS[currency][0]][month][1]

    def excess(self, currency: str, start: date, stop: date) -> tuple[float, float, int]:
        """(spot return, rate-difference carry, nights) holding ``currency`` against USD from
        the close of month ``start`` to the close of month ``stop``."""
        a, b = self.close(currency, start), self.close(currency, stop)
        sign = PAIRS[currency][1]
        spot = b.mid / a.mid - 1 if sign > 0 else a.mid / b.mid - 1
        nights = round((b.at - a.at).total_seconds() / 86_400)
        carry = (
            sum(
                self.rate(currency, a.at + timedelta(days=k))
                - self.rate("USD", a.at + timedelta(days=k))
                for k in range(nights)
            )
            / 365
        )
        return spot, carry, nights


@dataclass(frozen=True)
class Month:
    decided: date
    """The decision month; held to the close of the next month."""
    weights: dict[str, float]
    gross: float
    net: float
    aud_net: float


def hold(
    market: Market,
    decided: date,
    weights: Mapping[str, float],
    before: Mapping[str, float],
    cache: dict[tuple[str, date], tuple[float, float, int]] | None = None,
) -> Month:
    """One month held from the close of ``decided`` to the next month's close."""
    nxt = from_index(month_index(decided) + 1)
    gross = cost = 0.0
    for c in set(weights) | set(before):
        if c == "USD":
            continue
        w = weights.get(c, 0.0)
        change = abs(w - before.get(c, 0.0))
        if change:
            cost += change * market.close(c, decided).half_spread
        if not w:
            continue
        key = (c, decided)
        if cache is None or key not in cache:
            got = market.excess(c, decided, nxt)
            if cache is not None:
                cache[key] = got
        else:
            got = cache[key]
        spot, carry, nights = got
        gross += w * (spot + carry)
        cost += abs(w) * market.markup * nights / 365
    net = gross - cost
    aud_open, aud_close = market.closes["AUDUSD"][decided][1], market.closes["AUDUSD"][nxt][1]
    return Month(decided, dict(weights), gross, net, net * aud_open.mid / aud_close.mid)


# ---------- statistics ----------


def newey_west(y: Sequence[float], x: Sequence[Sequence[float]] | None = None,
               lags: int = LAGS) -> tuple[list[float], list[float]]:  # fmt: skip
    """OLS of ``y`` on a constant (and ``x``'s columns): coefficients and Newey-West t-stats
    (Bartlett weights)."""
    yv = np.asarray(y, dtype=float)
    cols = [np.ones(len(yv))] + ([np.asarray(c, dtype=float) for c in x] if x else [])
    design = np.column_stack(cols)
    xtx_inv = np.linalg.inv(design.T @ design)
    beta = xtx_inv @ design.T @ yv
    u = yv - design @ beta
    g = design * u[:, None]
    s = g.T @ g
    for lag in range(1, lags + 1):
        w = 1 - lag / (lags + 1)
        gamma = g[lag:].T @ g[:-lag]
        s += w * (gamma + gamma.T)
    cov = xtx_inv @ s @ xtx_inv
    se = np.sqrt(np.diag(cov))
    return [float(b) for b in beta], [
        float(b / e) if e > 0 else math.nan for b, e in zip(beta, se, strict=True)
    ]


def mean_t(xs: Sequence[float]) -> tuple[float, float]:
    if len(xs) < LAGS + 2:
        return (statistics.fmean(xs) if xs else math.nan), math.nan
    b, t = newey_west(xs)
    return b[0], t[0]


# ---------- the study ----------


@dataclass
class Run:
    """The study on one day end."""

    day_end: str
    months: list[Month]
    skipped: list[tuple[date, str]]
    sit_outs: Counter[str]
    missing_components: Counter[tuple[str, str]]
    carry: dict[date, float]
    trend: dict[date, float]

    @property
    def gross(self) -> list[float]:
        return [m.gross for m in self.months]

    @property
    def net(self) -> list[float]:
        return [m.net for m in self.months]

    @property
    def gross_mean_t(self) -> tuple[float, float]:
        return mean_t(self.gross)

    @property
    def net_mean(self) -> float:
        return statistics.fmean(self.net) if self.net else math.nan

    @property
    def test1(self) -> bool:
        m, t = self.gross_mean_t
        return m > 0 and t >= T_BAR

    @property
    def test2(self) -> bool:
        return self.net_mean > 0

    def factor_fit(self) -> tuple[list[float], list[float], int]:
        both = [m for m in self.months if m.decided in self.carry and m.decided in self.trend]
        beta, t = newey_west(
            [m.gross for m in both],
            [[self.carry[m.decided] for m in both], [self.trend[m.decided] for m in both]],
        )
        return beta, t, len(both)

    @property
    def halves(self) -> tuple[float, float]:
        g = self.gross
        h = len(g) // 2
        return statistics.fmean(g[:h]), statistics.fmean(g[h:])


@dataclass
class Inputs:
    """Everything one day end needs, prepared once."""

    market: Market
    signals: dict[date, Signal]
    """Decision month -> the real-time signal (edition of the month before)."""
    revised: dict[date, Signal]


def prepare_signals(
    frame: pl.DataFrame, latest_edition: str
) -> tuple[dict[date, Signal], dict[date, Signal], list[str]]:
    """Real-time and revised signals per decision month, and the choices noted."""
    eds = editions_from(frame)
    latest = eds.get(latest_edition)
    real: dict[date, Signal] = {}
    revised: dict[date, Signal] = {}
    notes: list[str] = []
    for i in range(month_index(FIRST_DECISION), month_index(LAST_DECISION) + 1):
        decided = from_index(i)
        key = f"{from_index(i - 1):%Y%m}"
        ed = eds.get(key)
        if ed is None:
            continue
        sig = signal(ed, i - 1)
        real[decided] = sig
        notes.extend(f"{key} {n}" for n in ed.notes)
        if latest is not None:
            revised[decided] = revised_signal(latest, sig)
    return real, revised, notes


def run(inputs: Inputs, day_end: str, among: Callable[[date], Iterable[str]] | None = None,
        signals: Mapping[date, Signal] | None = None,
        components: Sequence[str] = COMPONENTS, need: int = MIN_COMPONENTS,
        factors: bool = True) -> Run:  # fmt: skip
    """The composite book month by month. ``among`` limits the currencies per month (leave
    one out, the CHF floor); ``signals`` swaps in the revised data."""
    market, sigs = inputs.market, signals if signals is not None else inputs.signals
    months: list[Month] = []
    skipped: list[tuple[date, str]] = []
    sit: Counter[str] = Counter()
    gone: Counter[tuple[str, str]] = Counter()
    carry: dict[date, float] = {}
    trend: dict[date, float] = {}
    before: dict[str, float] = {}
    cache: dict[tuple[str, date], tuple[float, float, int]] = {}
    for i in range(month_index(FIRST_DECISION), month_index(LAST_DECISION) + 1):
        decided, nxt = from_index(i), from_index(i + 1)
        sig = sigs.get(decided)
        if sig is None:
            skipped.append((decided, "no OECD edition"))
            before = {}
            continue
        if market.end(decided) is None or market.end(nxt) is None:
            skipped.append((decided, "a month-end bar missing"))
            before = {}
            continue
        pool = list(among(decided)) if among else list(CURRENCIES)
        for c, name in sig.missing:
            if c in pool:
                gone[(c, name)] += 1
        score = scores(sig, pool, components, need)
        sit.update(c for c in pool if c not in score)
        weights = book(score)
        if weights is None:
            skipped.append((decided, "fewer than 4 currencies scored"))
            before = {}
            continue
        months.append(hold(market, decided, weights, before, cache))
        before = weights
        if factors:
            c_book = carry_book(market, decided, pool)
            t_book = trend_book(market, decided, pool)
            if c_book is not None:
                carry[decided] = hold(market, decided, c_book, c_book, cache).gross
            if t_book is not None:
                trend[decided] = hold(market, decided, t_book, t_book, cache).gross
    return Run(day_end, months, skipped, sit, gone, carry, trend)


def carry_book(market: Market, decided: date, pool: Sequence[str]) -> dict[str, float] | None:
    at = market.end(decided)
    if at is None:
        return None
    known = {c: market.known_rate(c, at) for c in pool}
    if any(v is None for v in known.values()):
        return None
    return book({c: float(v) for c, v in known.items() if v is not None})


def trend_book(market: Market, decided: date, pool: Sequence[str]) -> dict[str, float] | None:
    start = from_index(month_index(decided) - 12)
    if market.end(start) is None:
        return None
    past = {"USD": 0.0} if "USD" in pool else {}
    for c in pool:
        if c != "USD":
            spot, carry, _ = market.excess(c, start, decided)
            past[c] = spot + carry
    return book(past)


# ---------- reporting ----------


@dataclass
class Result:
    ny: Run
    utc: Run
    leave_one_out: dict[str, float]
    alone: dict[str, tuple[float, float]]
    revised: tuple[float, float]
    no_chf_floor: tuple[float, float]
    overlap: dict[str, tuple[float, int]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def fit(self) -> tuple[list[float], list[float], int]:
        return self.ny.factor_fit()

    @property
    def test3(self) -> bool:
        beta, t, _ = self.fit
        return beta[0] > 0 and t[0] >= T_BAR

    @property
    def test4(self) -> bool:
        a, b = self.ny.halves
        return a > 0 and b > 0

    @property
    def test5(self) -> bool:
        return self.utc.test1 and self.utc.test2

    @property
    def test6(self) -> bool:
        return all(v > 0 for v in self.leave_one_out.values())

    @property
    def tests(self) -> list[bool]:
        return [self.ny.test1, self.ny.test2, self.test3, self.test4, self.test5, self.test6]

    @property
    def verdict(self) -> str:
        return "PROCEED" if all(self.tests) else "KILL"


def _without(left_out: str) -> Callable[[date], list[str]]:
    def among(_decided: date) -> list[str]:
        return [c for c in CURRENCIES if c != left_out]

    return among


def study(inputs_ny: Inputs, inputs_utc: Inputs) -> Result:
    ny = run(inputs_ny, "ny")
    utc = run(inputs_utc, "utc", factors=False)
    loo = {x: statistics.fmean(run(inputs_ny, "ny", among=_without(x), factors=False).gross)
           for x in CURRENCIES}  # fmt: skip
    alone = {name: mean_t(run(inputs_ny, "ny", components=[name], need=1, factors=False).gross)
             for name in COMPONENTS}  # fmt: skip
    revised = mean_t(run(inputs_ny, "ny", signals=inputs_ny.revised, factors=False).gross)

    def floor(d: date) -> list[str]:
        if CHF_FLOOR[0] <= d <= CHF_FLOOR[1]:
            return [c for c in CURRENCIES if c != "CHF"]
        return list(CURRENCIES)

    no_chf = mean_t(run(inputs_ny, "ny", among=floor, factors=False).gross)
    return Result(ny, utc, loo, alone, revised, no_chf)


def monthly_returns(times: Sequence[datetime], equity: Sequence[float]) -> dict[date, float]:
    """Calendar-month returns from an equity curve, labelled by the month they accrued in."""
    last: dict[date, float] = {}
    for t, e in zip(times, equity, strict=True):
        last[date(t.year, t.month, 1)] = e
    months = sorted(last)
    return {b: last[b] / last[a] - 1 for a, b in itertools.pairwise(months)
            if month_index(b) - month_index(a) == 1}  # fmt: skip


def correlation(ours: Run, theirs: Mapping[date, float]) -> tuple[float, int]:
    """Correlation of the gross monthly returns (labelled by the holding month) with
    another strategy's monthly returns, and the months in common."""
    pairs = [(m.gross, theirs[h]) for m in ours.months
             if (h := from_index(month_index(m.decided) + 1)) in theirs]  # fmt: skip
    if len(pairs) < 3:
        return math.nan, len(pairs)
    a, b = zip(*pairs, strict=True)
    return float(np.corrcoef(a, b)[0, 1]), len(pairs)


def format_result(r: Result) -> str:
    def pct(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x:+.2%}"

    def tt(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x:+.2f}"

    mark = {True: "pass", False: "FAIL"}
    m, t = r.ny.gross_mean_t
    beta, ft, n_fit = r.fit
    h1, h2 = r.ny.halves
    um, ut = r.utc.gross_mean_t
    years = len(r.ny.months) / 12
    sharpe = statistics.fmean(r.ny.gross) / statistics.stdev(r.ny.gross) * math.sqrt(12)
    net_sharpe = statistics.fmean(r.ny.net) / statistics.stdev(r.ny.net) * math.sqrt(12)
    lines = [
        "Economic momentum  ·  8 currencies, long 2 / short 2, monthly, OECD data as first "
        "published",
        "",
        f"  1. Gross            {pct(m)} a month over {len(r.ny.months)}, Newey-West t {tt(t)} "
        f"(2 needed): {mark[r.ny.test1]}",
        f"  2. Net              {pct(r.ny.net_mean)} a month after spreads and the markup: "
        f"{mark[r.ny.test2]}",
        f"  3. Beyond carry and trend  alpha {pct(beta[0])} a month, t {tt(ft[0])} (2 needed; "
        f"carry beta {beta[1]:+.2f}, trend beta {beta[2]:+.2f}, {n_fit} months): {mark[r.test3]}",
        f"  4. Halves           {pct(h1)} then {pct(h2)}: {mark[r.test4]}",
        f"  5. 00:00 UTC days   gross {pct(um)} (t {tt(ut)}), net {pct(r.utc.net_mean)}: "
        f"{mark[r.test5]}",
        "  6. Leave one out    "
        + ", ".join(f"{c} {pct(v)}" for c, v in r.leave_one_out.items())
        + f": {mark[r.test6]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
        f"    Annualised: gross {statistics.fmean(r.ny.gross) * 12:+.1%} (Sharpe {sharpe:.2f}), "
        f"net {r.ny.net_mean * 12:+.1%} (Sharpe {net_sharpe:.2f}), over {years:.1f} years",
        "    Each component alone: "
        + ", ".join(f"{n} {pct(a)} (t {tt(b)})" for n, (a, b) in r.alone.items()),
        f"    Revised data (the latest edition, same observation months): {pct(r.revised[0])} "
        f"(t {tt(r.revised[1])}) against {pct(m)} as first published",
        f"    Without CHF over 2011-09 to 2015-01: {pct(r.no_chf_floor[0])} (t "
        f"{tt(r.no_chf_floor[1])})",
    ]
    crash = [x for x in r.ny.months
             if CRASH[0] <= from_index(month_index(x.decided) + 1) <= CRASH[1]]  # fmt: skip
    crash_carry = [r.ny.carry[x.decided] for x in crash if x.decided in r.ny.carry]
    lines.append(
        f"    2008-08 to 2008-12 (held): economic momentum {sum(x.gross for x in crash):+.1%}, "
        f"carry factor {sum(crash_carry):+.1%}"
    )
    longs, shorts = Counter[str](), Counter[str]()
    turnover = 0.0
    prev: dict[str, float] = {}
    gross_exposure = []
    for x in r.ny.months:
        longs.update(c for c, w in x.weights.items() if w > 0)
        shorts.update(c for c, w in x.weights.items() if w < 0)
        turnover += sum(abs(x.weights.get(c, 0) - prev.get(c, 0)) for c in PAIRS)
        prev = x.weights
        gross_exposure.append(sum(abs(w) for c, w in x.weights.items() if c != "USD"))
    lines.append(
        "    Months long / short: " + ", ".join(f"{c} {longs[c]}/{shorts[c]}" for c in CURRENCIES)
    )
    lines.append(
        f"    Pair turnover {turnover / years:.1f}x a year; average pair gross "
        f"{statistics.fmean(gross_exposure):.2f}x"
    )
    lines.append(
        f"    AUD account: net {statistics.fmean(x.aud_net for x in r.ny.months):+.2%} a month"
    )
    if r.ny.missing_components:
        lines.append(
            "    Components missing (currency-months): "
            + ", ".join(f"{c} {n} {k}" for (c, n), k in sorted(r.ny.missing_components.items()))
        )
    if r.ny.sit_outs:
        lines.append(
            "    Currencies sitting out (months): "
            + ", ".join(f"{c} {k}" for c, k in sorted(r.ny.sit_outs.items()))
        )
    for run_ in (r.ny, r.utc):
        if run_.skipped:
            lines.append(
                f"    Months skipped ({run_.day_end}): "
                + ", ".join(f"{d:%Y-%m} ({why})" for d, why in run_.skipped)
            )
    for name, (c, n) in r.overlap.items():
        lines.append(f"    Correlation with {name}: {tt(c)} over {n} months")
    if r.notes:
        counted = Counter(n.split(" ", 1)[1] for n in r.notes)
        lines.append(
            "    Series choices: "
            + ", ".join(f"{k} in {v} editions" for k, v in sorted(counted.items()))
        )
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    beta, t, _ = r.fit
    doc: dict[str, Any] = {
        "name": "economic-momentum",
        "note": slug,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "tests": r.tests,
        "months": len(r.ny.months),
        "gross_mean": r.ny.gross_mean_t[0],
        "gross_t": r.ny.gross_mean_t[1],
        "net_mean": r.ny.net_mean,
        "alpha": beta[0],
        "alpha_t": t[0],
        "utc_gross_mean": r.utc.gross_mean_t[0],
        "utc_net_mean": r.utc.net_mean,
        "leave_one_out": r.leave_one_out,
        "report": report,
    }
    target = Path(data_dir) / "studies" / "economic-momentum.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
