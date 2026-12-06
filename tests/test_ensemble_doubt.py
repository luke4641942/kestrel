"""The ensemble doubt study (note does-a-network-ensemble-s-doubt-flag-trend-vol)."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import ensemble_doubt as ed


def walk(n: int, seed: int = 1, start: date = date(2018, 1, 1)) -> dict[date, ed.Day]:
    rnd = random.Random(seed)
    price, out = 100.0, {}
    for i in range(n):
        o = price
        price *= math.exp(rnd.gauss(0, 0.03))
        d = start + timedelta(days=i)
        out[d] = ed.Day(d, o, price)
    return out


def test_a_member_learns_and_its_seed_fixes_it() -> None:
    rng = np.random.default_rng(3)
    x = rng.normal(size=(400, 4))
    y = np.tanh(x[:, 0]) - 0.5 * x[:, 1]
    net = ed.Net(4, 0)
    before = net.loss(x, y)
    net.fit(x, y)
    assert net.loss(x, y) < 0.2 * before
    again = ed.Net(4, 0)
    again.fit(x, y)
    assert np.allclose(net.predict(x), again.predict(x))
    other = ed.Net(4, 1)
    other.fit(x, y)
    assert not np.allclose(net.predict(x[:5]), other.predict(x[:5]))


def test_inputs_and_the_week_read_the_right_bars() -> None:
    days = walk(200)
    t = date(2018, 5, 1)
    f = ed.features(days, t)
    assert f is not None
    assert f[0] == pytest.approx(math.log(days[t].close / days[t - timedelta(days=7)].close))
    assert f[2] == pytest.approx(math.log(days[t].close / days[t - timedelta(days=90)].close))
    w = ed.week(days, t)
    assert w == pytest.approx(
        math.log(days[t + timedelta(days=8)].open / days[t + timedelta(days=1)].open)
    )
    gap = dict(days)
    del gap[t - timedelta(days=12)]
    assert ed.features(gap, t) is None  # a missing bar is not filled in


def test_forecasts_never_read_ahead() -> None:
    """Forecasts up to a day are the same on the full history and on one cut at that day."""
    days = walk(1000)
    holds = dict.fromkeys(days, True)
    full = ed.forecasts("X", days, holds, members=2)
    cut_at = date(2020, 6, 20)
    cut = {d: v for d, v in days.items() if d <= cut_at}
    short = ed.forecasts("X", cut, holds, members=2)
    assert short
    a = {f.day: (f.doubt, f.mean) for f in full if f.day <= cut_at}
    b = {f.day: (f.doubt, f.mean) for f in short}
    assert a.keys() == b.keys()
    for d in a:
        assert a[d] == pytest.approx(b[d])
    first = min(f.day for f in full)
    assert first >= min(days) + timedelta(days=ed.WINDOW + max(ed.LAGS))
    assert first.day == 1  # the first forecast is a refit's first day


def test_ranks_use_only_earlier_days() -> None:
    fs = [ed.Forecast("X", date(2020, 1, 1) + timedelta(days=i), float(i), 0.0, float(-i),
                      0.0, True) for i in range(200)]  # fmt: skip
    r = ed.ranked(fs)
    assert len(r) == 200 - ed.MIN_RANKED
    assert all(f.doubt_rank == 1.0 for f in r)  # each beats every earlier one
    assert all(f.vol_rank == 0.0 for f in r)


def synthetic(effect: float, seed: int = 0) -> dict[str, list[ed.Forecast]]:
    """Three coins of days with random doubt; high doubt lowers the week by ``effect``."""
    rnd = random.Random(seed)
    out: dict[str, list[ed.Forecast]] = {}
    for coin in ed.COINS:
        fs = []
        for i in range(1500):
            doubt, vol = rnd.random(), rnd.random()
            base = rnd.gauss(0, 0.02)
            fs.append(ed.Forecast(coin, date(2019, 1, 1) + timedelta(days=i), doubt, 0.0, vol,
                                  base - effect * (doubt > 0.67), True))  # fmt: skip
        out[coin] = fs
    return out


def test_a_real_effect_passes_and_none_fails() -> None:
    r = ed.study(synthetic(0.02))
    assert r.verdict == "PROCEED", r.tests
    assert r.gap == pytest.approx(-0.02, abs=0.004)
    none = ed.study(synthetic(0.0))
    assert none.verdict == "KILL"


def test_only_days_the_rule_holds_count() -> None:
    per = synthetic(0.02)
    per = {c: [ed.Forecast(f.coin, f.day, f.doubt, f.mean, f.vol, f.outcome,
                           f.doubt <= 0.67) for f in fs] for c, fs in per.items()}  # fmt: skip
    r = ed.study(per)
    assert all(f.holds for f in r.sample)
    assert len(r.sample) < len(r.every)


def test_clustered_ols_gives_the_ols_coefficients() -> None:
    rng = np.random.default_rng(0)
    x = np.column_stack([np.ones(300), rng.normal(size=300)])
    y = 0.5 + 2.0 * x[:, 1] + rng.normal(size=300)
    beta, t = ed.clustered_ols(x, y, [i // 10 for i in range(300)])
    assert np.allclose(beta, np.linalg.lstsq(x, y, rcond=None)[0])
    assert t[1] > 10


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["doubt-study", "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)]
    )
    assert got.exit_code == 1
    assert "does-a-network-ensemble-s-doubt-flag-trend-vol" in got.output
