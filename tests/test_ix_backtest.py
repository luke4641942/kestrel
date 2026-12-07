"""The index note's runs (kestrel.ix_backtest), on short synthetic periods."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import polars as pl
import pytest

from kestrel import ix_backtest as ixb
from kestrel.backtest.intraday import IntradayResult, Trade
from kestrel.backtest.ix_runs import IxRunStore
from kestrel.config import load_config
from kestrel.data import index_cfd
from kestrel.research import SECTIONS, ResearchStore
from kestrel.validation.deflated import every_pool
from tests.test_intraday_trend import candles, weekdays

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ResearchStore, Path]:
    """A frozen copy of the note, synthetic NAS100 candles for 2010-03 to 2010-08, and the
    note's runs shrunk to that span."""
    store = ResearchStore(tmp_path / "research")
    slug = store.create("An intraday trend rule on the Nasdaq before 2020").slug
    assert slug == ixb.NOTE
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), ixb.KEY)
    store.freeze(slug, 1)
    data = tmp_path / "data"
    days = weekdays(date(2010, 1, 4), 160)
    bars = candles(days, seed=7, drift=0.0001).with_columns(
        (pl.col(c) - 0.01).alias(f"bid_{c}") for c in ("open", "high", "low", "close")
    ).with_columns(
        (pl.col(c) + 0.01).alias(f"ask_{c}") for c in ("open", "high", "low", "close")
    ).with_columns(pl.lit(1).alias("ticks"))  # fmt: skip
    index_cfd.save(bars, data, "NAS100_USD", datetime(2025, 1, 1, tzinfo=UTC))
    repro = replace(ixb.REPRODUCE, start=date(2010, 6, 1), end=date(2010, 7, 30))
    verdict = replace(ixb.VERDICT, start=date(2010, 3, 15), end=date(2010, 5, 28))
    neighbours = tuple(replace(n, start=verdict.start, end=verdict.end) for n in ixb.NEIGHBOURS)
    monkeypatch.setattr(ixb, "REPRODUCE", repro)
    monkeypatch.setattr(ixb, "VERDICT", verdict)
    monkeypatch.setattr(ixb, "NEIGHBOURS", neighbours)
    monkeypatch.setattr(ixb, "RUNS", {"reproduce": (repro,), "verdict": (verdict,),
                                      "neighbours": neighbours})  # fmt: skip
    return store, data


def config():  # type: ignore[no-untyped-def]
    return load_config(REPO / "kestrel.toml")


def test_the_reproduction_runs_first(world: tuple[ResearchStore, Path]) -> None:
    store, data = world
    with pytest.raises(ValueError, match="reproduction first"):
        ixb.run(store, data, config(), "verdict")
    ran, report = ixb.run(store, data, config(), "reproduce")
    assert len(ran) == 1
    assert "index CFDs pool" in report
    ixb.run(store, data, config(), "verdict")
    with pytest.raises(ValueError, match="same trial"):
        ixb.run(store, data, config(), "verdict")


def test_runs_count_in_the_index_pool_only(world: tuple[ResearchStore, Path]) -> None:
    store, data = world
    ixb.run(store, data, config(), "reproduce")
    ixb.run(store, data, config(), "verdict")
    saved = IxRunStore(data).summaries()
    assert {r["market"] for r in saved} == {"indices"}
    assert all(r["research"] == {"slug": ixb.NOTE, "version": 1} for r in saved)
    pools = every_pool(saved)
    assert pools["indices"].count == 2
    assert pools["main"].count == 0
    assert pools["forex"].count == 0
    first = min(r["start"] for r in saved)
    assert first >= "2010-03-15"  # trading starts at the run's start, not the warm-up


def test_the_scorecard_is_incomplete_until_every_input_exists(
    world: tuple[ResearchStore, Path],
) -> None:
    store, data = world
    ixb.run(store, data, config(), "reproduce")
    with pytest.raises(ValueError, match="verdict first"):
        ixb.scorecard(store, data)
    ixb.run(store, data, config(), "verdict")
    checks, text = ixb.scorecard(store, data)
    assert [c.passed is None for c in checks][-2:] == [True, True]
    assert "INCOMPLETE" in text
    ixb.run(store, data, config(), "neighbours")
    totals, line = ixb.random_control(store, data, config(), seeds=5)
    assert len(totals) == 5
    assert "Random directions" in line
    assert len(IxRunStore(data).summaries()) == 6  # the random runs are not trials
    checks, text = ixb.scorecard(store, data)
    assert all(c.passed is not None for c in checks)
    assert ("PASS" in text) or ("FAIL" in text)


def test_the_always_long_control_by_hand() -> None:
    t0 = datetime(2010, 3, 1, 15, tzinfo=UTC)
    t1 = datetime(2010, 3, 1, 16, tzinfo=UTC)
    # A short that made 8 after paying 2 of spread: the index fell 10 (in mid terms).
    short = Trade(-1, t0, 100.0, t1, 92.0, "close", 1.0, 5.0, 8.0, 2.0)
    # A long that lost 3 after 2 of spread: the index fell 1.
    long_ = Trade(1, t0, 100.0, t1, 97.0, "stop", 1.0, 5.0, -3.0, 2.0)
    eq = pl.DataFrame({"day": [date(2010, 3, 1)], "equity": [1_005.0]},
                      schema={"day": pl.Date, "equity": pl.Float64})  # fmt: skip
    control = ixb.always_long(IntradayResult("X", 1_000.0, [short, long_], eq))
    assert [t.pnl for t in control.trades] == [-12.0, -3.0]  # -10 - 2; unchanged
    assert control.equity["equity"].to_list() == [985.0]


def test_the_runs_stay_before_the_index_holdout(world: tuple[ResearchStore, Path]) -> None:
    _, data = world
    late = replace(ixb.VERDICT, end=date(2025, 1, 2))
    with pytest.raises(ValueError, match="holdout"):
        ixb.load_bars(data, config(), late)
    last_day = replace(ixb.VERDICT, end=date(2024, 12, 31))  # the last research day is fine
    assert ixb.load_bars(data, config(), last_day).height > 0
    on_holdout = replace(ixb.VERDICT, end=date(2025, 1, 1))
    with pytest.raises(ValueError, match="holdout"):
        ixb.load_bars(data, config(), on_holdout)
    outside = replace(ixb.VERDICT, instrument="GER30_EUR")
    with pytest.raises(ValueError, match="fixed index universe"):
        ixb.load_bars(data, config(), outside)
