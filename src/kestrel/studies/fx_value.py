"""Does real-exchange-rate value pick currencies? (note
does-real-exchange-rate-value-pick-currencies; a raw-effect study, run once, not a trial).

At the close of each month's last daily bar (decisions 2007-05 to 2022-11), each of the 8
currencies of the forex universe gets a value signal: the 5-year change in its real
exchange rate against USD,

    v_c = (log spot of c in USD at the decision close - the same 60 month-ends earlier)
        + (log CPI_c - log CPI_US, each over the 60 months, or 20 quarters, ending at the
           series' latest observation in the OECD edition of the month before).

Both CPI ends come from that one edition (``kestrel.data.oecd_revisions``, data as first
published), so a rebase inside an edition cancels. USD's v is 0. A currency's CPI is
missing when its latest observation is more than 9 months before the edition month or a
value it needs is absent; it then sits out. The book is +0.5 on the 2 lowest v (cheapest)
and -0.5 on the 2 highest (dearest), dollar-neutral, through the USD pairs; holding,
costs, statistics and the carry and trend factors are the economic-momentum study's
(``kestrel.studies.economic_momentum``), so only the signal differs.

Tests (all needed): (1) gross mean > 0 with Newey-West t (3 lags) >= 2; (2) net mean > 0;
(3) the intercept of gross on the carry and trend factors > 0 with Newey-West t >= 2;
(4) gross mean > 0 in both halves of the months by count, and over the months held from
2010-01 on; (5) without the calendar year (of the month held) with the highest gross total,
the gross mean stays > 0; (6) tests 1 and 2 on 00:00 UTC bars; (7) with each currency left
out in turn, the gross mean stays > 0.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from kestrel.atomic import write_atomically
from kestrel.studies import economic_momentum as em

CURRENCIES = em.CURRENCIES
FIRST_DECISION = date(2007, 5, 1)
LAST_DECISION = date(2022, 11, 1)
YEARS = 5
SPAN = 12 * YEARS
"""Months in the value window (20 quarters for a quarterly series: the same month span)."""
STALE_MONTHS = 9
POST_CRISIS = date(2010, 1, 1)
"""Test 4's second window: months held from here on."""


# ---------- the signal ----------


@dataclass(frozen=True)
class Cpi:
    """One decision month's CPI side: each currency's 5-year log change and the month of the
    latest observation used."""

    change: dict[str, float]
    observed: dict[str, int]
    missing: list[str]


def cpi_change(series: em.Series | None, edition_month: int) -> tuple[float | None, int]:
    """The log change over SPAN months ending at the series' latest observation, and that
    observation's month index (-1 when absent). None when stale or a value is absent."""
    if not series:
        return None, -1
    latest = max(series)
    if edition_month - latest > STALE_MONTHS:
        return None, latest
    now, before = series.get(latest), series.get(latest - SPAN)
    if now is None or before is None or now <= 0 or before <= 0:
        return None, latest
    return math.log(now / before), latest


def cpi_of(ed: em.Edition, edition_month: int) -> Cpi:
    change: dict[str, float] = {}
    observed: dict[str, int] = {}
    missing = []
    for c in CURRENCIES:
        v, latest = cpi_change(ed.series.get((c, "CP")), edition_month)
        if v is None:
            missing.append(c)
        else:
            change[c] = v
            observed[c] = latest
    return Cpi(change, observed, missing)


def revised_cpi(latest: em.Edition, real_time: Cpi) -> Cpi:
    """The same changes from a later (revised) edition, each over the observation months the
    real-time signal used: revisions, never later data."""
    change: dict[str, float] = {}
    missing = []
    for c, month in real_time.observed.items():
        series = latest.series.get((c, "CP"), {})
        cut = {k: v for k, v in series.items() if k <= month}
        v, used = cpi_change(cut, month)
        if v is None or used != month:
            missing.append(c)
        else:
            change[c] = v
    return Cpi(change, dict(real_time.observed), missing)


