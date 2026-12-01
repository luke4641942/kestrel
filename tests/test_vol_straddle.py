"""The volatile-regime straddle study (note do-straddles-pay-in-the-volatile-regime): option
pricing, fees and payoff, the Sundays scored, the verdicts on synthetic straddles, and the note
gate."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path
from statistics import NormalDist

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import vol_straddle as vs


def test_the_call_is_black_scholes_at_the_money_with_no_rate() -> None:
    s, v, t = 100.0, 0.5, 7 / 365
    d1 = v * math.sqrt(t) / 2
    expected = s * NormalDist().cdf(d1) - s * NormalDist().cdf(-d1)
    assert vs.call_price(s, v, t) == pytest.approx(expected)
    assert vs.call_price(s, v, t) == pytest.approx(0.4 * s * v * math.sqrt(t), rel=0.01)


def test_return_on_premium_pays_the_move_less_premium_and_fees() -> None:
    leg = vs.call_price(100.0, 0.6, 7 / 365)
    premium = 2 * leg
    entry = 2 * min(0.0003 * 100, 0.125 * leg)
    flat = vs.straddle_return(100.0, 100.0, 0.6)
    assert flat == pytest.approx((0 - premium - entry) / premium)
    up = vs.straddle_return(100.0, 120.0, 0.6)
    delivery = min(0.00015 * 120, 0.125 * 20)
    assert up == pytest.approx((20 - premium - entry - delivery) / premium)
    assert vs.straddle_return(100.0, 80.0, 0.6) == pytest.approx(
        (20 - premium - entry - min(0.00015 * 80, 0.125 * 20)) / premium
    )


def test_fees_are_capped_at_an_eighth_of_a_cheap_option() -> None:
    leg = vs.call_price(100.0, 0.01, 7 / 365)  # a nearly worthless option
    got = vs.straddle_return(100.0, 100.0, 0.01)
    assert got == pytest.approx((0 - 2 * leg - 2 * 0.125 * leg) / (2 * leg))


SUNDAY = date(2023, 1, 1)


def test_only_sundays_with_8_closes_a_dvol_and_a_state_are_scored() -> None:
    assert SUNDAY.weekday() == 6
    closes = {vs.FIRST + timedelta(days=k): 100.0 * (1.01**k) for k in range(1000)}
    days = sorted(closes)
    dvol = dict.fromkeys(days, 60.0)
    state = dict.fromkeys(days, False)
    state[SUNDAY] = True
    del dvol[SUNDAY + timedelta(days=7)]  # the next Sunday has no DVOL
    del closes[SUNDAY + timedelta(days=17)]  # breaks the week from SUNDAY + 14
    got = vs.straddles("BTCUSDT", closes, dvol, state, {SUNDAY: True})
    sundays = {s.day for s in got}
    assert all(d.weekday() == 6 for d in sundays)
    assert SUNDAY in sundays
    assert SUNDAY + timedelta(days=7) not in sundays
    assert SUNDAY + timedelta(days=14) not in sundays
    row = next(s for s in got if s.day == SUNDAY)
    assert row.volatile
    assert row.volatile_4h is True
    assert row.realised == pytest.approx(0.0, abs=1e-9)  # a steady 1% a day: no variance
    expiry = closes[SUNDAY + timedelta(days=7)]
    assert row.ret == pytest.approx(vs.straddle_return(closes[SUNDAY], expiry, 0.61))


def rows(edge: float, sundays: int, seed: int = 2) -> list[vs.Straddle]:
    rnd = random.Random(seed)
    out = []
    for k in range(sundays * 4):
        day = SUNDAY + timedelta(days=7 * k)
        volatile = k % 4 == 0
        ret = rnd.gauss(0.6 if volatile and edge else -0.1, 0.4)
        out.append(vs.Straddle("BTCUSDT", day, volatile, None, 60.0, 0.6, ret, ret, ret))
    return out


def test_paying_signal_straddles_proceed_none_are_killed_few_are_insufficient() -> None:
    strong = vs.run(rows(1.0, 40))
    assert (strong.test1, strong.test2, strong.test3) == (True, True, True)
    assert strong.verdict == "PROCEED"
    assert "Verdict: PROCEED" in vs.format_result(strong)
    assert vs.run(rows(0.0, 40)).verdict == "KILL"
    assert vs.run(rows(1.0, 20)).verdict == "INSUFFICIENT"


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["option-study", "vol-straddle", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-straddles-pay-in-the-volatile-regime" in got.output
