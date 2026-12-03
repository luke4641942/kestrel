"""The volatility-warning continuation basket (kestrel.strategies.vol_continuation): the event,
the 7-decision hold and its restart, the 3-slot limit by volume, a missing bar, no lookahead;
and the daily VWAP feature (kestrel.data.vwap), attached per coin on a panel."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from kestrel.data import vwap
from kestrel.data.features import attach_per_coin
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.strategies.vol_continuation import (
    COINS_10,
    COINS_15,
    MACD_DAYS,
    SLOTS,
    VolContinuation,
)
from kestrel.strategy import spec_for
from kestrel.studies.volatile_vwap import daily_vwap
from tests.backtest.helpers import bars

T0 = datetime(2022, 1, 1, tzinfo=UTC)
DAYS = 90
COIN = "BNBUSDT"


def coin(
    symbol: str, warn: set[int], volume: float = 1e6, skip: set[int] | None = None
) -> pl.DataFrame:
    """A steadily accelerating coin (MACD up), closing above its VWAP every day; the 4h model
    warns on ``warn`` days; no bar on ``skip`` days."""
    rows = [
        {"open_time": T0 + timedelta(days=k), "symbol": symbol, "history": 1,
         "close": 100 * 1.01**k, "quote_volume": volume,
         "regime_volatile_4h": 1.0 if k in warn else 0.0, "vwap": 100 * 1.01**k * 0.99}
        for k in range(DAYS) if k not in (skip or set())
    ]  # fmt: skip
    return pl.DataFrame(rows)


def held(decisions: pl.DataFrame, symbol: str = COIN) -> list[int]:
    got = decisions.filter(pl.col("symbol") == symbol)["open_time"].to_list()
    return [(t - T0).days for t in got]


def test_an_event_holds_seven_decisions_and_restarts_only_on_its_exit_day() -> None:
    once = VolContinuation().target_weights(coin(COIN, {50, 53}))
    assert held(once) == list(range(50, 57))  # day 53's event is mid-hold: no effect
    assert once.filter(pl.col("symbol") == COIN)["weight"].to_list() == [1 / SLOTS] * 7
    idle = once.filter(pl.col("open_time") == T0 + timedelta(days=57))
    assert idle["symbol"].to_list() == [None]
    assert idle["weight"].to_list() == [0.0]
    again = VolContinuation().target_weights(coin(COIN, {50, 57}))
    assert held(again) == list(range(50, 64))  # restarted on its exit day: no round trip
    assert held(VolContinuation(hold_days=5).target_weights(coin(COIN, {50}))) == list(
        range(50, 55)
    )


def test_needs_the_warning_vwap_macd_and_macds_lookback() -> None:
    early = VolContinuation().target_weights(coin(COIN, {MACD_DAYS - 1}))
    assert held(early) == []
    below = coin(COIN, {50}).with_columns(vwap=pl.col("close") * 1.01)
    assert held(VolContinuation().target_weights(below)) == []
    falling = coin(COIN, {50}).with_columns(
        close=100 * (-0.0005 * pl.int_range(DAYS) ** 2).exp()
    )  # accelerating: MACD down
    falling = falling.with_columns(vwap=pl.col("close") * 0.99)
    assert held(VolContinuation().target_weights(falling)) == []
    not_its = coin("BTCUSDT", {50})
    assert VolContinuation().target_weights(not_its).is_empty()


def test_three_slots_go_to_the_most_traded_and_a_missing_bar_drops_a_coin() -> None:
    names = COINS_15[:4]
    panel = pl.concat([coin(s, {50}, volume=1e6 * (k + 1)) for k, s in enumerate(names)])
    got = VolContinuation().target_weights(panel)
    day = got.filter(pl.col("open_time") == T0 + timedelta(days=50))
    assert sorted(day["symbol"].to_list()) == sorted(names[1:])  # the least traded waits
    assert day["weight"].sum() == pytest.approx(1.0)
    gap = VolContinuation().target_weights(
        pl.concat([coin(COIN, {50}, skip={52}), coin(COINS_15[1], set())])
    )
    assert held(gap) == [50, 51]


def test_no_lookahead_on_a_random_panel() -> None:
    rnd = random.Random(3)
    panel = pl.concat(
        [coin(s, {k for k in range(DAYS) if rnd.random() < 0.15}, 1e6 * rnd.random())
         for s in COINS_15[:6]]
    )  # fmt: skip
    full = VolContinuation().target_weights(panel)
    for cut in (45, 60, 75):
        end = T0 + timedelta(days=cut)
        part = VolContinuation().target_weights(panel.filter(pl.col("open_time") <= end))
        assert part.equals(full.filter(pl.col("open_time") <= end))
    per_day = full.group_by("open_time").agg(pl.col("weight").sum())
    assert per_day["weight"].max() <= 1.0 + 1e-12


def hourly(day: date, hours: int = 24) -> pl.DataFrame:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    rnd = random.Random(day.toordinal())
    closes = [100 + rnd.random() * 5 for _ in range(hours)]
    return bars(closes, start=start, step=timedelta(hours=1)).with_columns(
        quote_volume=pl.Series([1e6 * (1 + rnd.random()) for _ in range(hours)])
    )


def test_daily_vwap_matches_the_study_and_skips_incomplete_days() -> None:
    frame = pl.concat([hourly(date(2022, 3, 1)), hourly(date(2022, 3, 2), hours=23)])
    got = vwap.daily(frame)
    want = daily_vwap(frame)
    assert got["open_time"].to_list() == [datetime(2022, 3, 1, tzinfo=UTC)]
    assert got[vwap.FEATURE][0] == pytest.approx(want[date(2022, 3, 1)])
    assert date(2022, 3, 2) not in want


def test_each_coin_on_a_panel_gets_its_own_vwap(tmp_path: Path) -> None:
    store = ParquetStore(tmp_path)
    days = [date(2022, 3, 1) + timedelta(days=k) for k in range(3)]
    for k, s in enumerate(("AAAUSDT", "BBBUSDT")):
        frame = pl.concat([hourly(d) for d in days]).with_columns(pl.col("high") * (1 + k))
        store.write(s, Interval.H1, frame)
    panel = pl.DataFrame(
        {"open_time": [datetime(d.year, d.month, d.day, tzinfo=UTC) for d in days] * 2,
         "symbol": ["AAAUSDT"] * 3 + ["BBBUSDT"] * 3, "close": [100.0] * 6}
    )  # fmt: skip
    got = attach_per_coin(panel, (vwap.FEATURE,), Interval.D1, tmp_path)
    for s in ("AAAUSDT", "BBBUSDT"):
        mine = got.filter(pl.col("symbol") == s)[vwap.FEATURE].to_list()
        alone = vwap.attach(panel.filter(pl.col("symbol") == s), s, Interval.D1, tmp_path)
        assert mine == alone[vwap.FEATURE].to_list()
    a, b = (got.filter(pl.col("symbol") == s)[vwap.FEATURE][0] for s in ("AAAUSDT", "BBBUSDT"))
    assert a != b
    with pytest.raises(ValueError, match="1h bars"):
        vwap.attach(panel, "CCCUSDT", Interval.D1, tmp_path)


def test_the_registered_sets_and_their_controls() -> None:
    assert len(COINS_15) == 15
    assert len(COINS_10) == 10
    assert set(COINS_10) < set(COINS_15)
    assert not {"BNBUSDT", "DOGEUSDT", "LINKUSDT", "LTCUSDT", "CAKEUSDT"} & set(COINS_10)
    spec = spec_for("vol-continuation-15")
    assert spec.kind == "research"
    assert spec.assets == COINS_15
    assert spec.coin_features == ("regime_volatile_4h", "vwap")
    assert spec_for("own-15-basket").assets == COINS_15
    assert spec_for("own-10-basket").assets == COINS_10