def prepare_cpi(
    frame: Any, revised_frame: Any | None = None, revised_edition: str | None = None
) -> tuple[dict[date, Cpi], dict[date, Cpi]]:
    """Real-time and revised CPI sides per decision month (the edition of the month before)."""
    eds = em.editions_from(frame)
    latest = None
    if revised_frame is not None and revised_edition is not None:
        latest = em.editions_from(revised_frame).get(revised_edition)
    real: dict[date, Cpi] = {}
    revised: dict[date, Cpi] = {}
    for i in range(em.month_index(FIRST_DECISION), em.month_index(LAST_DECISION) + 1):
        ed = eds.get(f"{em.from_index(i - 1):%Y%m}")
        if ed is None:
            continue
        got = cpi_of(ed, i - 1)
        real[em.from_index(i)] = got
        if latest is not None:
            revised[em.from_index(i)] = revised_cpi(latest, got)
    return real, revised


def spot_change(market: em.Market, currency: str, decided: date) -> float | None:
    """Log change of ``currency``'s value in USD over SPAN month-end closes to ``decided``."""
    pair, sign = em.PAIRS[currency]
    then = market.closes[pair].get(em.from_index(em.month_index(decided) - SPAN))
    now = market.closes[pair].get(decided)
    if then is None or now is None:
        return None
    return sign * math.log(now[1].mid / then[1].mid)


def values(market: em.Market, decided: date, cpi: Cpi, pool: Iterable[str]) -> dict[str, float]:
    """v per currency in ``pool`` that has one (none at all without US CPI)."""
    if "USD" not in cpi.change:
        return {}
    out: dict[str, float] = {}
    for c in pool:
        if c == "USD":
            out[c] = 0.0
            continue
        spot = spot_change(market, c, decided)
        if spot is None or c not in cpi.change:
            continue
        out[c] = spot + cpi.change[c] - cpi.change["USD"]
    return out


def book(v: Mapping[str, float]) -> dict[str, float] | None:
    """+0.5 on the 2 cheapest (lowest v), -0.5 on the 2 dearest; ties by currency code."""
    return em.book({c: -x for c, x in v.items()})


# ---------- the study ----------


@dataclass
class Run:
    day_end: str
    months: list[em.Month]
    skipped: list[tuple[date, str]]
    sit_outs: Counter[str]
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
        return em.mean_t(self.gross)

    @property
    def net_mean(self) -> float:
        return statistics.fmean(self.net) if self.net else math.nan

    @property
    def test1(self) -> bool:
        m, t = self.gross_mean_t
        return m > 0 and t >= em.T_BAR

    @property
    def test2(self) -> bool:
        return self.net_mean > 0

    def factor_fit(self) -> tuple[list[float], list[float], int]:
        both = [m for m in self.months if m.decided in self.carry and m.decided in self.trend]
        beta, t = em.newey_west(
            [m.gross for m in both],
            [[self.carry[m.decided] for m in both], [self.trend[m.decided] for m in both]],
        )
        return beta, t, len(both)

    @property
    def halves(self) -> tuple[float, float]:
        g = self.gross
        h = len(g) // 2
        return statistics.fmean(g[:h]), statistics.fmean(g[h:])

    @property
    def post_crisis(self) -> float:
        got = [m.gross for m in self.months if held(m) >= POST_CRISIS]
        return statistics.fmean(got) if got else math.nan

    def by_year(self) -> dict[int, float]:
        out: dict[int, float] = {}
        for m in self.months:
            out[held(m).year] = out.get(held(m).year, 0.0) + m.gross
        return out

    def without_best_year(self) -> tuple[int, float]:
        years = self.by_year()
        best = max(years, key=lambda y: (years[y], y))
        rest = [m.gross for m in self.months if held(m).year != best]
        return best, (statistics.fmean(rest) if rest else math.nan)


def held(m: em.Month) -> date:
    """The month a decision's return accrues in."""
    return em.from_index(em.month_index(m.decided) + 1)


@dataclass
class Inputs:
    market: em.Market
    cpi: dict[date, Cpi]
    revised: dict[date, Cpi]


