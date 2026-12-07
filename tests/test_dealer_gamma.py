"""The dealer-gamma study (kestrel.studies.dealer_gamma) and its data (kestrel.data.gex)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import httpx
import polars as pl
import pytest

from kestrel.backtest.intraday import NEW_YORK
from kestrel.data import gex as gex_data
from kestrel.data import nyse
from kestrel.research import SECTIONS, ResearchStore
from kestrel.studies import dealer_gamma as dg
from kestrel.validation.deflated import every_pool
from kestrel.validation.log import ValidationLog


def csv(rows: list[tuple[date, float]]) -> str:
    return "date,price,dix,gex\n" + "".join(f"{d},100,0.4,{g}\n" for d, g in rows)


def trading_days(first: date, last: date) -> list[date]:
    out, d = [], first
    while d <= last:
        if nyse.is_open(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def trades(days_r: list[tuple[date, float]]) -> pl.DataFrame:
    entry = [datetime.combine(d, time(10, 0), NEW_YORK).astimezone(UTC) for d, _ in days_r]
    return pl.DataFrame({"entry_time": entry, "exit_time": [t + timedelta(hours=2) for t in entry],
                         "r": [r for _, r in days_r]})  # fmt: skip


def test_the_file_is_parsed_strictly_and_stored_once(tmp_path: Path) -> None:
    text = csv([(date(2011, 5, 2), -1e9), (date(2011, 5, 3), 2e9)])
    frame = gex_data.parse(text)
    assert frame["gex"].to_list() == [-1e9, 2e9]
    with pytest.raises(gex_data.GexError, match="header"):
        gex_data.parse("date,price,gex\n")
    with pytest.raises(gex_data.GexError, match="duplicate"):
        gex_data.parse(csv([(date(2011, 5, 2), 1.0), (date(2011, 5, 2), 2.0)]))
    with pytest.raises(gex_data.GexError, match="order"):
        gex_data.parse(csv([(date(2011, 5, 3), 1.0), (date(2011, 5, 2), 2.0)]))
    meta = gex_data.save(text.replace("\n", "\r\n").encode(), tmp_path)  # CRLF, as served
    assert (meta["rows"], meta["first"], meta["last"]) == (2, "2011-05-02", "2011-05-03")
    with pytest.raises(gex_data.GexError, match="exists"):
        gex_data.save(text.encode(), tmp_path)
    loaded, again = gex_data.load(tmp_path)
    assert loaded.equals(frame)
    assert again["sha256"] == meta["sha256"]
    (gex_data.folder(tmp_path) / "DIX.csv").write_bytes(text.encode() + b"2011-05-04,1,1,1\n")
    with pytest.raises(gex_data.GexError, match="changed"):
        gex_data.load(tmp_path)


def test_fetch_reads_the_public_file() -> None:
    body = csv([(date(2011, 5, 2), 1.0)])
    http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=body)))
    assert gex_data.fetch(http) == body.encode()


def test_a_trade_uses_the_previous_trading_days_gamma() -> None:
    friday, monday = date(2012, 3, 2), date(2012, 3, 5)
    gex = gex_data.parse(csv([(friday, -5.0), (monday, 7.0)]))
    lab = dg.label(trades([(monday, 1.0), (date(2012, 3, 6), 2.0), (date(2012, 3, 7), 3.0)]), gex)
    # Monday's trade reads Friday's gex (-5), Tuesday's reads Monday's (7); Wednesday's
    # previous day (Tuesday) has no gex: left out, counted.
    assert lab.trades["gex"].to_list() == [-5.0, 7.0]
    assert lab.left_out == 1
    assert dg.previous_trading_day(date(2012, 1, 17)) == date(2012, 1, 13)  # MLK Day


def test_the_split_by_hand() -> None:
    days = trading_days(date(2012, 1, 3), date(2012, 12, 31))
    gex = gex_data.parse(csv([(d, -1.0 if k % 2 else 1.0) for k, d in enumerate(days)]))
    by_day = dict(zip(gex["date"], gex["gex"], strict=True))
    rows = [(d, 1.0 if by_day[dg.previous_trading_day(d)] < 0 else -0.5) for d in days[1:]]
    s = dg.split("NAS100_USD", dg.label(trades(rows), gex), by_rank=False)
    assert s.low_mean == pytest.approx(1.0)
    assert s.high_mean == pytest.approx(-0.5)
    assert s.diff == pytest.approx(1.5)
    assert s.ci[0] == pytest.approx(1.5)  # no spread within either group
    assert s.low_pf == math.inf
    assert dg.verdict(s) == "SUPPORTED"
    assert (
        dg.verdict(dg.split("X", dg.label(trades([(d, -r) for d, r in rows]), gex), False))
        == "REFUTED"
    )


def test_ranks_use_only_earlier_days() -> None:
    days = trading_days(date(2011, 1, 3), date(2012, 6, 29))
    gex = gex_data.parse(csv([(d, float(k)) for k, d in enumerate(days)]))
    r = dg.ranks(gex)
    assert days[dg.RANK_DAYS - 1] not in r
    assert r[days[dg.RANK_DAYS]] == 1.0  # rising: above all 252 before it
    gex2 = gex_data.parse(csv([(d, float(-k)) for k, d in enumerate(days)]))
    assert dg.ranks(gex2)[days[-1]] == 0.0


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ResearchStore, Path]:
    store = ResearchStore(tmp_path / "research")
    slug = store.create("Dealer gamma and the Nasdaq intraday rule").slug
    assert slug == dg.NOTE
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), dg.KEY)
    store.freeze(slug, 1)
    data = tmp_path / "data"
    days = trading_days(date(2011, 4, 1), date(2013, 6, 28))
    gex_data.save(
        csv([(d, -1.0 if k % 3 == 0 else 1.0) for k, d in enumerate(days)]).encode(), data
    )
    root = data / "indices" / "runs"
    for k, run_id in enumerate(dg.RUNS.values()):
        (root / run_id).mkdir(parents=True)
        rows = [(d, ((j * 7 + k) % 5 - 1.5) / 2) for j, d in enumerate(days[40:])]
        trades(rows).write_parquet(root / run_id / "trades.parquet")
    monkeypatch.setattr(dg, "LAST", date(2013, 6, 28))
    return store, data


def test_the_study_saves_four_looks_in_the_index_pool_once(
    world: tuple[ResearchStore, Path],
) -> None:
    store, data = world
    splits, report = dg.run_study(store, data)
    assert [s.instrument for s in splits] == list(dg.RUNS)
    assert "Verdict (NAS100):" in report
    assert "gex below 0" in report
    studies = ValidationLog(data).studies()
    assert len(studies) == 4
    assert {s["market"] for s in studies} == {"indices"}
    pools = every_pool([], studies)
    assert pools["indices"].count == 4
    assert pools["main"].count == 0
    with pytest.raises(ValueError, match="same trials"):
        dg.run_study(store, data)


def test_too_few_negative_days_switch_to_the_rank(
    world: tuple[ResearchStore, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, data = world
    monkeypatch.setattr(dg, "MIN_LOW", 10_000)
    _, report = dg.run_study(store, data)
    assert "bottom third of the 252-day rank" in report
