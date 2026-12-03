"""VWAP's direction in volatile spells (note does-vwap-tell-which-way-volatile-spells-go): the
daily VWAP from hourly bars, the signals and flags per day, non-overlapping weeks, the three
tests on synthetic days whose answer is known, and the note gate."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data.features import REGIME_VOLATILE, REGIME_VOLATILE_4H
from kestrel.studies import volatile_vwap as vv

T0 = datetime(2022, 1, 1, tzinfo=UTC)


def hourly(day: datetime, n: int = 24, volume: float = 1.0) -> pl.DataFrame:
    rows = [day + timedelta(hours=h) for h in range(n)]
    return pl.DataFrame({
        "open_time": rows, "high": [float(h + 2) for h in range(n)],
        "low": [float(h) for h in range(n)], "close": [float(h + 1) for h in range(n)],
        "quote_volume": [volume * (h + 1) for h in range(n)],
    })  # fmt: skip


def test_the_day_vwap_weights_typical_price_by_quote_volume() -> None:
    got = vv.daily_vwap(hourly(T0))
    tp = [h + 1.0 for h in range(24)]  # (h + 2 + h + h + 1) / 3
    weights = [h + 1.0 for h in range(24)]
    assert got[T0.date()] == pytest.approx(
        sum(a * b for a, b in zip(tp, weights, strict=True)) / sum(weights)
    )
    assert vv.daily_vwap(hourly(T0, n=23)) == {}  # a missing hour: no VWAP
    assert vv.daily_vwap(hourly(T0, volume=0.0)) == {}


def daily(
    closes: list[float], volatile: list[float | None], fast: list[float | None]
) -> pl.DataFrame:
    times = [T0 + timedelta(days=k) for k in range(len(closes))]
    return pl.DataFrame({
        "open_time": times, "close": closes, REGIME_VOLATILE: volatile, REGIME_VOLATILE_4H: fast,
    })  # fmt: skip


def test_each_day_has_its_side_flags_and_next_week() -> None:
    closes = [100.0 + k for k in range(40)]
    frame = daily(closes, [1.0] * 20 + [0.0] * 19 + [None], [None] * 40)
    vwap = {(T0 + timedelta(days=k)).date(): closes[k] - (1 if k % 2 else -1) for k in range(40)}
    got = vv.days(frame, vwap, "X")
    assert got[1].vwap_up is True  # close above the day's VWAP
    assert got[0].vwap_up is False
    assert got[0].flags == {"daily": True, "4h": None}
    assert got[25].flags["daily"] is False
    assert got[0].forward == pytest.approx(math.log(107 / 100))
    assert got[-1].forward is None  # no week after it
    assert len(vv.walk([d for d in got if d.forward is not None])) == 5  # 33 days, 7 apart


def make(
    edge: float, disagree_right: bool, n_weeks: int = 120, seed: int = 1
) -> dict[str, list[vv.Day]]:
    """One market of daily rows: on volatile days VWAP's side earns ``edge`` a week, MACD
    agrees two thirds of the time; when they disagree VWAP is right if ``disagree_right``."""
    rnd = random.Random(seed)
    rows = []
    for k in range(n_weeks * 7):
        t = T0 + timedelta(days=k)
        volatile = (k // 7) % 2 == 0
        up = rnd.random() < 0.5
        macd_up = up if rnd.random() < 0.66 else not up
        move = rnd.gauss(0, 0.03)
        if volatile:
            vwap_right = up == macd_up or disagree_right
            follows = up if vwap_right else not up  # which way the week goes
            move += edge if follows else -edge
        rows.append(vv.Day("X", t, up, macd_up, {"daily": volatile, "4h": volatile}, move))
    return {"X": rows}


def test_a_real_up_edge_that_beats_macd_proceeds() -> None:
    got = vv.judge(make(0.05, True), "daily")
    assert got.direction == "TREND"
    assert got.up_side
    assert got.beyond_macd == "pass"
    assert got.verdict == "PROCEED"
    assert "Verdict: PROCEED" in vv.format_result(["X"], got, got, [])


def test_no_edge_is_killed_and_few_disagreements_are_insufficient() -> None:
    none = vv.judge(make(0.0, True), "daily")
    assert none.direction == "KILL"
    assert none.verdict == "KILL"
    few = vv.judge(make(0.05, True, n_weeks=12), "daily")
    assert few.beyond_macd == "INSUFFICIENT"
    assert few.verdict == "KILL"


def test_vwap_losing_where_it_disagrees_with_macd_fails_test_3() -> None:
    got = vv.judge(make(0.05, False), "daily")
    assert got.beyond_macd == "FAIL"
    assert got.verdict == "KILL"


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["volatile-study", "BTCUSDT", "--signal", "vwap", "--research", "missing-note",
              "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
