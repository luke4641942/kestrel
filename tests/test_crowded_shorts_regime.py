"""The crowded-shorts regime split (note do-crowded-shorts-squeeze-when-the-market-trends):
BTC's filter, the split's tests on synthetic events, the 3+ dates split, the down tail, and
the note gate."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import crowded_shorts as cs
from kestrel.studies import crowded_shorts_regime as csr

START = date(2022, 1, 1)


def at(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def test_btc_filter_reads_the_last_50_closes_and_skips_gaps() -> None:
    up = [(at(START + timedelta(days=k)), 100.0 + k) for k in range(60)]
    got = csr.btc_filter(up)
    assert START + timedelta(days=48) not in got  # 49 closes known
    assert got[START + timedelta(days=49)]
    down = [(at(START + timedelta(days=k)), 200.0 - k) for k in range(60)]
    assert not csr.btc_filter(down)[START + timedelta(days=59)]
    gap = [row for k, row in enumerate(up) if k != 30]
    assert START + timedelta(days=60 - 1) not in csr.btc_filter(gap)  # window spans the gap
    assert START + timedelta(days=30 + 50) not in csr.btc_filter(gap)  # past the data


def event(d: date, net: float, control_net: float, rnd: random.Random) -> cs.Event:
    e = cs.CoinDay("E", d, True, True, -0.1, net, rnd.random() < 0.2, False, 1e6, False)
    cs_ = tuple(
        cs.CoinDay(f"C{k}", d, False, False, -0.1, control_net, False, False, 1e6, False)
        for k in range(5)
    )
    return cs.Event(e, cs_)


def events(
    on_edge: float, dates: int = 80, seed: int = 4
) -> tuple[list[cs.Event], dict[date, bool]]:
    """One event a date; even dates have BTC's filter on, odd off. On-dates earn ``on_edge``
    over their controls; off-dates lose 2%."""
    rnd = random.Random(seed)
    out, btc = [], {}
    for k in range(dates):
        d = START + timedelta(days=k)
        on = k % 2 == 0
        btc[d] = on
        edge = on_edge if on else -0.02
        out.append(event(d, rnd.gauss(0.01 + edge, 0.04), 0.01, rnd))
    return out, btc


def test_an_edge_when_btc_trends_up_proceeds_and_none_is_killed() -> None:
    evs, btc = events(0.05)
    got = csr.run(evs, btc)
    assert (got.on.test1, got.on.test2, got.on.test3, got.test4) == (True, True, True, True)
    assert got.verdict == "PROCEED"
    assert got.unknown == 0
    assert "Verdict: PROCEED" in csr.format_result(got)
    evs, btc = events(-0.02)
    assert csr.run(evs, btc).verdict == "KILL"
    evs, btc = events(0.05, dates=40)  # 20 filter-on dates
    assert csr.run(evs, btc).verdict == "INSUFFICIENT"


def test_events_on_unknown_days_stay_out_of_split_a() -> None:
    evs, btc = events(0.05)
    del btc[evs[0].day.day]
    got = csr.run(evs, btc)
    assert got.unknown == 1
    assert got.on.events + got.off.events == len(evs) - 1


def test_split_b_counts_dates_with_3_or_more_events() -> None:
    rnd = random.Random(1)
    evs = [event(START, 0.1, 0.0, rnd) for _ in range(3)]
    evs += [event(START + timedelta(days=1), 0.0, 0.0, rnd) for _ in range(2)]
    got = csr.run(evs, {START: True, START + timedelta(days=1): True})
    assert (got.many.events, got.many.dates) == (3, 1)
    assert (got.few.events, got.few.dates) == (2, 1)
    assert got.both.events == 3
    assert got.many.verdict == "INSUFFICIENT"
    assert got.many.excess == pytest.approx(0.1)


def test_the_down_tail_reads_the_lows_and_is_unknown_without_them() -> None:
    n = 80
    funding = {START + timedelta(days=k): -0.001 for k in range(n)}
    oi = {START + timedelta(days=k): 100.0 for k in range(n)}
    oi[START + timedelta(days=40)] = 120.0
    rows = []
    for k in range(n - 1):
        low = 65.0 if k == 44 else 99.0
        rows.append(cs.Bar(at(START + timedelta(days=k)), 100.0, 101.0, 100.0, 2e6, 0.0, low))
    got, _ = cs.coin_days("X", rows, funding, oi, 0.0, at(date(2025, 11, 1)))
    hit = next(d for d in got if d.event)
    assert hit.crash
    bare = [cs.Bar(b.open_time, b.open, b.high, b.close, b.quote_volume, 0.0) for b in rows]
    got, _ = cs.coin_days("X", bare, funding, oi, 0.0, at(date(2025, 11, 1)))
    assert next(d for d in got if d.event).crash is None


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["event-study", "crowded-shorts-regime", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-crowded-shorts-squeeze-when-the-market-trends" in got.output
