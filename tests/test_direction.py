"""The direction studies (kestrel.studies.direction): Sunday weeks and taker share, absorbed-
buying events against flat or down weeks, bottom-tenth funding runs against matched falls,
the verdicts on synthetic data, and the note gate."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import direction as dr

MONDAY = datetime(2017, 8, 7, tzinfo=UTC)


def daily(
    closes: list[float], share: list[float] | None = None, start: datetime = MONDAY
) -> pl.DataFrame:
    n = len(closes)
    s = share or [0.5] * n
    return pl.DataFrame({
        "open_time": [start + timedelta(days=k) for k in range(n)], "close": closes,
        "quote_volume": [100.0] * n, "taker_buy_quote_volume": [100.0 * x for x in s],
    })  # fmt: skip


def test_weeks_end_on_sunday_with_their_share_and_next_week() -> None:
    closes = [100.0 + k for k in range(30)]
    share = [0.5] * 7 + [0.9] * 7 + [0.5] * 16
    got = dr.weeks(daily(closes, share), "X")
    assert all(w.end.weekday() == 6 for w in got)
    second = got[0]  # bars 7-13; the first Sunday (bar 6) has no week before it
    assert second.share == pytest.approx(0.9)
    assert second.ret == pytest.approx(math.log(113 / 106))
    assert second.nxt == pytest.approx(math.log(120 / 113))


def week(end: date, ret: float, share: float, nxt: float) -> dr.Week:
    return dr.Week("X", end, ret, share, nxt)


def weeks_of(
    edge: float, n: int = 160, seed: int = 2, markets: int = 4
) -> dict[str, list[dr.Week]]:
    """Weekly rows from 2017-08: a fifth have a high share; high-share down weeks are followed
    by ``edge`` more than other down weeks."""
    rnd = random.Random(seed)
    found: dict[str, list[dr.Week]] = {}
    for m in range(markets):
        out = []
        for k in range(n):
            end = date(2017, 8, 6) + timedelta(weeks=k)
            high = rnd.random() < 0.2
            ret = rnd.gauss(0, 0.05)
            share = 0.6 if high else 0.5 + rnd.gauss(0, 0.01)
            nxt = rnd.gauss(0.0, 0.03) + (edge if high and ret <= 0 else 0.0)
            out.append(dr.Week(f"M{m}", end, ret, share, nxt))
        found[f"M{m}"] = out
    return found


def test_absorbed_buying_proceeds_on_a_real_edge_and_is_killed_without() -> None:
    strong = dr.absorbed(weeks_of(0.05))
    assert strong.test1
    assert strong.verdict == "PROCEED"
    assert "Verdict: PROCEED" in dr.format_absorbed(strong)
    assert dr.absorbed(weeks_of(0.0)).verdict == "KILL"
    assert dr.absorbed(weeks_of(0.05, markets=1)).verdict == "INSUFFICIENT"
    assert all(w.end <= dr.WEEK_LAST for w in strong.events)


def funding_frame(n: int) -> tuple[dict[date, float], pl.DataFrame]:
    start = date(2020, 1, 1)
    funding = {start + timedelta(days=k): 0.0001 + k * 1e-7 for k in range(n)}  # always rising
    closes = [100.0 * (1 + 0.0 * k) for k in range(n)]
    return funding, daily(closes, start=datetime(2020, 1, 1, tzinfo=UTC))


def test_a_bottom_tenth_run_counts_once_and_needs_180_days() -> None:
    funding, bars = funding_frame(400)
    days = sorted(funding)
    for k in (250, 251, 252, 300):  # a run of three, and another 48 days later
        funding[days[k]] = -0.01
    got = dr.funding_days(funding, bars)
    assert got[100].bottom is None  # under 180 days of history
    assert got[250].bottom is True
    result = dr.negative_funding(got, date(2021, 12, 31))
    assert [e.day.day for e in result.events] == [days[250], days[300]]


def test_matched_falls_decide_and_a_real_edge_proceeds() -> None:
    rnd = random.Random(9)
    start = date(2020, 1, 1)
    rows = []
    for k in range(2000):
        d = start + timedelta(days=k)
        event = k % 40 == 0 and k > 200
        ret3 = -0.05 + rnd.gauss(0, 0.01)
        next1 = rnd.gauss(0.0, 0.01) + (0.02 if event else 0.0)
        rows.append(dr.FundingDay(d, -0.01 if event else 0.0001, event if k > 180 else None,
                                  ret3, next1, next1))  # fmt: skip
    got = dr.negative_funding(rows, start + timedelta(days=2000))
    assert got.test1
    assert got.verdict == "PROCEED"
    flat = [
        dr.FundingDay(r.day, r.funding, r.bottom, r.ret3, rnd.gauss(0, 0.01), 0.0) for r in rows
    ]
    assert dr.negative_funding(flat, start + timedelta(days=2000)).verdict == "KILL"


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["direction-study", "absorbed-buying", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "does-absorbed-taker-buying-lead-the-next-week" in got.output


def test_each_week_pays_its_coins_cost_and_test_3_uses_the_events_mean() -> None:
    closes = [100.0 + k for k in range(60)]
    got = dr.weeks(daily(closes), "ALT", lambda volume: 0.01 if volume and volume < 1e3 else 0.002)
    later = [w for w in got if w.end > (MONDAY + timedelta(days=30)).date()]
    assert later
    assert all(w.cost == pytest.approx(0.01) for w in later)  # 100 a day: a thin coin
    assert dr.weeks(daily(closes), "BTCUSDT")[0].cost == dr.FIXED_COST
    r = dr.AbsorbedResult([dr.Week("A", date(2019, 1, 6), -0.01, 0.6, 0.005, 0.01)], [], None, [])
    assert r.hurdle == pytest.approx(math.log1p(0.01))
    assert not r.test3  # +0.5% doesn't pay a 1% round trip
    assert len(dr.V2_COINS) == 11
