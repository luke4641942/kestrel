"""The Monitoring Tag short on new tags (note shorting-the-monitoring-tag-on-new-tags): the
frozen events, tags in force from the log, the API top-up, the once-only holdout record with
its coin list, and the note gate."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import funding
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.data.tags import Notice
from kestrel.studies import tag_short as ts
from kestrel.studies import tag_short_2 as t2
from kestrel.studies.delisting_short import PERP_VENUE


def test_the_events_are_the_frozen_notes() -> None:
    assert len(t2.EVENTS) == 14
    assert sum(len(c) for _, c in t2.EVENTS) == 70
    assert t2.EVENTS[0] == (date(2025, 10, 9), ("WAN",))
    assert t2.EVENTS[-1] == (date(2026, 10, 9), ("BICO", "CVC"))
    assert all(d < date(2026, 11, 1) for d, _ in t2.EVENTS)  # 2026-11-20 left out


def notice(effective: str, added: list[str], removed: list[str]) -> Notice:
    return Notice("c" + effective, 49, "t", effective, effective, added, removed, "now", True)


def test_tags_in_force_follow_each_coins_latest_notice() -> None:
    log = [
        notice("2026-01-02", ["FLOW"], []),
        notice("2026-03-06", ["WIF"], ["FLOW"]),
        notice("2026-04-14", ["MLN"], []),  # tagged in 2023, removed 2024-07-01, tagged again
    ]
    tagged = t2.in_force(t2.history(log))
    assert "FLOW" in tagged(date(2026, 3, 5))
    assert "FLOW" not in tagged(date(2026, 3, 6))  # a removal on day 0 counts
    assert "WIF" not in tagged(date(2026, 3, 6))  # an addition on day 0 doesn't
    assert "MLN" in tagged(date(2023, 10, 4))
    assert "MLN" not in tagged(date(2025, 1, 1))
    assert "MLN" in tagged(date(2026, 4, 15))
    assert "BETA" in tagged(date(2026, 1, 1))  # findings 43's own events still count


def test_the_api_top_up_merges_bars_and_funding(tmp_path: Path) -> None:
    day = int(datetime(2026, 11, 1, tzinfo=UTC).timestamp() * 1000)

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/klines"):
            ms = 86_400_000
            rows = [[day + k * ms, "1", "2", "0.5", "1.5", "10", day + (k + 1) * ms - 1,
                     "15", 3, "5", "7", "0"] for k in range(3)]  # fmt: skip
            return httpx.Response(200, json=rows)
        return httpx.Response(200, json=[
            {"fundingTime": day + h * 3_600_000, "fundingRate": "-0.001"} for h in (0, 8, 16)
        ])  # fmt: skip

    http = httpx.Client(transport=httpx.MockTransport(reply))
    n = t2.topup_perp(http, tmp_path, "BICOUSDT", date(2026, 11, 1),
                      datetime(2026, 11, 3, tzinfo=UTC))  # fmt: skip
    assert n == 2  # the third bar hasn't closed by the cut-off
    bars = ParquetStore(tmp_path, venue=PERP_VENUE).read("BICOUSDT", Interval.D1)
    assert bars.height == 2
    rates = funding.load(tmp_path, "BICOUSDT")
    assert rates["rate"].to_list() == [-0.001] * 3
    assert rates["interval_hours"].to_list() == [8, 8, 8]


def test_the_record_lists_the_coins_read_and_is_written_once(tmp_path: Path) -> None:
    result = ts.TagShortResult([
        ts.EventResult(date(2026, 10, 9), [], [("BICO", -0.1)], [("XYZ", 0.0), ("ABC", 0.1)], [])
    ])  # fmt: skip
    read = t2.coins_read(result)
    assert {"WAN", "BICO", "CVC", "XYZ", "ABC"} <= set(read)
    assert read == sorted(read)
    path = t2.record(tmp_path, 1, result)
    assert path.exists()
    with pytest.raises(ValueError, match="used once"):
        t2.record(tmp_path, 1, result)


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["short-study", "monitoring-tag-2", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "shorting-the-monitoring-tag-on-new-tags" in got.output
    assert not (tmp_path / "holdout").exists()
