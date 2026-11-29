"""The calmest of the large coins (low-vol-3, note do-the-calmest-large-coins-beat-the-rest):
on hand-built daily panels only. Research strategies are never run on market data before
their note is frozen."""

from __future__ import annotations

import math
import random
from datetime import timedelta
from decimal import Decimal

import polars as pl

from kestrel.backtest.portfolio import run_portfolio, validated_decisions
from kestrel.data.schema import Interval
from kestrel.strategies.low_vol import COPIES, LowVolBasket
from kestrel.strategy import STRATEGIES, make_portfolio_strategy
from tests.backtest.helpers import config
from tests.backtest.test_portfolio import panel


def wobbly(sigma: float, n: int, seed: int) -> list[float | None]:
    rnd, price, out = random.Random(seed), 100.0, []
    for _ in range(n):
        price *= math.exp(rnd.gauss(0, sigma))
        out.append(price)
    return out


def coins(n: int = 300) -> pl.DataFrame:
    """Six coins whose daily volatility rises from 1% (C0) to 6% (C5)."""
    return panel({f"C{k}USDT": wobbly(0.01 * (k + 1), n, k) for k in range(6)})


def strategy() -> LowVolBasket:
    return LowVolBasket(hold_n=3, basket_n=6, vol_days=60, min_history_days=90)


def test_the_three_calmest_are_held_equally_at_month_ends() -> None:
    d = validated_decisions(strategy(), coins())
    assert d["open_time"].n_unique() >= 6
    assert all((t + timedelta(days=1)).day == 1 for t in d["open_time"])  # month-ends only
    latest = d.filter(pl.col("open_time") == d["open_time"].max())
    assert sorted(latest["symbol"]) == ["C0USDT", "C1USDT", "C2USDT"]
    assert latest["weight"].to_list() == [1 / 3] * 3


def test_wrapped_and_staked_copies_are_never_ranked() -> None:
    p = pl.concat([coins(), panel({"WBTCUSDT": wobbly(0.001, 300, 9)})])
    d = validated_decisions(strategy(), p.sort("symbol", "open_time"))
    assert "WBTCUSDT" not in d["symbol"].to_list()
    assert {"WBTCUSDT", "WBETHUSDT", "BETHUSDT", "BNSOLUSDT"} == COPIES


def test_a_month_end_before_the_history_fills_holds_cash() -> None:
    d = validated_decisions(strategy(), coins(n=80))  # under 90 days: nothing eligible
    assert d.height >= 1
    assert d["symbol"].null_count() == d.height


def test_the_choice_never_reads_later_bars() -> None:
    full = coins()
    cut = full["open_time"].sort()[200]
    early = validated_decisions(strategy(), full.filter(pl.col("open_time") <= cut))
    late = validated_decisions(strategy(), full).filter(pl.col("open_time") <= cut)
    assert early.equals(late)


def test_it_trades_through_the_portfolio_engine_and_is_registered() -> None:
    result = run_portfolio(
        make_portfolio_strategy("low-vol-3", {"basket_n": 6, "min_history_days": 90}),
        coins(), Interval.D1, config(), Decimal(10_000),
    )  # fmt: skip
    assert result.fills
    spec = STRATEGIES["low-vol-3"]
    assert (spec.kind, spec.universe) == ("research", True)
    assert spec.warmup is not None
    assert spec.warmup({"min_history_days": 180, "vol_days": 60}) == 180
