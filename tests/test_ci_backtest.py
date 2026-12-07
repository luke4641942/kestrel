"""The crypto intraday note's runs (kestrel.ci_backtest), on a few synthetic months."""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import polars as pl
import pytest

from kestrel import ci_backtest as cib
from kestrel.backtest.ix_runs import IxRunStore, crypto_intraday, intraday_summaries
from kestrel.config import load_config
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.research import SECTIONS, ResearchStore
from kestrel.validation.deflated import every_pool

REPO = Path(__file__).resolve().parents[1]
FIRST, LAST = date(2021, 3, 1), date(2021, 5, 31)


def candles(days: list[date], seed: int = 0, drift: float = 0.0) -> pl.DataFrame:
    """Around-the-clock 5-minute candles (UTC days), a seeded random walk."""
    rnd = random.Random(seed)
    price, rows = 100.0, []
    t = datetime.combine(days[0], time(), UTC)
    end = datetime.combine(days[-1] + timedelta(days=1), time(), UTC)
    while t < end:
        o = price
        price = price * math.exp(drift + rnd.gauss(0, 0.001))
        rows.append({"open_time": t, "open": o, "high": max(o, price) * 1.0002,
                     "low": min(o, price) * 0.9998, "close": price})  # fmt: skip
        t += timedelta(minutes=5)
    return pl.DataFrame(rows).with_columns(pl.col("open_time").dt.cast_time_unit("us"))


def klines(frame: pl.DataFrame) -> pl.DataFrame:
    return frame.with_columns(
        pl.lit(1.0).alias("volume"), pl.lit(100.0).alias("quote_volume"),
        pl.lit(1).alias("trade_count"), pl.lit(0.5).alias("taker_buy_base_volume"),
        pl.lit(50.0).alias("taker_buy_quote_volume"),
    )  # fmt: skip


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ResearchStore, Path]:
    """A frozen copy of the note and around-the-clock 5-minute candles for both coins."""
    store = ResearchStore(tmp_path / "research")
    slug = store.create("The Nasdaq intraday trend rule on BTC and ETH").slug
    assert slug == cib.NOTE
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), cib.KEY)
    store.freeze(slug, 1)
    data = tmp_path / "data"
    days = [FIRST + timedelta(days=k) for k in range((LAST - FIRST).days + 1)]
    parquet = ParquetStore(data)
    for seed, coin in enumerate(cib.COINS):
        five = candles(days, seed=seed + 11, drift=0.00005)
        parquet.write(coin, Interval.M5, klines(five))
        daily = five.group_by_dynamic("open_time", every="1d").agg(
            pl.col("open").first(), pl.col("high").max(), pl.col("low").min(),
            pl.col("close").last(),
        )  # fmt: skip
        parquet.write(coin, Interval.D1, klines(daily))
    return store, data


PLAN = replace(cib.FIRST, start=FIRST + timedelta(days=30), end=LAST - timedelta(days=1),
               data_from=FIRST, windows=())  # fmt: skip


def config():  # type: ignore[no-untyped-def]
    return load_config(REPO / "kestrel.toml")


def test_hourly_bars_open_at_half_past_and_drop_incomplete_hours() -> None:
    five = candles([date(2021, 3, 2)])
    five = five.filter(pl.col("open_time") != five["open_time"][100])  # one candle missing
    bars, partial = cib.hourly(five)
    assert {t.minute for t in bars["open_time"]} == {30}
    assert partial >= 1
    first = bars.row(1, named=True)
    start = first["open_time"]
    inside = five.filter(pl.col("open_time").is_between(start, start + timedelta(minutes=55)))
    assert first["open"] == inside["open"][0]
    assert first["close"] == inside["close"][-1]
    assert first["high"] == inside["high"].max()


def test_the_main_runs_are_crypto_trials_saved_once(world: tuple[ResearchStore, Path]) -> None:
    store, data = world
    ran, report = cib.run(store, data, config(), "main", plan=PLAN)
    assert len(ran) == 8
    assert "crypto pool" in report
    saved = crypto_intraday(data)
    assert {r["market"] for r in saved} == {"crypto"}
    assert {r["interval"] for r in saved} == {"5m", "1h"}
    assert IxRunStore(data).summaries() == []  # nothing in the index store
    pools = every_pool(intraday_summaries(data))
    assert pools["main"].count == 8
    assert pools["indices"].count == 0
    with pytest.raises(ValueError, match="same trial"):
        cib.run(store, data, config(), "main", plan=PLAN)


def test_long_only_runs_never_short_and_costs_are_charged(
    world: tuple[ResearchStore, Path],
) -> None:
    store, data = world
    cib.run(store, data, config(), "main", plan=PLAN)
    for r in crypto_intraday(data):
        trades = pl.read_parquet(IxRunStore(data, "crypto").root / r["id"] / "trades.parquet")
        if r["params"]["long_only"] and trades.height:
            assert set(trades["side"].to_list()) == {1}
        if trades.height:
            assert (trades["spread"] > 0).all()
            first = trades.row(0, named=True)
            notional = first["units"] * first["entry_price"]
            assert notional <= cib.CASH * 1.0001  # the 1x cap, at the first trade


