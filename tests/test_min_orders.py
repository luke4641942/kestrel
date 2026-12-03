"""The 5 USDT minimum study (kestrel.studies.min_orders): each pair re-run at its own cash
and at 5,000, verdicts compared, and the note gate."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import min_orders as mo


def test_a_verdict_changes_only_when_beating_flips_between_sizes() -> None:
    calls: list[tuple[str, Decimal]] = []

    def rerun(run: str, against: str, cash: Decimal) -> tuple[mo.Side, mo.Side, Decimal]:
        calls.append((run, cash))
        big = cash == mo.BIG
        flips = run == mo.PAIRS[0].run
        mine = mo.Side(1.0 if (big and flips) else 0.5, 0 if big else 10, 100)
        return mine, mo.Side(0.8, 0, 50), cash or Decimal(330)

    rows = mo.run(rerun)
    assert len(rows) == len(mo.PAIRS)
    assert {c for _, c in calls} == {Decimal(0), mo.BIG}
    assert [r.changes for r in rows] == [True] + [False] * (len(rows) - 1)
    assert rows[0].cash == Decimal(330)
    text = mo.format_result(rows)
    assert "Verdicts that change with the account size: 1 of" in text
    assert mo.PAIRS[0].label in text


def test_the_pairs_are_fixed_and_named() -> None:
    assert len({p.run for p in mo.PAIRS}) == len(mo.PAIRS)
    assert all(p.against_label for p in mo.PAIRS)


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["min-order-study", "--research-dir", str(tmp_path / "r"), "--data-dir",
              str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "does-the-5-usdt-minimum-distort-the-basket" in got.output
