"""Halt odds (kestrel.validation.halts): the live checks on a path, the textbook formula, the
resampled odds, and the command."""

from __future__ import annotations

import math
import random
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.validation import halts

REPO_CONFIG = str(Path(__file__).resolve().parents[1] / "kestrel.toml")


def test_a_fall_over_the_daily_limit_between_marks_trips_it() -> None:
    got = halts.walk([0.01, -0.16, 0.02], 0.15, 0.5)
    assert got.daily
    assert not got.drawdown
    assert not halts.walk([0.01, -0.14, 0.02], 0.15, 0.5).daily


def test_the_drawdown_is_from_the_peak_of_the_marks_so_far() -> None:
    up_then_down = [1.0] + [-0.1] * 6  # peak 2, then 2 x 0.9^6 = 1.06: 47% down
    got = halts.walk(up_then_down, 0.15, 0.5)
    assert not got.drawdown
    assert got.worst_drawdown == pytest.approx(1 - 0.9**6)
    assert halts.walk([*up_then_down, -0.1], 0.15, 0.5).drawdown  # 0.9^7: 52% down


def test_the_textbook_chance_of_ever_falling_half() -> None:
    rnd = random.Random(1)
    rets = [math.exp(rnd.gauss(0.001, 0.03)) - 1 for _ in range(2000)]
    logs = [math.log(1 + r) for r in rets]
    mu = sum(logs) / len(logs)
    var = sum((x - mu) ** 2 for x in logs) / (len(logs) - 1)
    assert halts.ever_below(rets, 0.5) == pytest.approx(math.exp(-2 * mu * math.log(2) / var))
    assert halts.ever_below([-0.01, 0.0, -0.02], 0.5) == 1.0  # no upward drift: certain
    assert halts.ever_below([0.0, 0.0, 0.0], 0.5) is None


def test_calm_returns_rarely_halt_and_wild_ones_almost_always_do() -> None:
    rnd = random.Random(2)
    calm = [rnd.gauss(0.0005, 0.005) for _ in range(1500)]
    wild = [rnd.gauss(0.0, 0.08) for _ in range(1500)]
    low = halts.odds(calm, 0.15, 0.5, resamples=300)
    high = halts.odds(wild, 0.15, 0.5, resamples=300)
    assert low.any == 0.0
    assert not low.history.daily
    assert high.any > 0.9
    assert high.daily > 0.5
    assert 0 <= high.median_worst <= 1
    assert low.horizon == 365
    with pytest.raises(ValueError, match="at least 2"):
        halts.odds([0.01], 0.15, 0.5)


def test_the_command_lists_every_account(tmp_path: Path) -> None:
    (tmp_path / "paper").mkdir()
    got = CliRunner().invoke(
        app, ["paper", "halt-odds", "--data-dir", str(tmp_path), "--config", REPO_CONFIG]
    )
    assert got.exit_code == 0
    assert "Halt odds" in got.output
    assert "15%" in got.output