def run(inputs: Inputs, day_end: str, among: Callable[[date], Iterable[str]] | None = None,
        cpi: Mapping[date, Cpi] | None = None, factors: bool = True) -> Run:  # fmt: skip
    market, sides = inputs.market, cpi if cpi is not None else inputs.cpi
    months: list[em.Month] = []
    skipped: list[tuple[date, str]] = []
    sit: Counter[str] = Counter()
    carry: dict[date, float] = {}
    trend: dict[date, float] = {}
    before: dict[str, float] = {}
    cache: dict[tuple[str, date], tuple[float, float, int]] = {}
    for i in range(em.month_index(FIRST_DECISION), em.month_index(LAST_DECISION) + 1):
        decided, nxt = em.from_index(i), em.from_index(i + 1)
        side = sides.get(decided)
        if side is None:
            skipped.append((decided, "no OECD edition"))
            before = {}
            continue
        if market.end(decided) is None or market.end(nxt) is None:
            skipped.append((decided, "a month-end bar missing"))
            before = {}
            continue
        pool = list(among(decided)) if among else list(CURRENCIES)
        v = values(market, decided, side, pool)
        sit.update(c for c in pool if c not in v)
        weights = book(v)
        if weights is None:
            skipped.append((decided, "fewer than 4 currencies valued"))
            before = {}
            continue
        months.append(em.hold(market, decided, weights, before, cache))
        before = weights
        if factors:
            c_book = em.carry_book(market, decided, pool)
            t_book = em.trend_book(market, decided, pool)
            if c_book is not None:
                carry[decided] = em.hold(market, decided, c_book, c_book, cache).gross
            if t_book is not None:
                trend[decided] = em.hold(market, decided, t_book, t_book, cache).gross
    return Run(day_end, months, skipped, sit, carry, trend)


@dataclass
class Result:
    ny: Run
    utc: Run
    leave_one_out: dict[str, float]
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
        return beta[0] > 0 and t[0] >= em.T_BAR

    @property
    def test4(self) -> bool:
        a, b = self.ny.halves
        return a > 0 and b > 0 and self.ny.post_crisis > 0

    @property
    def test5(self) -> bool:
        return self.ny.without_best_year()[1] > 0

    @property
    def test6(self) -> bool:
        return self.utc.test1 and self.utc.test2

    @property
    def test7(self) -> bool:
        return all(v > 0 for v in self.leave_one_out.values())

    @property
    def tests(self) -> list[bool]:
        return [self.ny.test1, self.ny.test2, self.test3, self.test4, self.test5, self.test6,
                self.test7]  # fmt: skip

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
    revised = em.mean_t(run(inputs_ny, "ny", cpi=inputs_ny.revised, factors=False).gross)

    def floor(d: date) -> list[str]:
        if em.CHF_FLOOR[0] <= d <= em.CHF_FLOOR[1]:
            return [c for c in CURRENCIES if c != "CHF"]
        return list(CURRENCIES)

    no_chf = em.mean_t(run(inputs_ny, "ny", among=floor, factors=False).gross)
    return Result(ny, utc, loo, revised, no_chf)


def correlation(ours: Run, theirs: Mapping[date, float]) -> tuple[float, int]:
    """Gross monthly returns (by the month held) against another monthly series."""
    as_em = em.Run(ours.day_end, ours.months, [], Counter(), Counter(), {}, {})
    return em.correlation(as_em, theirs)


def by_held(series: Mapping[date, float]) -> dict[date, float]:
    """A series keyed by decision month, re-keyed by the month held."""
    return {em.from_index(em.month_index(d) + 1): v for d, v in series.items()}


def max_drawdown(returns: Sequence[float]) -> float:
    equity, peak, worst = 1.0, 1.0, 0.0
    for r in returns:
        equity *= 1 + r
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1)
    return worst


