"""The go-live rule (kestrel.validation.golive): each gate on synthetic tracking, the
clearance file, holding a basket, the paired bootstrap, and the note gate."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.execution.tracking import DayTrack, FillTrack, Tracking
from kestrel.validation import golive as gl

START = datetime(2026, 12, 2, tzinfo=UTC)


def tracking(
    returns: list[float], *, mismatch_at: int | None = None, missed: int = 0, fills: int = 0
) -> Tracking:
    equity = [Decimal(330)]
    for r in returns:
        equity.append(equity[-1] * Decimal(str(1 + r)))
    days = [
        DayTrack(
            START + timedelta(days=i), e, e, Decimal("0.5"),
            Decimal("0.4") if i == mismatch_at else Decimal("0.5"), i < missed,
        )
        for i, e in enumerate(equity)
    ]  # fmt: skip
    trades = [FillTrack(f"t{i}", "BTCUSDT", "buy", Decimal(9), Decimal(10)) for i in range(fills)]
    return Tracking(days, trades)


def noise(n: int, mean: float = 0.002, seed: int = 1) -> list[float]:
    rnd = random.Random(seed)
    return [rnd.gauss(mean, 0.02) for _ in range(n)]


def test_execution_fails_on_a_mismatch_and_waits_on_an_open_halt() -> None:
    assert gl.execution(tracking(noise(10), mismatch_at=3), [], final=False).status == "fail"
    halted = [{"type": "halt", "reason": "drawdown"}]
    assert gl.execution(tracking(noise(10)), halted, final=False).status == "pending"
    assert gl.execution(tracking(noise(10)), halted, final=True).status == "fail"
    resumed = [*halted, {"type": "resume", "reason": "matches its replay"}]
    assert gl.execution(tracking(noise(10)), resumed, final=True).status == "pass"


def test_more_than_a_tenth_of_days_missed_fails_at_the_verdict() -> None:
    assert gl.execution(tracking(noise(20), missed=3), [], final=True).status == "fail"
    assert gl.execution(tracking(noise(20), missed=2), [], final=True).status == "pass"


def test_a_decay_flag_fails_unless_cleared_before_the_next_review(tmp_path: Path) -> None:
    reference = noise(2000, mean=0.003)
    bad = noise(100, mean=-0.02, seed=4)
    before = START + timedelta(days=150)
    after = START + timedelta(days=200)
    gate, reviews = gl.decay_reviews(bad, reference, START, {}, before)
    assert reviews[0].flagged
    assert gate.status == "pending"
    assert "clear it before" in gate.detail
    assert gl.decay_reviews(bad, reference, START, {}, after)[0].status == "fail"
    gl.clear_flag(tmp_path, 90, "a crash the backtest had too", before)
    cleared = gl.clearances(tmp_path)
    gate, reviews = gl.decay_reviews(bad, reference, START, cleared, after)
    assert reviews[0].cleared == "a crash the backtest had too"
    assert gate.status == "pending"  # cleared; the 182-day review hasn't come yet
    assert "clear it" not in gate.detail
    late = {90: (after, "too late")}
    assert gl.decay_reviews(bad, reference, START, late, after)[0].status == "fail"


def test_a_flag_at_the_verdict_cannot_be_cleared(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="90- and 182-day"):
        gl.clear_flag(tmp_path, 395, "no", START)
    with pytest.raises(ValueError, match="why"):
        gl.clear_flag(tmp_path, 90, " ", START)
    gl.clear_flag(tmp_path, 90, "once", START)
    with pytest.raises(ValueError, match="already"):
        gl.clear_flag(tmp_path, 90, "twice", START)


def test_holding_a_basket_is_the_mean_of_its_coins_each_day() -> None:
    days = [START + timedelta(days=i) for i in range(3)]
    prices = pl.DataFrame({
        "open_time": [*days, *days[:2]], "symbol": ["A"] * 3 + ["B"] * 2,
        "close": [100.0, 110.0, 99.0, 50.0, 40.0],
    })  # fmt: skip
    got = gl.held_returns(prices, days)
    assert got[0] == pytest.approx((0.10 - 0.20) / 2)
    assert got[1] == pytest.approx(-0.10)  # B has no bar on the third day
    assert gl.held_returns(prices, [days[0], START + timedelta(days=9)]) == [None]
    assert gl.paired([0.1, 0.2], [None, 0.3]) == ([0.2], [0.3])


def test_the_edge_gate_catches_a_collapsed_edge_and_passes_a_live_one() -> None:
    held = noise(2000, mean=0.001, seed=2)
    strategy = [h + 0.002 + e for h, e in zip(held, noise(2000, mean=0.0, seed=3), strict=True)]
    floor, median = gl.gap_band(strategy, held, 395)
    assert floor < median
    later_held = noise(395, mean=0.001, seed=7)
    kept = [h + 0.002 + e for h, e in zip(later_held, noise(395, 0.0, 8), strict=True)]
    collapsed = [h * 0.3 - 0.003 for h in later_held]
    ref = lambda: (strategy, held)  # noqa: E731
    assert gl.edge(kept, later_held, ref, final=True).status == "pass"
    assert gl.edge(collapsed, later_held, ref, final=True).status == "fail"
    assert gl.edge(collapsed, later_held, ref, final=False).status == "pending"
    assert gl.edge(kept[:30], later_held[:30], ref, final=True).status == "pending"


def test_costs_pass_within_twice_the_backtest() -> None:
    t = tracking(noise(5), fills=3)  # the model charged 10 bps a fill
    assert gl.costs(t, 6.0, final=True).status == "pass"
    assert gl.costs(t, 4.0, final=True).status == "fail"
    assert gl.costs(tracking(noise(5)), 6.0, final=True).status == "pending"


def test_the_verdict_waits_for_day_395_and_any_fail_ends_it() -> None:
    passing = [gl.Gate(n, "pass", "") for n in ("a", "b", "c", "d")]
    assert gl.GoLive("pmix", 395, passing).verdict == "pass"
    assert gl.GoLive("pmix", 394, passing).verdict == "pending"
    failed = [*passing[:3], gl.Gate("d", "fail", "")]
    assert gl.GoLive("pmix", 100, failed).verdict == "fail"
    text = gl.format_golive(gl.GoLive("tvt-btc", 395, passing))
    assert "Not the candidate" in text
    assert "PASSES" in text


def test_daily_pairs_line_a_backtest_up_with_holding() -> None:
    closes = [100.0, 105.0, 110.25]
    days = [START + timedelta(days=i) for i in range(3)]
    prices = pl.DataFrame({"open_time": days, "symbol": ["A"] * 3, "close": closes})
    equity = pl.DataFrame({
        "close_time": [d + timedelta(days=1) for d in days], "equity": [330.0, 346.5, 363.825],
    })  # fmt: skip
    s, h = gl.daily_pairs(equity, prices)
    assert s == pytest.approx([0.05, 0.05])
    assert h == pytest.approx([0.05, 0.05])
    assert not math.isnan(sum(s))


def test_the_command_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["paper", "go-live", "pmix", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert gl.NOTE in got.output
