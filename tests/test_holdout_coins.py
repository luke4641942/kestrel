"""The holdout test over a note's fixed coins (kestrel.validation.holdout_coins): the plan as
frozen, counts A and B, "never in", gaps and unscorable coins, the once-only record, and the
command's gate."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.validation import holdout_coins as hc
from kestrel.validation.holdout import HoldoutLog, HoldoutResult, Scored

SLUG = "does-the-btc-regime-rule-pass-a-holdout-year-on"
PLAN = hc.PLANS[SLUG]


def test_the_plan_is_the_frozen_notes() -> None:
    assert PLAN.strategy == "btc-regime-trend"
    assert PLAN.rival == "trend-vol-target"
    assert [c.removesuffix("USDT") for c in PLAN.coins] == [
        "BNB", "DOGE", "ZEC", "ENA", "LINK", "PEPE", "TAO", "LTC", "CAKE", "PENGU",
    ]  # fmt: skip
    assert PLAN.need == 6
    assert PLAN.start == datetime(2025, 11, 1, tzinfo=UTC)
    assert PLAN.end == datetime(2026, 11, 1, tzinfo=UTC)
    assert PLAN.warmup_start < PLAN.start
    assert set(PLAN.also_without) == {"BNBUSDT", "DOGEUSDT", "LINKUSDT", "LTCUSDT"}


def daily(start: datetime, days: int, skip: int | None = None) -> pl.DataFrame:
    times = [start + timedelta(days=k) for k in range(days) if k != skip]
    return pl.DataFrame({"open_time": times, "close": [1.0] * len(times)})


def result(
    symbol: str, ret: float, held: float, exposure: float = 0.5, dd: float = -0.2
) -> HoldoutResult:
    """A falling year (holding's Sharpe below zero): the edge rule compares returns."""
    return HoldoutResult(
        "x", symbol, {}, PLAN.start, PLAN.end, exposure,
        Scored(0.1, ret, dd), Scored(-0.5, held, -0.6), held * exposure,
    )  # fmt: skip


def plan(coins: tuple[str, ...]) -> hc.Plan:
    return hc.Plan(
        "mine", "rival", coins, PLAN.warmup_start, PLAN.start, PLAN.end, need=2,
        also_without=("C",),
    )  # fmt: skip


def run(p: hc.Plan, outcomes: dict[tuple[str, str], HoldoutResult],
        bars: dict[str, pl.DataFrame] | None = None) -> hc.Result:  # fmt: skip
    whole = daily(PLAN.warmup_start, 520)

    def load(strategy: str, symbol: str) -> pl.DataFrame:
        if symbol == "BAD":
            raise ValueError("no stored bars")
        return (bars or {}).get(symbol, whole)

    return hc.run(p, load, lambda k, s, _b: outcomes[(k, s)])


def test_counts_a_and_b_with_never_in_a_fail() -> None:
    p = plan(("A", "B", "C", "D"))
    got = run(p, {
        ("mine", "A"): result("A", -0.05, -0.30), ("rival", "A"): result("A", -0.10, -0.30),
        ("mine", "B"): result("B", -0.20, -0.30), ("rival", "B"): result("B", -0.05, -0.30),
        ("mine", "C"): result("C", 0.0, -0.30, exposure=0.0),
        ("rival", "C"): result("C", -0.01, -0.30),
        ("mine", "D"): result("D", -0.10, -0.30, dd=-0.55),
        ("rival", "D"): result("D", -0.20, -0.30),
    })  # fmt: skip
    a = {c.symbol: c.a for c in got.coins}
    b = {c.symbol: c.b for c in got.coins}
    assert a == {"A": True, "B": False, "C": False, "D": False}  # B: -20% vs -15%; D: drawdown
    assert b == {"A": True, "B": False, "C": True, "D": True}
    assert got.coins[2].never_in
    assert (got.count("a"), got.count("b")) == (1, 3)
    assert got.count("b", ("C",)) == 2
    assert not got.passes  # A needs 2
    text = hc.format_result(got)
    assert "never" in text
    assert "Never in during the year: C" in text
    assert "A. Beats holding" in text
    assert "1 of 4" in text


def test_an_unscorable_coin_fails_both_and_a_gap_runs_on_the_latest_history() -> None:
    p = plan(("BAD", "GAP", "LATE"))
    gap = daily(PLAN.warmup_start, 520, skip=10)
    late = daily(PLAN.warmup_start, 520, skip=200)  # the gap falls after the scored start
    got = run(p, {
        ("mine", "GAP"): result("GAP", 0.1, -0.3), ("rival", "GAP"): result("GAP", 0.0, -0.3),
    }, {"GAP": gap, "LATE": late})  # fmt: skip
    bad, gapped, late_ = got.coins
    assert bad.problem == "no stored bars"
    assert not bad.a
    assert not bad.b
    assert gapped.first_bar == PLAN.warmup_start + timedelta(days=11)
    assert gapped.a
    assert gapped.b
    assert late_.problem is not None
    assert "unbroken" in late_.problem
    assert "not scored" in hc.format_result(got)


def test_latest_unbroken_cuts_at_the_last_gap() -> None:
    frame = daily(PLAN.warmup_start, 30, skip=5)
    assert hc.latest_unbroken(frame, timedelta(days=1)).height == 24
    whole = daily(PLAN.warmup_start, 30)
    assert hc.latest_unbroken(whole, timedelta(days=1)).height == 30


def test_the_record_is_written_once(tmp_path: Path) -> None:
    log = HoldoutLog(tmp_path)
    got = run(plan(("A",)), {
        ("mine", "A"): result("A", 0.1, -0.3), ("rival", "A"): result("A", 0.0, -0.3),
    })  # fmt: skip
    path = hc.record(log, "a-note", 1, got)
    assert path.exists()
    assert log.used("a-note")
    with pytest.raises(ValueError, match="used once"):
        hc.record(log, "a-note", 1, got)


def test_the_command_needs_a_planned_frozen_note(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)]
    unknown = runner.invoke(app, ["holdout-coins", "--research", "some-note", *args])
    assert unknown.exit_code == 1
    assert "no coin list fixed" in unknown.output
    unfrozen = runner.invoke(app, ["holdout-coins", "--research", SLUG, *args])
    assert unfrozen.exit_code == 1
    assert not HoldoutLog(tmp_path).used(SLUG)


def test_a_recorded_test_lists_as_one_coin_records_for_the_api(tmp_path: Path) -> None:
    from kestrel.api.models import HoldoutOut

    log = HoldoutLog(tmp_path)
    got = run(plan(("A", "BAD", "C")), {
        ("mine", "A"): result("A", 0.1, -0.3), ("rival", "A"): result("A", 0.0, -0.3),
        ("mine", "C"): result("C", 0.0, -0.3, exposure=0.0),
        ("rival", "C"): result("C", 0.0, -0.3),
    })  # fmt: skip
    hc.record(log, "a-note", 1, got)
    rows = [row for r in log.records() for row in hc.as_rows(r)]
    assert [r["symbol"] for r in rows] == ["A", "C"]  # BAD wasn't scored
    out = [HoldoutOut.model_validate(r) for r in rows]
    assert out[0].passes
    assert out[0].edge_passes
    assert out[0].falling_year
    assert not out[1].passes  # never in fails A, though its return ties
    assert hc.as_rows({"research": "x"}) == [{"research": "x"}]  # a one-coin record as it is
    assert hc.as_rows({"research": "x", "kind": "study"}) == []  # a study's read: not listed