def test_neighbours_follow_test_1_and_the_scorecard_reads_every_run(
    world: tuple[ResearchStore, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, data = world
    with pytest.raises(ValueError, match="main runs first"):
        cib.run(store, data, config(), "neighbours", plan=PLAN)
    cib.run(store, data, config(), "main", plan=PLAN)
    version = 1
    passing = [s for s in cib.MAIN if s.long_only
               and cib.passes_test_1(cib.saved(data, s, version, PLAN) or {}, PLAN)]  # fmt: skip
    ran, _ = cib.run(store, data, config(), "neighbours", plan=PLAN)
    assert len(ran) == 4 * len(passing)
    assert all(r.spec.long_only for r in ran)
    report = cib.random_control(store, data, config(), seeds=2, plan=PLAN)
    assert report.count("random median") == 8
    text = cib.scorecard(store, data, PLAN)
    assert text.count("(run ") == 8
    assert "INCOMPLETE" not in text


def test_the_runs_stay_before_the_crypto_holdout(world: tuple[ResearchStore, Path]) -> None:
    _, data = world
    late = replace(PLAN, end=date(2025, 11, 1))
    with pytest.raises(ValueError, match="holdout"):
        cib.load_candles(data, config(), "BTCUSDT", late)
    last_day = replace(PLAN, end=date(2025, 10, 31))  # the last research day is fine
    assert cib.load_candles(data, config(), "BTCUSDT", last_day).height > 0
    with pytest.raises(ValueError, match="note's coins"):
        cib.load_candles(data, config(), "SOLUSDT", PLAN)
    later = replace(PLAN, data_from=date(2021, 4, 1))  # a plan reads from its own first day
    first = cib.load_candles(data, config(), "BTCUSDT", later)["open_time"].min()
    assert first is not None
    assert first.date() == date(2021, 4, 1)


def test_windows_start_each_january_and_july_and_end_by_the_end() -> None:
    w = cib.FIRST.windows
    assert w[0] == (date(2020, 1, 1), date(2022, 1, 1))
    assert w[-1] == (date(2023, 7, 1), date(2025, 7, 1))
    assert len(w) == 8
    assert all(b.year - a.year == 2 for a, b in w)


def test_the_dashboard_lists_intraday_runs_in_their_pools(
    world: tuple[ResearchStore, Path],
) -> None:
    from fastapi.testclient import TestClient

    from kestrel.api.app import create_app

    store, data = world
    cib.run(store, data, config(), "main", plan=PLAN)
    client = TestClient(
        create_app(
            data, static_dir=None, research_dir=store.root.parent, config_path=REPO / "kestrel.toml"
        )
    )
    runs = client.get("/api/intraday-runs").json()
    assert len(runs) == 8
    assert {r["market"] for r in runs} == {"crypto"}
    assert {r["deflated_trials"] for r in runs} == {8}
    assert all("holding_sharpe" in r["detail"] for r in runs)
    assert client.get("/api/validation").json()["pools"]["main"] == 8


def test_the_follow_up_plans_are_the_frozen_notes() -> None:
    eth, sol = cib.ETH_EARLY, cib.SOL
    assert [(s.symbol, s.bar, s.long_only, s.breakout, s.er) for s in eth.main] == [
        ("ETHUSDT", "1h", True, 8, 0.4)
    ]
    assert [(s.symbol, s.bar, s.long_only) for s in sol.main] == [("SOLUSDT", "1h", True)]
    assert (eth.start, eth.end) == (date(2017, 9, 1), date(2019, 12, 31))
    assert (sol.start, sol.end) == (date(2020, 9, 1), date(2025, 10, 31))
    assert eth.windows == (
        (date(2017, 9, 1), date(2019, 9, 1)),
        (date(2018, 1, 1), date(2020, 1, 1)),
    )
    assert [a for a, _ in sol.windows] == [
        date(2021, 1, 1),
        date(2021, 7, 1),
        date(2022, 1, 1),
        date(2022, 7, 1),
        date(2023, 1, 1),
        date(2023, 7, 1),
    ]
    assert all(p.random_days and p.positive_sharpe and p.confirmation for p in (eth, sol))
    assert not cib.FIRST.random_days
    assert cib.plan_for(None) is cib.FIRST
    with pytest.raises(ValueError, match="no plan"):
        cib.plan_for("some-other-note")


def test_test_1_needs_a_positive_sharpe_in_the_follow_ups() -> None:
    run = {"metrics": {"sharpe": -0.2}, "detail": {"holding_sharpe": -0.9}}
    assert cib.passes_test_1(run, cib.FIRST)  # above holding is enough there
    assert not cib.passes_test_1(run, cib.ETH_EARLY)


def test_random_days_spread_entries_over_any_trading_day() -> None:
    n = 40
    frame = pl.DataFrame(
        {"direction": [0] * n, "stop": [1.0] * n, "trail": [1.0] * n},
        schema={"direction": pl.Int8, "stop": pl.Float64, "trail": pl.Float64},
    )
    prep = cib.Prepared(pl.DataFrame({"open_time": [0] * n}), frame, Counter())
    eligible = {date(2021, 3, d): list(range((d - 1) * 4, d * 4)) for d in range(1, 11)}
    entries = {date(2021, 3, 1): 3}  # the rule traded 3 times, all on one day
    same = cib.random_frame(prep, entries, True, 0, eligible)["direction"].to_list()
    assert {i for i, x in enumerate(same) if x} <= set(eligible[date(2021, 3, 1)])
    spread: set[int] = set()
    for seed in range(20):
        got = cib.random_frame(prep, entries, True, seed, eligible, random_days=True)
        hit = [i for i, x in enumerate(got["direction"].to_list()) if x]
        assert 1 <= len(hit) <= 3
        assert all(got["direction"][i] == 1 for i in hit)
        spread |= {i // 4 for i in hit}
    assert len(spread) > 3  # entries land on many days, not the rule's one
