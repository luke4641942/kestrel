"""Trend-vol-target sized by downside volatility (kestrel.strategies.trend.TrendDownsideVol):
falls shrink the position and rallies don't, it matches trend-vol-target's sizing on a
symmetric market, and trend-vol-target itself is unchanged by the refactor."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import polars as pl
import pytest

from kestrel.strategies.trend import TrendDownsideVol, TrendVolTarget


def bars(returns: list[float]) -> pl.DataFrame:
    closes = [100.0]
    for r in returns:
        closes.append(closes[-1] * math.exp(r))
    t0 = datetime(2021, 1, 1, tzinfo=UTC)
    return pl.DataFrame({
        "open_time": [t0 + timedelta(days=k) for k in range(len(closes))],
        "open": closes, "high": closes, "low": closes, "close": closes,
    })  # fmt: skip


def test_rallies_do_not_shrink_the_position_but_falls_do() -> None:
    rnd = random.Random(1)
    calm_up = [0.004 + abs(rnd.gauss(0, 0.05)) for _ in range(200)]  # big up days only
    weights = TrendDownsideVol("X").target_weights(bars(calm_up)).to_list()
    plain = TrendVolTarget("X").target_weights(bars(calm_up)).to_list()
    assert weights[-1] == pytest.approx(1.0)  # no down days: no downside volatility
    assert plain[-1] < 1.0  # the plain rule sizes down for the same rally
    # A long rise, then a choppy last month: up 5%, down 4%, alternately (falls inside the window).
    choppy = [0.01] * 150 + [0.05 if k % 2 else -0.04 for k in range(30)]
    got = TrendDownsideVol("X").target_weights(bars(choppy)).to_list()[-1]
    down = math.sqrt(2 * sum(0.04**2 for _ in range(15)) / 30) * math.sqrt(365)
    assert got == pytest.approx(min(1.0, 0.5 / down))
    assert got < 1.0


def test_on_a_symmetric_zero_drift_market_it_reads_like_the_standard_deviation() -> None:
    rnd = random.Random(3)
    frame = pl.DataFrame({"r": [rnd.gauss(0.0, 0.05) for _ in range(20_000)]})
    window = 20_000
    got = frame.select(
        down=TrendDownsideVol("X")._volatility(pl.col("r"), window),
        sd=TrendVolTarget("X")._volatility(pl.col("r"), window),
    ).tail(1)
    assert got["down"][0] / got["sd"][0] == pytest.approx(1.0, abs=0.03)


def test_trend_vol_target_reads_the_same_after_the_refactor() -> None:
    rnd = random.Random(7)
    r = [rnd.gauss(0.001, 0.04) for _ in range(400)]
    frame = bars(r)
    log = [math.log(frame["close"][i] / frame["close"][i - 1]) for i in range(1, frame.height)]
    window = log[-30:]
    mean = sum(window) / 30
    vol = math.sqrt(sum((x - mean) ** 2 for x in window) / 29) * math.sqrt(365)
    strat = TrendVolTarget("X")
    votes = strat.vote_count(frame).to_list()[-1]
    expected = votes / 3 * min(1.0, 0.5 / vol)
    assert strat.target_weights(frame).to_list()[-1] == pytest.approx(expected)
