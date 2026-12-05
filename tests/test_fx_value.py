"""The FX value study (note does-real-exchange-rate-value-pick-currencies)."""

from __future__ import annotations

import math
import random
from datetime import date
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import oecd_revisions as oecd
from kestrel.studies import economic_momentum as em
from kestrel.studies import fx_value as fv
from tests.test_economic_momentum import csv_rows, frame_of, market_of


def monthly(first: date, values: list[float]) -> dict[int, float]:
    start = em.month_index(first)
    return {start + k: v for k, v in enumerate(values)}


# ---------- the OECD fetch ----------


def test_cpi_fetch_asks_for_cpi_alone_and_six_years() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=csv_rows([("USA", "M", "CP", "IX", "_T", "200704",
                                                   "2001-01", 100.0)]))  # fmt: skip

    http = httpx.Client(transport=httpx.MockTransport(handler))
    frame, _ = oecd.fetch(http, ["200704"], sleep=lambda _: None, measures=("CP",),
                          years_before=6)  # fmt: skip
    assert "..CP..." in calls[0]
    assert "startPeriod=2001-01" in calls[0]
    assert frame.height == 1


def test_the_cpi_file_is_apart_from_the_economic_momentum_file(tmp_path: Path) -> None:
    assert oecd.path(tmp_path, oecd.CPI_6Y) != oecd.path(tmp_path)
    with pytest.raises(oecd.RevisionsError, match="--cpi-6y"):
        oecd.load(tmp_path, oecd.CPI_6Y)


# ---------- the signal ----------


def test_cpi_change_is_the_log_change_over_five_years() -> None:
    series = monthly(date(2002, 1, 1), [100 * 1.002**k for k in range(61)])  # to 2007-01
    v, latest = fv.cpi_change(series, em.month_index(date(2007, 3, 1)))
    assert latest == em.month_index(date(2007, 1, 1))
    assert v == pytest.approx(60 * math.log(1.002))


def test_a_quarterly_series_uses_twenty_quarters() -> None:
    series = {em.period_index(f"{2002 + q // 4}-Q{q % 4 + 1}"): 100 + q for q in range(21)}
    v, latest = fv.cpi_change(series, em.period_index("2007-Q1") + 2)
    assert latest == em.period_index("2007-Q1")
    assert v == pytest.approx(math.log(120 / 100))


def test_a_stale_or_gappy_series_is_missing_never_filled() -> None:
    series = monthly(date(2002, 1, 1), [100.0] * 61)
    assert fv.cpi_change(series, em.month_index(date(2007, 11, 1)))[0] is None  # 10 months old
    del series[em.month_index(date(2002, 1, 1))]
    assert fv.cpi_change(series, em.month_index(date(2007, 2, 1)))[0] is None
    assert fv.cpi_change(None, 0) == (None, -1)


def test_revised_cpi_uses_the_same_observation_months() -> None:
    real = fv.Cpi({"USD": 0.1}, {"USD": em.month_index(date(2007, 1, 1))}, [])
    later = monthly(date(2002, 1, 1), [100.0] * 60 + [120.0, 999.0])  # 2007-02 is new data
    ed = em.Edition({("USD", "CP"): later})
    got = fv.revised_cpi(ed, real)
    assert got.change["USD"] == pytest.approx(math.log(1.2))


def months_between(first: date, last: date) -> list[date]:
    return [em.from_index(i) for i in range(em.month_index(first), em.month_index(last) + 1)]


def test_value_signal_signs_for_direct_and_inverted_pairs() -> None:
    months = months_between(date(2002, 5, 1), date(2007, 5, 1))
    prices = {p: [1.0] * len(months) for p, _ in em.PAIRS.values()}
    prices["EURUSD"][-1] = 1.2  # the euro rose 20% against the dollar
    prices["USDJPY"][-1] = 1.2  # the yen fell
    mk = market_of(prices, months, {})
    cpi = fv.Cpi(dict.fromkeys(fv.CURRENCIES, 0.1) | {"EUR": 0.0}, {}, [])
    v = fv.values(mk, date(2007, 5, 1), cpi, fv.CURRENCIES)
    assert v["USD"] == 0
    assert v["EUR"] == pytest.approx(math.log(1.2) + 0.0 - 0.1)
    assert v["JPY"] == pytest.approx(-math.log(1.2))
    assert v["GBP"] == pytest.approx(0.0)
    no_us = fv.Cpi({"EUR": 0.1}, {}, ["USD"])
    assert fv.values(mk, date(2007, 5, 1), no_us, fv.CURRENCIES) == {}


def test_the_book_buys_the_cheapest_and_sells_the_dearest() -> None:
    v = {"USD": 0.0, "EUR": -0.3, "JPY": -0.2, "GBP": 0.1, "CHF": 0.4, "CAD": 0.05}
    assert fv.book(v) == {"EUR": 0.5, "JPY": 0.5, "GBP": -0.5, "CHF": -0.5}
    assert fv.book({"USD": 0.0, "EUR": 0.1, "JPY": 0.2}) is None


