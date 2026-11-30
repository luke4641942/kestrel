"""The economic-momentum study (note does-economic-momentum-pick-currencies): the OECD
editions read as first published, the components and their staleness, ranks and the book,
costs, the statistics, a synthetic market with and without the effect, and the note gate."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import numpy as np
import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import oecd_revisions as oecd
from kestrel.studies import economic_momentum as em

# ---------- the OECD data ----------

CSV_HEAD = "DATAFLOW,REF_AREA,FREQ,MEASURE,UNIT_MEASURE,ACTIVITY,EDITION,TIME_PERIOD,OBS_VALUE\n"


def csv_rows(rows: list[tuple[str, str, str, str, str, str, str, float]]) -> str:
    return CSV_HEAD + "".join(f"X,{a},{f},{m},{u},{act},{e},{p},{v}\n"
                              for a, f, m, u, act, e, p, v in rows)  # fmt: skip


def test_parse_keeps_nothing_after_2022() -> None:
    text = csv_rows([
        ("USA", "M", "CP", "IX", "_T", "202611", "2022-12", 300.0),
        ("USA", "M", "CP", "IX", "_T", "202611", "2023-01", 301.0),
        ("AUS", "Q", "CP", "IX", "_T", "202611", "2023-Q1", 130.0),
    ])  # fmt: skip
    frame = oecd.parse(text)
    assert frame["period"].to_list() == ["2022-12"]


def test_fetch_reports_empty_editions_and_refuses_duplicates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        edition = str(request.url).split("...")[1].split("?")[0]
        assert request.headers["User-Agent"] == "kestrel-research/0.1"
        if edition == "200601":
            return httpx.Response(404, text="NoResultsFound")
        row = ("USA", "M", "CP", "IX", "_T", edition, "2005-11", 100.0)
        rows = [row, row] if edition == "200603" else [row]
        return httpx.Response(200, text=csv_rows(rows))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    frame, empty = oecd.fetch(http, ["200601", "200602"], sleep=lambda _: None, batch_size=1)
    assert empty == ["200601"]
    assert frame["edition"].to_list() == ["200602"]
    with pytest.raises(oecd.RevisionsError, match="duplicate"):
        oecd.fetch(http, ["200603"], sleep=lambda _: None, batch_size=1)

    def other(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=csv_rows([("USA", "M", "CP", "IX", "_T", "199901",
                                                   "1998-11", 1.0)]))  # fmt: skip

    with pytest.raises(oecd.RevisionsError, match="another edition"):
        oecd.fetch(httpx.Client(transport=httpx.MockTransport(other)), ["200602"],
                   sleep=lambda _: None)  # fmt: skip


def test_fetch_batches_editions_and_waits_out_the_rate_limit() -> None:
    calls: list[str] = []
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        editions = str(request.url).split("...")[1].split("?")[0].split("+")
        rows = [("USA", "M", "CP", "IX", "_T", e, "2005-11", 100.0) for e in editions
                if e != "200602"]  # fmt: skip
        return httpx.Response(200, text=csv_rows(rows))

    http = httpx.Client(transport=httpx.MockTransport(handler))
    frame, empty = oecd.fetch(http, ["200601", "200602", "200603"], sleep=waits.append,
                              batch_size=2)  # fmt: skip
    assert len(calls) == 3  # a 429, then two batches
    assert "200601+200602" in calls[1]
    assert "startPeriod=2003-01" in calls[1]
    assert waits[0] == 7
    assert empty == ["200602"]
    assert sorted(frame["edition"].to_list()) == ["200601", "200603"]


def test_editions_run_month_by_month() -> None:
    assert oecd.editions("200511", "200602") == ["200511", "200512", "200601", "200602"]


# ---------- choosing series ----------


def frame_of(rows: list[tuple[str, str, str, str, str, str, str, float]]) -> pl.DataFrame:
    return oecd.parse(csv_rows(rows))


def test_series_choices_euro_code_activity_and_frequency() -> None:
    rows = [
        ("EA18", "M", "CP", "IX", "_T", "201502", "2015-01", 1.0),
        ("EA19", "M", "CP", "IX", "_T", "201502", "2015-01", 2.0),
        ("USA", "M", "PRVM", "IX", "C", "201502", "2015-01", 3.0),
        ("GBR", "M", "PRVM", "IX", "BTE", "201502", "2015-01", 4.0),
        ("GBR", "Q", "PRVM", "IX", "BTE", "201502", "2014-Q4", 5.0),
        ("JPN", "M", "UNEMP", "PC", "_T", "201502", "2015-01", 9.0),  # wrong unit: ignored
    ]
    ed = em.editions_from(frame_of(rows))["201502"]
    jan = em.month_index(date(2015, 1, 1))
    assert ed.series[("EUR", "CP")] == {jan: 2.0}  # the newest euro code
    assert ed.series[("USD", "PRVM")] == {jan: 3.0}  # manufacturing when no BTE
    assert "USD PRVM: C" in ed.notes
    assert ed.series[("GBP", "PRVM")] == {jan: 4.0}  # monthly over quarterly
    assert ("JPY", "UNEMP") not in ed.series


def test_period_index_puts_a_quarter_at_its_last_month() -> None:
    assert em.period_index("2004-Q1") == em.month_index(date(2004, 3, 1))
    assert em.period_index("2004-07") == em.month_index(date(2004, 7, 1))


# ---------- components ----------


def monthly(start: date, values: list[float]) -> dict[int, float]:
    i = em.month_index(start)
    return {i + k: v for k, v in enumerate(values)}


def test_inflation_momentum_is_the_change_in_the_yearly_rate() -> None:
    # 2% a year for a year, then 5% a year: the yearly rate rose 3 points.
    base = 100.0
    values = [base * 1.02 ** (k / 12) for k in range(13)]
    values += [values[-1] * 1.05 ** (k / 12) for k in range(1, 13)]
    s = monthly(date(2004, 1, 1), values)
    latest = max(s)
    v, used = em.component(s, "inflation", latest + 1)
    assert used == latest
    assert v == pytest.approx((1.05 - 1) - (1.02 - 1), abs=1e-9)


def test_quarterly_series_use_four_quarters() -> None:
    s = {em.period_index(f"{y}-Q{q}"): 100 * (1.03 ** (y - 2004)) for y in range(2004, 2007)
         for q in range(1, 5)}  # fmt: skip
    v, _ = em.component(s, "activity", em.period_index("2006-Q4") + 3)
    assert v == pytest.approx(0.0)


def test_labour_momentum_is_minus_the_change_in_unemployment() -> None:
    s = monthly(date(2005, 1, 1), [6.0] + [5.5] * 11 + [5.0])
    v, _ = em.component(s, "labour", max(s) + 1)
    assert v == pytest.approx(1.0)


def test_a_stale_or_gappy_series_is_missing_never_filled() -> None:
    s = monthly(date(2004, 1, 1), [100.0 + k for k in range(25)])
    latest = max(s)
    assert em.component(s, "inflation", latest + 9)[0] is not None
    assert em.component(s, "inflation", latest + 10)[0] is None  # Japan's CPI after 2022-07
    del s[latest - 12]
    assert em.component(s, "inflation", latest + 1)[0] is None
    assert em.component(None, "inflation", latest) == (None, -1)


def test_revised_signal_uses_the_same_observation_month() -> None:
    old = em.Edition({("USD", "UNEMP"): monthly(date(2005, 1, 1), [6.0] * 12 + [5.0])})
    real = em.signal(old, max(old.series[("USD", "UNEMP")]) + 1)
    later = monthly(date(2005, 1, 1), [6.0] * 12 + [4.0, 9.0, 9.0])  # revised, and newer data
    rev = em.revised_signal(em.Edition({("USD", "UNEMP"): later}), real)
    assert real.values["labour"]["USD"] == pytest.approx(1.0)
    assert rev.values["labour"]["USD"] == pytest.approx(2.0)  # the revision, not 2006-02's 9.0


# ---------- ranks and the book ----------


def test_ranks_average_ties_and_scale_to_one() -> None:
    assert em.ranks({"A": 1.0, "B": 2.0, "C": 2.0, "D": 3.0}) == {
        "A": 0.0, "B": 0.5, "C": 0.5, "D": 1.0}  # fmt: skip


def sig(values: dict[str, dict[str, float]]) -> em.Signal:
    full = {c: values.get(c, {}) for c in em.COMPONENTS}
    return em.Signal(full, {}, [])


def test_a_currency_needs_two_components_and_the_book_is_dollar_neutral() -> None:
    s = sig({
        "inflation": {c: float(i) for i, c in enumerate(em.CURRENCIES)},
        "activity": {c: float(i) for i, c in enumerate(em.CURRENCIES) if c != "NZD"},
        "labour": {},
    })  # fmt: skip
    score = em.scores(s, em.CURRENCIES)
    assert "NZD" not in score
    book = em.book(score)
    assert book is not None
    assert sum(book.values()) == 0
    assert book == {"USD": -0.5, "EUR": -0.5, "CAD": 0.5, "AUD": 0.5}
    assert em.book({"A": 1.0, "B": 2.0, "C": 3.0}) is None


def test_ties_break_by_currency_code() -> None:
    book = em.book(dict.fromkeys(["EUR", "AUD", "JPY", "CAD", "GBP"], 0.5))
    assert book == {"AUD": -0.5, "CAD": -0.5, "GBP": 0.5, "JPY": 0.5}


# ---------- the market side ----------


def test_the_ny_month_end_is_the_bar_closing_on_the_last_trading_day() -> None:
    rows = []
    for d in (date(2006, 1, 27), date(2006, 1, 29), date(2006, 1, 30), date(2006, 1, 31)):
        opened = datetime(d.year, d.month, d.day, 22, tzinfo=UTC)
        rows.append({"open_time": opened, "close": 1.2, "bid_close": 1.1999,
                     "ask_close": 1.2001})  # fmt: skip
    closes = em.month_end_closes(pl.DataFrame(rows), "ny")
    day, c = closes[date(2006, 1, 1)]
    assert day == date(2006, 1, 31)  # opened 30th 17:00 New York, closed the 31st
    assert closes[date(2006, 2, 1)][0] == date(2006, 2, 1)  # the bar opened on the 31st
    assert c.half_spread == pytest.approx(0.0001 / 1.2)


def flat_rate(levels: dict[str, float]):  # type: ignore[no-untyped-def]
    def rate(currency: str, _at: datetime) -> float:
        return levels.get(currency, 0.0)

    return rate


def market_of(prices: dict[str, list[float]], months: list[date], rates: dict[str, float],
              half: float = 0.0, markup: float = 0.0) -> em.Market:  # fmt: skip
    closes: dict[str, dict[date, tuple[date, em.Close]]] = {}
    for pair, series in prices.items():
        closes[pair] = {}
        for m, p in zip(months, series, strict=True):
            at = datetime(m.year, m.month, 28, 21, tzinfo=UTC)
            closes[pair][m] = (m, em.Close(at, p, half))
    return em.Market(closes, flat_rate(rates), lambda c, _a: rates.get(c, 0.0), markup)


def test_excess_return_for_direct_and_inverted_pairs_and_the_carry() -> None:
    months = [date(2006, 1, 1), date(2006, 2, 1)]
    mk = market_of({p: [1.0, 1.1] for p, _ in em.PAIRS.values()}, months,
                   {"USD": 0.05, "AUD": 0.0565})  # fmt: skip
    spot, carry, nights = mk.excess("AUD", months[0], months[1])
    assert spot == pytest.approx(0.1)
    assert nights == 31
    assert carry == pytest.approx(0.0065 * 31 / 365)
    spot, _, _ = mk.excess("JPY", months[0], months[1])  # USDJPY up: the yen fell
    assert spot == pytest.approx(1 / 1.1 - 1)


def test_net_pays_the_spread_on_changes_and_the_markup_on_every_leg() -> None:
    months = [date(2006, 1, 1), date(2006, 2, 1)]
    mk = market_of({p: [1.0, 1.0] for p, _ in em.PAIRS.values()}, months, {}, half=0.0002,
                   markup=0.01)  # fmt: skip
    weights = {"EUR": 0.5, "GBP": 0.5, "JPY": -0.5, "USD": -0.5}
    first = em.hold(mk, months[0], weights, {})
    assert first.gross == 0
    markup = 1.5 * 0.01 * 31 / 365
    assert first.net == pytest.approx(-(1.5 * 0.0002) - markup)
    same = em.hold(mk, months[0], weights, weights)
    assert same.net == pytest.approx(-markup)  # no change, no spread


# ---------- statistics ----------


def test_newey_west_recovers_coefficients_and_a_clear_mean() -> None:
    rnd = random.Random(1)
    x = [rnd.gauss(0, 1) for _ in range(400)]
    y = [0.5 + 2 * v + rnd.gauss(0, 0.1) for v in x]
    beta, t = em.newey_west(y, [x])
    assert beta[0] == pytest.approx(0.5, abs=0.02)
    assert beta[1] == pytest.approx(2.0, abs=0.02)
    assert t[0] > 50
    noise = [rnd.gauss(0, 1) for _ in range(200)]
    m, tt = em.mean_t(noise)
    assert abs(tt) < 3
    assert m == pytest.approx(float(np.mean(noise)))


def test_monthly_returns_from_an_equity_curve() -> None:
    times = [datetime(2020, 1, 15, tzinfo=UTC), datetime(2020, 1, 31, tzinfo=UTC),
             datetime(2020, 2, 29, tzinfo=UTC), datetime(2020, 4, 30, tzinfo=UTC)]  # fmt: skip
    got = em.monthly_returns(times, [100.0, 110.0, 121.0, 130.0])
    assert got == {date(2020, 2, 1): pytest.approx(0.1)}  # March missing: April not measured


# ---------- a synthetic market ----------


def synthetic(effect: float, seed: int = 3) -> em.Inputs:
    """Each month every currency gets a random signal; next month it moves by ``effect``
    times its signal plus noise. Decisions 2006-01 to 2022-11, plus a year of history."""
    rnd = random.Random(seed)
    first = em.month_index(em.FIRST_DECISION) - 13
    last = em.month_index(em.LAST_DECISION) + 1
    months = [em.from_index(i) for i in range(first, last + 1)]
    signals: dict[date, em.Signal] = {}
    level = dict.fromkeys(em.CURRENCIES, 1.0)  # each currency's value in USD
    path: dict[str, list[float]] = {c: [] for c in em.CURRENCIES}
    pending = dict.fromkeys(em.CURRENCIES, 0.0)
    for m in months:
        for c in em.CURRENCIES:
            level[c] *= math.exp(pending[c] + rnd.gauss(0, 0.02))
            path[c].append(level[c] / level["USD"])
        values = {c: rnd.gauss(0, 1) for c in em.CURRENCIES}
        signals[m] = sig({"inflation": values, "activity": values, "labour": {}})
        pending = {c: effect * v for c, v in values.items()}
    prices = {}
    for c, (pair, sign) in em.PAIRS.items():
        prices[pair] = path[c] if sign > 0 else [1 / v for v in path[c]]
    mk = market_of(prices, months, {}, half=0.0001, markup=0.01)
    return em.Inputs(mk, signals, signals)


def test_a_real_effect_proceeds_and_none_is_killed() -> None:
    strong = em.study(synthetic(0.01), synthetic(0.01))
    assert len(strong.ny.months) == 203
    assert strong.tests == [True] * 6
    assert strong.verdict == "PROCEED"
    report = em.format_result(strong)
    assert "Verdict: PROCEED" in report
    assert "Revised data" in report
    none = em.study(synthetic(0.0), synthetic(0.0))
    assert none.verdict == "KILL"


def test_a_decision_reads_only_the_edition_before_it() -> None:
    def edition(month: str, value: float) -> list[tuple[str, str, str, str, str, str, str,
                                                         float]]:  # fmt: skip
        rows = []
        for c, areas in em.AREAS.items():
            for k in range(25):
                period = f"{2003 + (k + 9) // 12}-{(k + 9) % 12 + 1:02d}"  # 2003-10 .. 2005-10
                v = 100 * (1 + (value if c == "USD" else 0.01)) ** (k / 12)
                rows.append((areas[-1], "M", "CP", "IX", "_T", month, period, v))
                rows.append((areas[-1], "M", "UNEMP", "PT_LF", "_T", month, period,
                             5.0 + (k == 24) * (-value if c == "USD" else 0)))  # fmt: skip
        return rows

    frame = frame_of(edition("200512", 0.0) + edition("200601", 0.5))
    real, _, _ = em.prepare_signals(frame, "200601")
    january = real[date(2006, 1, 1)]  # reads 200512 only
    assert january.values["labour"]["USD"] == pytest.approx(0.0)
    assert real[date(2006, 2, 1)].values["labour"]["USD"] == pytest.approx(0.5)


# ---------- the note gate ----------


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["fx-study", "economic-momentum", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "does-economic-momentum-pick-currencies" in got.output


def test_nothing_reaches_the_forex_holdout() -> None:
    assert date(2022, 11, 1) == em.LAST_DECISION  # held to the close of 2022-12
    assert oecd.LAST_PERIOD == "2022-12"
    assert em.from_index(em.month_index(em.LAST_DECISION) + 1) < date(2023, 1, 1)
