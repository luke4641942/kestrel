"""The perp-listing short on the holdout year (kestrel.studies.listing_revival): the archive
listing, perp-to-spot names, the pooled score split back into its two sets, the tests, and
the note's gates."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data.binance_vision import Month
from kestrel.data.universe import ArchiveListing
from kestrel.studies import listing_revival as lr
from kestrel.studies import shorting as sh


def listing() -> ArchiveListing:
    pre = lr.FUNDING_PREFIX

    def handler(request: httpx.Request) -> httpx.Response:
        prefix = request.url.params["prefix"]
        if prefix == pre:
            body = "".join(f"<Prefix>{pre}{s}/</Prefix>" for s in ("AUSDT", "1000BUSDT", "CUSDC"))
        else:
            sym = prefix[len(pre) : -1]
            body = "".join(
                f"<Key>{prefix}{sym}-fundingRate-{m}.zip</Key><Key>{prefix}{sym}-fundingRate-{m}.zip.CHECKSUM</Key>"
                for m in ("2025-12", "2026-01")
            )
        return httpx.Response(200, text=f"<r><IsTruncated>false</IsTruncated>{body}</r>")

    return ArchiveListing(httpx.Client(transport=httpx.MockTransport(handler)))


def test_the_archive_lists_usdt_perps_and_their_months() -> None:
    with listing() as archive:
        assert lr.funding_symbols(archive) == ["1000BUSDT", "AUSDT"]
        assert lr.funding_months(archive, "AUSDT") == [Month(2025, 12), Month(2026, 1)]


def test_a_perp_maps_to_its_spot_pair() -> None:
    spot = {"PEPEUSDT", "AUSDT", "BABYDOGEUSDT"}
    assert lr.spot_of("AUSDT", spot) == "AUSDT"
    assert lr.spot_of("1000PEPEUSDT", spot) == "PEPEUSDT"
    assert lr.spot_of("1MBABYDOGEUSDT", spot) == "BABYDOGEUSDT"
    assert lr.spot_of("1000XUSDT", spot) is None
    assert lr.spot_of("1INCHUSDT", {"INCHUSDT"}) is None  # a name that starts with a digit


def grid(n: int = 160) -> tuple[sh.Grid, list[date]]:
    days = [date(2025, 6, 1) + timedelta(days=i) for i in range(n)]
    opens = np.full((n, 3), 100.0)
    g = sh.Grid(
        days, ["AUSDT", "BTCUSDT", "CUSDT"], opens, opens.copy(), opens.copy(),
        np.full((n, 3), 1e-4), np.zeros((n, 3)), np.full((n, 3), 1e9),
        np.tile(np.arange(1, n + 1, dtype=float)[:, None], (1, 3)), np.ones((n, 3), dtype=bool),
    )  # fmt: skip
    return g, days


def test_the_score_splits_the_pooled_trades_into_old_and_new() -> None:
    g, days = grid()
    g.open[11:42, 0] = np.linspace(100, 90, 31)  # A (old) falls: the short earns
    g.open[42:, 0] = 90
    g.open[101:132, 2] = np.linspace(100, 110, 31)  # C (new) rises: the short loses
    g.open[132:, 2] = 110
    r, _ = lr.score(g, [("AUSDT", days[10])], [("CUSDT", days[100])], 0.0, np.zeros(len(days) - 1))
    assert len(r.old_trades) == 1
    assert len(r.new_trades) == 1
    assert r.old_trades[0] > 0
    assert r.new_trades[0] < 0
    assert not r.tests["the new events' mean trade > 0"]
    assert r.verdict == "INSUFFICIENT"  # 1 new event, under 10
    assert "new events" in lr.format_revival(r)


def test_ten_new_events_make_a_verdict() -> None:
    g, days = grid()
    new = [("CUSDT", days[100])] * 10
    r, _ = lr.score(g, [], new, 0.0, np.zeros(len(days) - 1))
    assert not r.insufficient
    assert r.verdict == "DROP"


@pytest.mark.parametrize("args", [["short-study", "perp-listing-2"]])
def test_the_run_needs_its_frozen_note(tmp_path: Path, args: list[str]) -> None:
    got = CliRunner().invoke(
        app, [*args, "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)]
    )
    assert got.exit_code == 1
    assert lr.NOTE in got.output


def test_the_run_reads_the_holdout_once(tmp_path: Path) -> None:
    from kestrel.research import SECTIONS, ResearchStore

    store = ResearchStore(tmp_path / "r")
    assert store.create("The perp-listing short on the holdout year").slug == lr.NOTE
    store.edit(lr.NOTE, 1, dict.fromkeys(SECTIONS, "x"), lr.IMPLEMENTATION)
    store.freeze(lr.NOTE, 1)
    used = tmp_path / "d" / "holdout" / f"{lr.NOTE}.json"
    used.parent.mkdir(parents=True)
    used.write_text("{}")
    got = CliRunner().invoke(
        app, ["short-study", "perp-listing-2", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path / "d")],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "used once" in got.output
