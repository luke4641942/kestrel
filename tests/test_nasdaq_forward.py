"""The Nasdaq rule's forward record (kestrel.studies.nasdaq_forward), on synthetic 2010 data."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from kestrel import ix_backtest as ixb
from kestrel.backtest.intraday import NEW_YORK
from kestrel.data import index_cfd
from kestrel.research import SECTIONS, ResearchStore
from kestrel.studies import nasdaq_forward as nf
from kestrel.validation.deflated import every_pool
from kestrel.validation.log import ValidationLog
from tests.test_ix_backtest import config, world  # noqa: F401  (the fixture)

FROZEN = datetime(2010, 6, 1, 12, 0, tzinfo=UTC)  # before the 13:30 UTC open


@pytest.fixture
def forward(
    world: tuple[ResearchStore, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[ResearchStore, Path, list[tuple[datetime, datetime]]]:
    store, data = world
    ixb.run(store, data, config(), "reproduce")
    ixb.run(store, data, config(), "verdict")
    slug = store.create("A forward record of the Nasdaq intraday rule").slug
    assert slug == nf.NOTE
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), nf.KEY)
    store.freeze(slug, 1)
    note = store.root / slug / "notes" / "v1.json"
    doc = json.loads(note.read_text())
    doc["frozen_at"] = FROZEN.isoformat()
    note.write_text(json.dumps(doc))
    monkeypatch.setattr(nf, "COLLAPSE_SESSIONS", 15)
    monkeypatch.setattr(nf, "VERDICT_SESSIONS", 35)
    monkeypatch.setattr(nf, "PATHS", 200)
    monkeypatch.setattr(nf, "SEEDS", 3)
    return store, data, []


def fetcher(data: Path, calls: list[tuple[datetime, datetime]]) -> nf.Fetch:
    frame = pl.read_parquet(index_cfd.path(data, "NAS100_USD"))

    def fetch(start: datetime, stop: datetime) -> pl.DataFrame:
        calls.append((start, stop))
        return frame.filter((pl.col("open_time") >= start) & (pl.col("open_time") < stop))

    return fetch


def at(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time(), NEW_YORK).astimezone(UTC)


def test_the_calendar() -> None:
    assert nf.first_session(datetime(2026, 12, 7, 2, 24, tzinfo=UTC)) == date(2026, 12, 7)
    assert nf.first_session(datetime(2026, 12, 7, 15, 0, tzinfo=UTC)) == date(2026, 12, 8)
    assert nf.first_session(datetime(2026, 12, 24, 23, 0, tzinfo=UTC)) == date(2026, 12, 28)
    assert nf.nth_session(date(2026, 12, 7), 252) == date(2027, 12, 7)
    assert nf.closed_sessions(date(2026, 12, 7), at(date(2026, 12, 7))) == 0
    assert nf.closed_sessions(date(2026, 12, 7), at(date(2026, 12, 8))) == 1
    assert nf.closed_sessions(date(2026, 12, 7), at(date(2026, 12, 14))) == 5


def test_daily_r_sums_by_exit_day_over_every_calendar_day() -> None:
    first, last = date(2020, 1, 1), date(2020, 1, 5)
    days = [date(2020, 1, 2), date(2020, 1, 2), date(2020, 1, 4)]
    assert nf.daily_r(days, [1.0, -0.5, 2.0], first, last) == [0.0, 0.5, 0.0, 2.0, 0.0]


def test_the_floor_is_recorded_before_anything_is_fetched(
    forward: tuple[ResearchStore, Path, list[tuple[datetime, datetime]]],
) -> None:
    store, data, calls = forward
    report = nf.step(store, data, config(), fetcher(data, calls), at(date(2010, 6, 3)))
    assert "Forward record started" in report
    assert calls == []
    record = nf.load_record(data)
    assert record is not None
    assert record["first_session"] == "2010-06-01"
    assert record["collapse"]["last_session"] == str(nf.nth_session(date(2010, 6, 1), 15))
    assert record["collapse"]["floor"] <= record["collapse"]["median"]
    report = nf.step(store, data, config(), fetcher(data, calls), at(date(2010, 6, 3)))
    assert "nothing is due" in report
    assert "2 sessions closed" in report
    assert calls == []


def test_candles_before_the_floor_are_refused(
    forward: tuple[ResearchStore, Path, list[tuple[datetime, datetime]]],
) -> None:
    store, data, _ = forward
    nf.candles_path(data).parent.mkdir(parents=True)
    nf.candles_path(data).write_bytes(b"")
    with pytest.raises(ValueError, match="before the floor"):
        nf.step(store, data, config(), None, at(date(2010, 6, 3)))


def test_the_checkpoints_run_once_each_and_the_verdict_is_one_index_trial(
    forward: tuple[ResearchStore, Path, list[tuple[datetime, datetime]]],
) -> None:
    store, data, calls = forward
    fetch = fetcher(data, calls)
    nf.step(store, data, config(), fetch, FROZEN)
    record = nf.load_record(data)
    assert record is not None
    record["collapse"]["floor"] = -1e9  # so the record carries on to the verdict
    nf._write(data, record)
    with pytest.raises(ValueError, match="needs OANDA"):
        nf.step(store, data, config(), None, at(date(2010, 7, 1)))
    report = nf.step(store, data, config(), fetch, at(date(2010, 7, 1)))
    assert "Collapse check" in report
    assert "CONTINUES" in report
    assert "reproduces from today's code: yes" in report
    last = date.fromisoformat(record["collapse"]["last_session"])
    assert calls[-1][1] == at(last + timedelta(days=1))
    assert ValidationLog(data).studies() == []  # not a trial
    assert "nothing is due" in nf.step(store, data, config(), fetch, at(date(2010, 7, 1)))
    report = nf.step(store, data, config(), fetch, at(date(2010, 8, 20)))
    assert "Verdict" in report
    studies = ValidationLog(data).studies()
    assert [(s["kind"], s["market"], s["verdict"] in ("HOLDS", "FAILS")) for s in studies] == [
        ("forward-record", "indices", True)
    ]
    pools = every_pool([], studies)
    assert (pools["indices"].count, pools["main"].count) == (1, 0)
    assert "complete" in nf.step(store, data, config(), fetch, at(date(2010, 8, 20)))


def test_a_collapse_stops_the_record(
    forward: tuple[ResearchStore, Path, list[tuple[datetime, datetime]]],
) -> None:
    store, data, calls = forward
    fetch = fetcher(data, calls)
    nf.step(store, data, config(), fetch, FROZEN)
    record = nf.load_record(data)
    assert record is not None
    record["collapse"]["floor"] = 1e9
    nf._write(data, record)
    assert "COLLAPSED" in nf.step(store, data, config(), fetch, at(date(2010, 7, 1)))
    assert "stopped" in nf.step(store, data, config(), fetch, at(date(2010, 8, 20)))
    assert ValidationLog(data).studies() == []