def format_result(r: Result) -> str:
    def pct(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x:+.2%}"

    def tt(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x:+.2f}"

    mark = {True: "pass", False: "FAIL"}
    m, t = r.ny.gross_mean_t
    beta, ft, n_fit = r.fit
    h1, h2 = r.ny.halves
    best, rest = r.ny.without_best_year()
    um, ut = r.utc.gross_mean_t
    years = len(r.ny.months) / 12
    sharpe = statistics.fmean(r.ny.gross) / statistics.stdev(r.ny.gross) * math.sqrt(12)
    net_sharpe = statistics.fmean(r.ny.net) / statistics.stdev(r.ny.net) * math.sqrt(12)
    lines = [
        "FX value  ·  8 currencies, long the 2 cheapest / short the 2 dearest by the 5-year "
        "real exchange rate, monthly, CPI as first published",
        "",
        f"  1. Gross            {pct(m)} a month over {len(r.ny.months)}, Newey-West t {tt(t)} "
        f"(2 needed): {mark[r.ny.test1]}",
        f"  2. Net              {pct(r.ny.net_mean)} a month after spreads and the markup: "
        f"{mark[r.ny.test2]}",
        f"  3. Beyond carry and trend  alpha {pct(beta[0])} a month, t {tt(ft[0])} (2 needed; "
        f"carry beta {beta[1]:+.2f}, trend beta {beta[2]:+.2f}, {n_fit} months): {mark[r.test3]}",
        f"  4. Halves and 2010+  {pct(h1)} then {pct(h2)}; held from 2010-01 "
        f"{pct(r.ny.post_crisis)}: {mark[r.test4]}",
        f"  5. Not one year     without {best} (the best), {pct(rest)}: {mark[r.test5]}",
        f"  6. 00:00 UTC days   gross {pct(um)} (t {tt(ut)}), net {pct(r.utc.net_mean)}: "
        f"{mark[r.test6]}",
        "  7. Leave one out    "
        + ", ".join(f"{c} {pct(v)}" for c, v in r.leave_one_out.items())
        + f": {mark[r.test7]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
        f"    Annualised: gross {statistics.fmean(r.ny.gross) * 12:+.1%} (Sharpe {sharpe:.2f}), "
        f"net {r.ny.net_mean * 12:+.1%} (Sharpe {net_sharpe:.2f}), over {years:.1f} years",
        "    By year (gross, held): "
        + ", ".join(f"{y} {v:+.1%}" for y, v in sorted(r.ny.by_year().items())),
        f"    Revised CPI (the latest edition, same observation months): {pct(r.revised[0])} "
        f"(t {tt(r.revised[1])}) against {pct(m)} as first published",
        f"    Without CHF over 2011-09 to 2015-01: {pct(r.no_chf_floor[0])} (t "
        f"{tt(r.no_chf_floor[1])})",
    ]
    crash = [x for x in r.ny.months if em.CRASH[0] <= held(x) <= em.CRASH[1]]
    crash_carry = [r.ny.carry[x.decided] for x in crash if x.decided in r.ny.carry]
    lines.append(
        f"    2008-08 to 2008-12 (held): value {sum(x.gross for x in crash):+.1%}, "
        f"carry factor {sum(crash_carry):+.1%}"
    )
    longs, shorts = Counter[str](), Counter[str]()
    turnover = 0.0
    prev: dict[str, float] = {}
    gross_exposure = []
    for x in r.ny.months:
        longs.update(c for c, w in x.weights.items() if w > 0)
        shorts.update(c for c, w in x.weights.items() if w < 0)
        turnover += sum(abs(x.weights.get(c, 0) - prev.get(c, 0)) for c in em.PAIRS)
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
        f"    Max drawdown (net, monthly): USD {max_drawdown(r.ny.net):.1%}, AUD account "
        f"{max_drawdown([x.aud_net for x in r.ny.months]):.1%}"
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
        lines.append("    Notes: " + "; ".join(r.notes))
    return "\n".join(lines)


def save(r: Result, slug: str, report: str, data_dir: Path | str, commit: str | None) -> Path:
    beta, t, _ = r.fit
    doc: dict[str, Any] = {
        "name": "fx-value",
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
    target = Path(data_dir) / "studies" / "fx-value.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target
