"""The pursued strategies in one account (kestrel.strategies.pursued_mix): a quarter per
sleeve, G1's Sunday weights held through the week, netting per coin, at most fully invested,
and no lookahead."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import polars as pl
import pytest

from kestrel.strategies.btc_rotation import LARGE_8, BtcRegimeRotation
from kestrel.strategies.pursued_mix import SLEEVES, PursuedMix
from kestrel.strategies.trend import TrendVolTarget
from kestrel.strategy import spec_for

T0 = datetime(2019, 1, 6, tzinfo=UTC)  # a Sunday
DAYS = 600


def panel(seed: int = 5, coins: tuple[str, ...] = LARGE_8) -> pl.DataFrame:
    rnd = random.Random(seed)
    rows = []
    for k, s in enumerate(coins):
        p = 100.0
        drift = 0.002 * (k % 3)
        for d in range(DAYS):
            p *= math.exp(rnd.gauss(drift, 0.03))
            t = T0 + timedelta(days=d)
            rows.append({"open_time": t, "symbol": s, "history": 1, "open": p, "high": p,
                         "low": p, "close": p, "quote_volume": 1e8})  # fmt: skip
    return pl.DataFrame(rows)


def by_key(df: pl.DataFrame) -> dict[tuple[datetime, str], float]:
    return {(t, s): w for t, s, w in df.iter_rows() if s is not None}


def test_each_coin_is_the_sum_of_a_quarter_of_each_sleeve() -> None:
    bars = panel()
    mix = PursuedMix()
    got = by_key(mix.target_weights(bars))
    want: dict[tuple[datetime, str], float] = {}
    for sleeve in mix.sleeves(bars).values():
        for (t, s), w in by_key(sleeve).items():
            want[(t, s)] = want.get((t, s), 0.0) + w / SLEEVES
    want = {k: v for k, v in want.items() if v > 0}
    assert got.keys() == want.keys()
    assert all(got[k] == pytest.approx(want[k]) for k in got)
    assert any(s in ("BTCUSDT", "ETHUSDT", "SOLUSDT") for _, s in got)


def test_the_trend_sleeves_are_trend_vol_target_alone_and_g1_holds_its_sunday() -> None:
    bars = panel()
    sleeves = PursuedMix().sleeves(bars)
    btc = bars.filter(pl.col("symbol") == "BTCUSDT").sort("open_time")
    alone = TrendVolTarget("BTCUSDT").target_weights(btc).fill_null(0.0).to_list()
    assert sleeves["BTCUSDT"]["weight"].to_list() == alone
    g1 = BtcRegimeRotation().target_weights(bars)
    chosen = g1.filter(pl.col("symbol").is_not_null())
    assert not chosen.is_empty()
    sunday = chosen["open_time"][0]
    week = {(sunday + timedelta(days=k)) for k in range(7)}
    picked = set(chosen.filter(pl.col("open_time") == sunday)["symbol"].to_list())
    for t in week:
        days = sleeves["G1"].filter(pl.col("open_time") == t)
        assert set(days["symbol"].to_list()) == picked


def test_never_more_than_fully_invested_and_no_lookahead() -> None:
    bars = panel(seed=8)
    full = PursuedMix().target_weights(bars)
    assert full.group_by("open_time").agg(pl.col("weight").sum())["weight"].max() <= 1 + 1e-9
    for cut in (400, 480, 560):
        end = T0 + timedelta(days=cut)
        part = PursuedMix().target_weights(bars.filter(pl.col("open_time") <= end))
        assert part.equals(full.filter(pl.col("open_time") <= end))


def test_a_missing_coin_leaves_its_quarter_in_cash() -> None:
    bars = panel(coins=tuple(c for c in LARGE_8 if c != "SOLUSDT"))
    got = PursuedMix().target_weights(bars)
    assert "SOLUSDT" not in got["symbol"].to_list()
    spec = spec_for("pursued-mix")
    assert spec.kind == "research"
    assert set(spec.assets) == set(LARGE_8)
