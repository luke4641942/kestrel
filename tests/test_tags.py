"""Binance's Monitoring Tag notices (kestrel.data.tags): title parsing on the real formats,
the append-only log (no duplicates, backfilled marks, parse errors kept), and the schedule."""

from __future__ import annotations

import json
import plistlib
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import tags

NOW = datetime(2026, 12, 2, tzinfo=UTC)
PUBLISHED = datetime(2026, 11, 19, 8, tzinfo=UTC)


@pytest.mark.parametrize(
    ("title", "added", "removed", "effective"),
    [
        ("Binance Will Extend the Monitoring Tag to Include BICO & CVC on 2026-10-09",
         ["BICO", "CVC"], [], "2026-10-09"),
        ("Binance Will Extend the Monitoring Tag to Include BANK, INIT, MITO, ONE, THE & ZIL, "
         "Remove the Seed Tag for MORPHO & HYPE on 2026-11-20",
         ["BANK", "INIT", "MITO", "ONE", "THE", "ZIL"], [], "2026-11-20"),
        ("Binance Will Remove the Monitoring Tag for ZEC and the Seed Tag for ENA, PYTH, TAO & W "
         "on 2025-07-09", [], ["ZEC"], "2025-07-09"),
        ("Binance Will Extend the Monitoring Tag to Include WAN, Remove the Monitoring Tag for "
         "GPS & MBL, and Remove the Seed Tag for BERA, BIO, ZK & ZRO on 2025-10-09",
         ["WAN"], ["GPS", "MBL"], "2025-10-09"),
        ("Binance Will Extend the Monitoring Tag to Include FARM, HIGH, MLN, RESOLV, SYS, TRU & "
         "VELODROME, Remove the Seed Tag for XAUT on 2026-04-14",
         ["FARM", "HIGH", "MLN", "RESOLV", "SYS", "TRU", "VELODROME"], [], "2026-04-14"),
        ("Binance Will Extend the Monitoring Tag to Include A2Z & 1INCH", ["A2Z", "1INCH"], [],
         "2026-11-19"),
        ("Binance Will Extend the Monitoring Tag to GPS on 2025-03-07", ["GPS"], [], "2025-03-07"),
    ],
)  # fmt: skip
def test_titles_parse_into_added_and_removed_coins(
    title: str, added: list[str], removed: list[str], effective: str
) -> None:
    got = tags.parse("c", 49, title, PUBLISHED, NOW)
    assert got.added == added
    assert got.removed == removed
    assert got.effective == effective
    assert got.parse_error is None
    assert got.backfilled  # published before the log began (2026-12-01)


def test_an_unparsable_title_is_kept_with_an_error() -> None:
    got = tags.parse("c", 49, "Update on the Monitoring Tag quiz", PUBLISHED, NOW)
    assert got.parse_error == "no coins found in the title"
    assert tags.parse("c", 49, "x", datetime(2026, 1, 1, tzinfo=UTC), NOW).backfilled


def feed(articles: dict[int, list[tuple[str, str, datetime]]]) -> httpx.Client:
    def reply(request: httpx.Request) -> httpx.Response:
        cat, page = int(request.url.params["catalogId"]), int(request.url.params["pageNo"])
        rows = articles.get(cat, []) if page == 1 else []
        return httpx.Response(200, json={"data": {"catalogs": [{"articles": [
            {"code": c, "title": t, "releaseDate": int(p.timestamp() * 1000)} for c, t, p in rows
        ]}]}})  # fmt: skip

    return httpx.Client(transport=httpx.MockTransport(reply))


def test_the_log_appends_new_notices_once_oldest_first(tmp_path: Path) -> None:
    old = datetime(2025, 12, 1, tzinfo=UTC)
    articles = {
        49: [
            ("b", "Binance Will Extend the Monitoring Tag to Include BICO & CVC on 2026-10-09",
             datetime(2026, 10, 8, tzinfo=UTC)),
            ("x", "Binance Will List Something", PUBLISHED),
            ("a", "Binance Will Extend the Monitoring Tag to Include DENT on 2025-12-01", old),
        ],
        161: [("c", "Binance Will Extend the Monitoring Tag to Include ACT on 2026-12-03",
               datetime(2026, 12, 2, tzinfo=UTC))],
    }  # fmt: skip
    got = tags.ingest(feed(articles), tmp_path, date(2025, 1, 1), now=NOW)
    assert [n.code for n in got] == ["a", "b", "c"]
    assert [n.backfilled for n in got] == [True, True, False]
    assert got[2].catalog == 161
    again = tags.ingest(feed(articles), tmp_path, date(2025, 1, 1), now=NOW)
    assert again == []
    lines = tags.path(tmp_path).read_text().splitlines()
    assert [json.loads(x)["code"] for x in lines] == ["a", "b", "c"]
    assert tags.load(tmp_path)[0].added == ["DENT"]
    later = tags.ingest(feed(articles), tmp_path, date(2026, 1, 1), now=NOW)
    assert later == []


def test_the_schedule_runs_daily_and_can_be_removed(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["schedule-tags", "--agents-dir", str(tmp_path), "--data-dir", str(tmp_path / "d")]
    got = runner.invoke(app, args)
    assert got.exit_code == 0
    job = plistlib.loads((tmp_path / "com.kestrel.tags.plist").read_bytes())
    assert job["StartCalendarInterval"] == [{"Hour": 11, "Minute": 20}]
    assert "ingest-tags" in job["ProgramArguments"][-1]
    assert runner.invoke(app, [*args, "--remove"]).exit_code == 0
    assert not (tmp_path / "com.kestrel.tags.plist").exists()
