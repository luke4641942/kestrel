"""Cash-and-carry on OKX (kestrel.studies.carry_okx): the funding sources, the weekly rule,
the basis, costs, the margin call, unpriced weeks, the tests and the note gate."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import carry_okx as co

MONDAY = datetime(2022, 1, 3, tzinfo=UTC)
WEEKS = 20


def candles(price: float = 100.0, days: int = WEEKS * 7 + 14, jump_day: int | None = None,
            high_mult: float = 1.01, drift: float = 0.0) -> pl.DataFrame:  # fmt: skip
    rows = []
    for k in range(days):
        p = price * (1 + drift) ** k
        h = p * (high_mult if jump_day is not None and k == jump_day else 1.01)
        rows.append((MONDAY - timedelta(days=7) + timedelta(days=k), p, h, p))
    return pl.DataFrame(rows, schema=["open_time", "open", "high", "close"], orient="row")


def settlements(rate: float, start: datetime, days: int = WEEKS * 7 + 14) -> pl.DataFrame:
    times = [start + timedelta(hours=8 * k) for k in range(days * 3)]
    return pl.DataFrame({"time": times, "rate": [rate] * len(times)})


def leg(rate: float = 0.0001, okx_from: datetime | None = None, **kw: object) -> co.Leg:
    start = MONDAY - timedelta(days=14)
    binance = settlements(rate, start)
    okx = settlements(rate, okx_from) if okx_from else pl.DataFrame(schema=binance.schema)
    spot = candles(**kw)  # type: ignore[arg-type]
    swap = candles(**kw)  # type: ignore[arg-type]
    return co.Leg(spot, swap, okx, binance, {})


def run(legs: dict[str, co.Leg], source: str = "okx") -> co.CarryOkx:
    return co.simulate(legs, MONDAY, MONDAY + timedelta(days=7 * WEEKS + 1), source)


def test_positive_funding_holds_and_earns_it_less_costs() -> None:
    r = run({"BTC": leg(0.0001)})
    assert r.held_share["BTC"] == pytest.approx(1.0)
    assert r.trades == 1
    week = 2 / 3 * 21 * 0.0001  # one coin: its "third" is all of equity
    assert r.funding == pytest.approx(week * r.weeks)
    assert r.basis == pytest.approx(0.0)
    assert r.costs == pytest.approx(
        2 / 3 * ((co.SPOT_FEE + co.DEFAULT_BAND) + (co.SWAP_FEE + co.DEFAULT_BAND))
    )


def test_negative_funding_stays_in_cash() -> None:
    r = run({"BTC": leg(-0.0001)})
    assert r.trades == 0
    assert r.returns.sum() == pytest.approx(0.0)


def test_the_basis_counts_when_the_swap_drifts_from_spot() -> None:
    lg = leg(0.0001)
    swap = lg.swap.with_columns(
        [pl.col(c) * (1 + 0.001 * pl.int_range(pl.len())) for c in ("open", "high", "close")]
    )
    r = run({"BTC": co.Leg(lg.spot, swap, lg.okx_funding, lg.binance_funding, {})})
    assert r.basis < 0  # the short lost on a swap rising against spot


def test_a_spike_to_the_margin_call_pays_twice_more() -> None:
    calm = run({"BTC": leg(0.0001)})
    spike = run({"BTC": leg(0.0001, jump_day=10, high_mult=1.5)})
    assert spike.margin_calls == 1
    assert spike.costs > calm.costs


def test_okx_funding_replaces_binance_from_its_first_settlement() -> None:
    switch = MONDAY + timedelta(days=7 * 10)
    lg = leg(0.0001, okx_from=switch)
    merged = co.settlements(lg)
    assert merged.filter(pl.col("time") >= switch)["okx"].all()
    assert not merged.filter(pl.col("time") < switch)["okx"].any()
    r = run({"BTC": lg})
    assert 0.4 < r.okx_share < 0.6
    assert run({"BTC": lg}, source="binance").okx_share == 0.0
    assert r.first.isoweekday() == 1


def test_a_gap_in_okx_funding_is_filled_from_binance() -> None:
    lg = leg(0.0001, okx_from=MONDAY)
    gap = (pl.col("time") >= MONDAY + timedelta(days=21)) & (
        pl.col("time") < MONDAY + timedelta(days=42)
    )
    holed = co.Leg(lg.spot, lg.swap, lg.okx_funding.filter(~gap), lg.binance_funding, {})
    merged = co.settlements(holed)
    assert merged.filter(gap).height == 21 * 3  # every hour filled
    assert not merged.filter(gap)["okx"].any()
    assert merged["time"].is_unique().all()


def test_a_week_without_okx_prices_is_cash() -> None:
    lg = leg(0.0001)
    late = MONDAY + timedelta(days=7 * 8)
    swap = lg.swap.filter(pl.col("open_time") >= late)
    r = run({"BTC": co.Leg(lg.spot, swap, lg.okx_funding, lg.binance_funding, {})})
    assert r.unpriced_weeks["BTC"] == 8
    assert r.held_share["BTC"] < 1.0


def test_part_tests() -> None:
    r = run({"BTC": leg(0.0001), "ETH": leg(0.0001), "SOL": leg(-0.0001)})
    tests = co.part1_tests(r)
    assert tests["beats a 4% stablecoin yield"]
    assert not tests["at least 30 trades"]
    assert co.part2_tests(r, -0.10)["drawdown within twice Part 1's"]
    text = co.format_result("t", r, r)
    assert "Binance's funding throughout" in text
    assert isinstance(r.first, date)


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["short-study", "cash-and-carry-okx", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert co.NOTE in got.output


def frozen_note(root: Path) -> None:
    from kestrel.research import SECTIONS, ResearchStore

    store = ResearchStore(root)
    made = store.create("Cash-and-carry on OKX's retail perps")
    assert made.slug == co.NOTE
    store.edit(co.NOTE, 1, dict.fromkeys(SECTIONS, "x"), co.IMPLEMENTATION)
    store.freeze(co.NOTE, 1)


def test_the_holdout_year_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["short-study", "cash-and-carry-okx", "--holdout-year",
              "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert co.NOTE in got.output


def test_the_holdout_year_is_read_once(tmp_path: Path) -> None:
    frozen_note(tmp_path / "r")
    used = tmp_path / "d" / "holdout" / f"{co.NOTE}.json"
    used.parent.mkdir(parents=True)
    used.write_text("{}")
    got = CliRunner().invoke(
        app, ["short-study", "cash-and-carry-okx", "--holdout-year",
              "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path / "d")],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "used once" in got.output
