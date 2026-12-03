"""Higher-beta continuation (kestrel.studies.beta_continuation): beta from 90 days, the event
filter and spacing, abnormal returns, the verdicts and the beta answer on synthetic events."""

from __future__ import annotations

import itertools
import math
import random
from datetime import UTC, date, datetime, timedelta

import pytest

from kestrel.studies import beta_continuation as bc
from kestrel.studies.volatile_vwap import Day

D0 = date(2022, 1, 1)


def series(n: int, beta: float, seed: int = 1) -> tuple[dict[date, float], dict[date, float]]:
    rnd = random.Random(seed)
    btc, coin = {D0: 100.0}, {D0: 10.0}
    for k in range(1, n):
        r = rnd.gauss(0, 0.03)
        d = D0 + timedelta(days=k)
        btc[d] = btc[d - timedelta(days=1)] * math.exp(r)
        coin[d] = coin[d - timedelta(days=1)] * math.exp(beta * r)
    return coin, btc


def test_beta_reads_the_coin_against_btc_over_90_days() -> None:
    coin, btc = series(200, 2.0)
    got = bc.betas(coin, btc)
    assert D0 + timedelta(days=89) not in got  # 89 returns: not enough
    assert got[D0 + timedelta(days=150)] == pytest.approx(2.0)


def row(d: date, *, warn: bool = True, vwap: bool = True, macd: bool = True) -> Day:
    t = datetime(d.year, d.month, d.day, tzinfo=UTC)
    return Day("X", t, vwap, macd, {"daily": None, "4h": warn}, 0.0)


def test_events_need_the_warning_vwap_macd_and_a_week_apart() -> None:
    coin, btc = series(200, 1.5)
    beta = bc.betas(coin, btc)
    rows = [row(D0 + timedelta(days=k)) for k in range(100, 130)]
    rows[0] = row(D0 + timedelta(days=100), warn=False)
    rows[1] = row(D0 + timedelta(days=101), macd=False)
    got = bc.events(rows, coin, btc, beta)
    assert got[0].day == D0 + timedelta(days=102)
    assert all((b.day - a.day).days >= 7 for a, b in itertools.pairwise(got))
    e = got[0]
    later = e.day + timedelta(days=7)
    raw = math.log(coin[later] / coin[e.day])
    assert e.abnormal == pytest.approx(raw - e.beta * math.log(btc[later] / btc[e.day]))
    assert e.abnormal == pytest.approx(0.0, abs=1e-9)  # a pure-beta coin has no abnormal return
    assert len(bc.events(rows, coin, btc, beta, need_macd=False)) >= len(got)


def synthetic(edge: float, slope: float, n: int = 120, seed: int = 4) -> list[bc.Event]:
    rnd = random.Random(seed)
    out = []
    for k in range(n):
        d = D0 + timedelta(days=7 * k)
        for m in range(3):
            beta = 1.0 + m * 0.5
            ab = rnd.gauss(edge + slope * (beta - 1.5), 0.02)
            out.append(bc.Event(f"C{m}", d, beta, ab, ab + 0.01))
    return out


def test_a_real_edge_proceeds_and_the_beta_answer_follows_the_slope() -> None:
    strong = bc.run(synthetic(0.02, 0.02))
    assert (strong.test1, strong.test2, strong.test3) == (True, True, True)
    assert strong.verdict == "PROCEED"
    assert strong.beta_answer == "YES"
    flat = bc.run(synthetic(0.02, 0.0))
    assert flat.beta_answer == "NO"
    none = bc.run(synthetic(-0.01, 0.0))
    assert none.verdict == "KILL"
    assert bc.run(synthetic(0.02, 0.02, n=20)).verdict == "INSUFFICIENT"
    assert "Verdict: PROCEED" in bc.format_result(strong, 3, [])
