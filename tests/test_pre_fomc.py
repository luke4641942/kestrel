"""The pre-FOMC study (note do-crypto-prices-rise-into-fed-statements): the statement bar in
summer and winter, the 13-bar window, missing bars, placebos that never overlap a statement,
the verdict on a market with and without a run-up, and the note gate."""

from __future__ import annotations

import itertools
import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data.fomc import statement_days
from kestrel.studies import pre_fomc as pf

HOLDOUT = datetime(2025, 11, 1, tzinfo=UTC)
COSTS = {"BTC": 0.0017, "ETH": 0.0017}


def test_the_statement_bar_holds_14_00_new_york_in_summer_and_winter() -> None:
    summer, winter = date(2024, 7, 31), date(2024, 12, 18)  # 18:00 and 19:00 UTC
    assert pf.statement_bar(summer) == datetime(2024, 7, 31, 16, tzinfo=UTC)
    assert pf.statement_bar(winter) == datetime(2024, 12, 18, 16, tzinfo=UTC)
    w = pf.window(pf.statement_bar(summer) - pf.BEFORE * pf.BAR)
    assert len(w) == 13
    assert w[0] == datetime(2024, 7, 29, 16, tzinfo=UTC)  # 48 hours before
    assert w[-1] == pf.statement_bar(summer)


def test_the_statement_list_runs_to_october_2025_and_never_into_the_holdout() -> None:
    days = statement_days()
    assert date(2025, 10, 29) in days
    assert date(2024, 11, 7) in days  # a Thursday, after the election
    assert all(d < date(2025, 11, 1) for d in days)
    assert sum(1 for d in days if date(2023, 1, 1) <= d) == 23


def flat_bars(start: datetime, n: int, step: float = 0.0) -> pf.Bars:
    times = [start + i * pf.BAR for i in range(n)]
    prices = [100 * math.exp(step * i) for i in range(n + 1)]
    return pf.Bars(
        dict(zip(times, prices, strict=False)), dict(zip(times, prices[1:], strict=False))
    )


def test_a_window_with_a_missing_bar_is_left_out_and_reported() -> None:
    day = date(2019, 7, 31)
    start = pf.statement_bar(day) - pf.BEFORE * pf.BAR
    bars = flat_bars(start - 10 * pf.BAR, 40, 0.001)
    found, missing = pf.events(bars, [day], 0.0, HOLDOUT)
    assert len(found) == 1
    assert found[0].gross == pytest.approx(math.exp(0.001 * 13) - 1)
    holed = pf.Bars({t: v for t, v in bars.opens.items() if t != start + 5 * pf.BAR},
                    bars.closes)  # fmt: skip
    found, missing = pf.events(holed, [day], 0.0, HOLDOUT)
    assert found == []
    assert missing == [day]


def test_costs_come_off_each_event_and_the_holdout_is_never_reached() -> None:
    day = date(2019, 7, 31)
    start = pf.statement_bar(day) - pf.BEFORE * pf.BAR
    bars = flat_bars(start, 13)
    (e,), _ = pf.events(bars, [day], 0.0017, HOLDOUT)
    assert e.net == pytest.approx(-0.0017)
    early = datetime(2019, 7, 31, 17, tzinfo=UTC)  # the statement bar would close after it
    assert pf.events(bars, [day], 0.0, early) == ([], [])
    assert pf.events(bars, [date(2017, 7, 26)], 0.0, HOLDOUT) == ([], [])  # before 2017-09-20


def market(bump: float, seed: int = 5) -> pf.Bars:
    """4h bars 2017-08 to 2025-10: a random walk plus ``bump`` spread over each statement's
    13-bar window."""
    rnd = random.Random(seed)
    inside: set[datetime] = set()
    for d in statement_days():
        inside.update(pf.window(pf.statement_bar(d) - pf.BEFORE * pf.BAR))
    t, end = datetime(2017, 8, 17, tzinfo=UTC), HOLDOUT
    opens, closes, price = {}, {}, 100.0
    while t < end:
        move = rnd.gauss(0, 0.012) + (bump / 13 if t in inside else 0.0)
        opens[t] = price
        price *= math.exp(move)
        closes[t] = price
        t += pf.BAR
    return pf.Bars(opens, closes)


def test_a_real_run_up_proceeds_and_none_is_killed() -> None:
    days = statement_days()
    strong = pf.run(market(0.03), market(0.03, seed=6), days, COSTS, HOLDOUT, sets=200)
    assert len(strong.btc) >= 60
    assert strong.test1
    assert strong.test2
    assert strong.test3
    assert strong.test4
    assert strong.verdict == "PROCEED"
    none = pf.run(market(0.0), market(0.0, seed=6), days, COSTS, HOLDOUT, sets=200)
    assert not none.test1
    assert none.verdict == "KILL"
    report = pf.format_result(strong)
    assert "Verdict: PROCEED" in report
    assert "The run-up" in report


def test_placebo_windows_never_overlap_a_statement_window() -> None:
    bars = market(0.0)
    found, _ = pf.events(bars, statement_days(), 0.0, HOLDOUT)
    # Every statement window rising by 50%: if a placebo touched one, its mean would jump.
    spiked = pf.Bars(dict(bars.opens), dict(bars.closes))
    for e in found:
        last = pf.statement_bar(e.day)
        spiked.closes[last] = spiked.closes[last] * 1.5
    assert pf.placebo_p95(spiked, found, 0.0, sets=200) == pytest.approx(
        pf.placebo_p95(bars, found, 0.0, sets=200)
    )


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["event-study", "pre-fomc", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-crypto-prices-rise-into-fed-statements" in got.output


def test_statement_windows_are_weeks_apart() -> None:
    days = [d for d in statement_days() if d >= pf.FIRST_DAY]
    gaps = [(b - a).days for a, b in itertools.pairwise(days)]
    assert min(gaps) >= 35  # events treated as independent
    assert timedelta(hours=52) < timedelta(days=min(gaps))
