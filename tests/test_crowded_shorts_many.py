"""Many crowded shorts on one day, part 1 (note do-many-crowded-shorts-on-one-day-squeeze):
many-dates, the new dates against findings 46's 8, the direction check, and the note gate."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import crowded_shorts as cs
from kestrel.studies import crowded_shorts_many as csm


def event(d: date, coin: str, net: float, control_net: float = 0.0) -> cs.Event:
    e = cs.CoinDay(coin, d, True, True, -0.1, net, False, False, 1e6, False)
    controls = tuple(
        cs.CoinDay(f"C{k}", d, False, False, -0.1, control_net, False, False, 1e6, False)
        for k in range(5)
    )
    return cs.Event(e, controls)


SEEN_DAY = date(2022, 1, 23)
NEW_DAY = date(2023, 3, 1)


def test_the_seen_dates_are_findings_46s_eight() -> None:
    assert len(csm.SEEN) == 8
    assert SEEN_DAY in csm.SEEN


def test_only_dates_with_3_or_more_events_count_and_new_ones_are_apart() -> None:
    evs = [event(SEEN_DAY, f"S{k}", 0.10) for k in range(3)]
    evs += [event(NEW_DAY, f"N{k}", -0.05) for k in range(4)]
    evs += [event(NEW_DAY + timedelta(days=1), f"F{k}", 0.5) for k in range(2)]  # only 2
    got = csm.run(evs, {SEEN_DAY: True})
    assert [m.day for m in got.dates] == [SEEN_DAY, NEW_DAY]
    assert [m.new for m in got.dates] == [False, True]
    assert got.dates[0].btc_on is True
    assert got.dates[1].btc_on is None
    assert got.all.events == 7
    assert got.new.events == 4
    assert got.new.excess == pytest.approx(-0.05)
    assert got.direction == "contradicted"
    assert got.all.verdict == "INSUFFICIENT"
    text = csm.format_result(got, 10)
    assert "contradicted" in text
    assert "2023-03-01 new: 4 coins" in text


def test_positive_new_dates_are_consistent_and_none_are_said() -> None:
    evs = [event(NEW_DAY, f"N{k}", 0.05) for k in range(3)]
    assert csm.run(evs, {}).direction == "consistent"
    evs = [event(SEEN_DAY, f"S{k}", 0.05) for k in range(3)]
    assert csm.run(evs, {}).direction == "no new dates"


def test_part_1_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["event-study", "crowded-shorts-many", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-many-crowded-shorts-on-one-day-squeeze" in got.output
