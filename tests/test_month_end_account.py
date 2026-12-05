"""The month-end fix flow as an account (note trading-the-month-end-hedge-flow-into-the-4pm)."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.backtest.fx_runs import compute_fx_metrics
from kestrel.cli import app
from kestrel.studies import month_end_account as mea
from kestrel.studies import month_end_fix as mef
from tests.test_month_end_fix import synthetic


def test_one_month_pays_the_spread_in_usd_and_books_aud() -> None:
    data = synthetic(0.05)
    acct = mea.simulate(data)
    first = mef.months()[0]
    hour = mef.fix_hour(mef.last_weekday(first))
    aud = data.hours["AUDUSD"][hour]
    month = [t for t in acct.trades if t.at == hour]
    assert month, "the synthetic market trades in its first month"
    t = month[0]
    assert t.notional == pytest.approx(mea.SIZE * mea.CASH)
    bar = data.hours[mef.PAIRS[t.currency][0]][hour]
    net = mef.trade_net(bar, mef.PAIRS[t.currency][1], t.buy)
    assert t.pnl == pytest.approx(t.notional * aud.open_mid * math.expm1(net) / aud.close_mid)
    assert t.spread > 0
    row = acct.result.equity.row(0, named=True)
    assert row["equity"] == pytest.approx(mea.CASH + sum(x.pnl for x in month))
    assert row["gross"] == pytest.approx(mea.SIZE * len(month))
    assert row["gross"] <= 3.0


def test_the_account_marks_every_month_and_fills_twice_a_trade() -> None:
    acct = mea.simulate(synthetic(0.05))
    assert acct.result.equity.height == len(mef.months())
    assert len(acct.result.fills) == 2 * len(acct.trades)
    assert acct.result.financing == 0
    assert acct.result.equity["close_time"][-1].date() < date(2023, 1, 1)


def test_the_control_always_sells_usd_in_the_same_trades() -> None:
    data = synthetic(0.05)
    acct, ctrl = mea.simulate(data), mea.simulate(data, control=True)
    assert all(t.buy for t in ctrl.trades)
    assert [(t.at, t.currency) for t in ctrl.trades] == [(t.at, t.currency) for t in acct.trades]


def test_a_real_flow_beats_its_control_and_passes_the_scorecard() -> None:
    data = synthetic(0.05)
    acct, ctrl = mea.simulate(data), mea.simulate(data, control=True)
    m, cm = compute_fx_metrics(acct.result), compute_fx_metrics(ctrl.result)
    checks = mea.scorecard(m, cm, 0.99, acct.by_currency(), len(acct.trades))
    assert [c.passed for c in checks] == [True] * 7
    assert mea.neighbour_passes(m, cm)
    none = mea.simulate(synthetic(0.0))
    nm = compute_fx_metrics(none.result)
    failed = mea.scorecard(nm, cm, 0.2, none.by_currency(), len(none.trades))
    assert not all(c.passed for c in failed)


def test_the_scorecard_needs_breadth_and_luck() -> None:
    data = synthetic(0.05)
    acct, ctrl = mea.simulate(data), mea.simulate(data, control=True)
    m, cm = compute_fx_metrics(acct.result), compute_fx_metrics(ctrl.result)
    narrow = dict.fromkeys(mef.CURRENCIES, -1.0) | {"EUR": 5.0, "JPY": 5.0}
    checks = {c.name[:2]: c.passed for c in mea.scorecard(m, cm, None, narrow, 600)}
    assert not checks["2."]
    assert not checks["6."]
    worse = mea.scorecard(replace(m, max_drawdown=-0.6), cm, 0.99, acct.by_currency(), 600)
    assert not worse[5].passed


def test_the_account_run_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app,
        ["fx-study", "month-end-fix-account", "--research-dir", str(tmp_path / "r"),
         "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "trading-the-month-end-hedge-flow-into-the-4pm" in got.output