def test_a_decision_reads_only_the_edition_before_it() -> None:
    rows = []
    for edition, step in (("200704", 1.001), ("200705", 1.01)):
        for c, areas in em.AREAS.items():
            for k in range(61):  # 2002-02 .. 2007-02
                period = f"{2002 + (k + 1) // 12}-{(k + 1) % 12 + 1:02d}"
                v = 100 * (step if c == "USD" else 1.0) ** k
                rows.append((areas[-1], "M", "CP", "IX", "_T", edition, period, v))
    real, revised = fv.prepare_cpi(frame_of(rows), frame_of(rows), "200705")
    assert real[date(2007, 5, 1)].change["USD"] == pytest.approx(60 * math.log(1.001))
    assert real[date(2007, 6, 1)].change["USD"] == pytest.approx(60 * math.log(1.01))
    assert revised[date(2007, 5, 1)].change["USD"] == pytest.approx(60 * math.log(1.01))


# ---------- a synthetic market ----------


def synthetic(effect: float, seed: int = 5) -> fv.Inputs:
    """Each month every currency gets a random value signal v (CPI set so the real-rate
    change equals it); next month it moves by -``effect`` times v plus noise."""
    rnd = random.Random(seed)
    first = em.month_index(fv.FIRST_DECISION) - fv.SPAN
    last = em.month_index(fv.LAST_DECISION) + 1
    months = [em.from_index(i) for i in range(first, last + 1)]
    level = dict.fromkeys(fv.CURRENCIES, 1.0)
    path: dict[str, list[float]] = {c: [] for c in fv.CURRENCIES}
    wanted: dict[date, dict[str, float]] = {}
    pending = dict.fromkeys(fv.CURRENCIES, 0.0)
    for m in months:
        for c in fv.CURRENCIES:
            level[c] *= math.exp(pending[c] + rnd.gauss(0, 0.02))
            path[c].append(level[c] / level["USD"])
        v = {c: rnd.gauss(0, 1) for c in fv.CURRENCIES if c != "USD"}
        wanted[m] = v
        pending = {c: -effect * x for c, x in v.items()} | {"USD": 0.0}
    prices = {}
    for c, (pair, sign) in em.PAIRS.items():
        prices[pair] = path[c] if sign > 0 else [1 / x for x in path[c]]
    mk = market_of(prices, months, {}, half=0.0001, markup=0.01)
    cpi: dict[date, fv.Cpi] = {}
    for i, m in enumerate(months):
        if i < fv.SPAN:
            continue
        change = {"USD": 0.0}
        for c in wanted[m]:
            spot = math.log(path[c][i] / path[c][i - fv.SPAN])
            change[c] = wanted[m][c] - spot
        cpi[m] = fv.Cpi(change, dict.fromkeys(change, 0), [])
    return fv.Inputs(mk, cpi, cpi)


def test_a_real_effect_proceeds_and_none_is_killed() -> None:
    inputs = synthetic(0.01)
    strong = fv.study(inputs, synthetic(0.01))
    assert len(strong.ny.months) == 187
    assert strong.tests == [True] * 7
    assert strong.verdict == "PROCEED"
    first = strong.ny.months[0]
    v = fv.values(inputs.market, first.decided, inputs.cpi[first.decided], fv.CURRENCIES)
    longs = {c for c, w in first.weights.items() if w > 0}
    assert longs == set(sorted(v, key=lambda c: (v[c], c))[:2])  # the cheapest two
    report = fv.format_result(strong)
    assert "Verdict: PROCEED" in report
    assert "Max drawdown" in report
    none = fv.study(synthetic(0.0), synthetic(0.0))
    assert none.verdict == "KILL"


def test_without_the_best_year_and_drawdown() -> None:
    months = [em.Month(date(2009, 11, 1), {}, 0.5, 0.0, 0.0),
              em.Month(date(2009, 12, 1), {}, -0.1, 0.0, 0.0),  # held in 2010
              em.Month(date(2010, 1, 1), {}, 0.2, 0.0, 0.0)]  # fmt: skip
    r = fv.Run("ny", months, [], fv.Counter(), {}, {})
    assert r.by_year() == {2009: 0.5, 2010: pytest.approx(0.1)}
    assert r.without_best_year() == (2009, pytest.approx(0.05))
    assert r.post_crisis == pytest.approx(0.05)
    assert fv.max_drawdown([0.1, -0.5, 0.2]) == pytest.approx(-0.5)


# ---------- the note gate and the holdout ----------


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["fx-study", "fx-value", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "does-real-exchange-rate-value-pick-currencies" in got.output


def test_nothing_reaches_the_forex_holdout() -> None:
    assert date(2022, 11, 1) == fv.LAST_DECISION
    assert em.from_index(em.month_index(fv.LAST_DECISION) + 1) < date(2023, 1, 1)
