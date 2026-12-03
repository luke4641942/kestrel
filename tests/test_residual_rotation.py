"""Residual momentum in G1's rule (kestrel.strategies.btc_rotation.ResidualRotation): the
score removes BTC's beta, BTC scores zero, everything else is G1's, and no lookahead."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import polars as pl
import pytest

from kestrel.strategies.btc_rotation import (
    HOLDOUT_8,
    BtcRegimeRotation,
    ResidualRotation,
)
from kestrel.strategy import make_portfolio_strategy, spec_for
from tests.backtest.test_portfolio import panel

MONDAY = datetime(2023, 1, 2, tzinfo=UTC)
DAYS = 560
NEWS = 400


def market() -> pl.DataFrame:
    """BTC rising; ETH is twice BTC's daily moves with noise of its own and nothing else (the
    highest raw return); SOL is half of BTC's moves with the same noise, plus a drift of its
    own from day ``NEWS`` (coin-specific news the market is slow to price)."""
    rnd = random.Random(5)
    btc_r = [0.004 + rnd.gauss(0, 0.03) for _ in range(DAYS)]
    eth_e = [rnd.gauss(0, 0.01) for _ in range(DAYS)]
    sol_e = [rnd.gauss(0, 0.01) + (0.004 if k >= NEWS else 0.0) for k in range(DAYS)]

    def path(rets: list[float]) -> list[float | None]:
        price, out = 100.0, []
        for r in rets:
            price *= math.exp(r)
            out.append(price)
        return out

    return panel(
        {
            "BTCUSDT": path(btc_r),
            "ETHUSDT": path([2 * b + e for b, e in zip(btc_r, eth_e, strict=True)]),
            "SOLUSDT": path([0.5 * b + e for b, e in zip(btc_r, sol_e, strict=True)]),
        },
        start=MONDAY,
    )


def held(strategy: BtcRegimeRotation, frame: pl.DataFrame) -> pl.Series:
    out = strategy.target_weights(frame).filter(pl.col("symbol").is_not_null())
    # The weeks after a full lookback of the news, before a year's alpha absorbs it.
    window = (pl.col("open_time") > MONDAY + timedelta(days=NEWS + 60)) & (
        pl.col("open_time") < MONDAY + timedelta(days=NEWS + 130)
    )
    return out.filter(window)["symbol"]


def test_residual_ranking_prefers_a_coins_own_strength_to_leverage_on_btc() -> None:
    frame = market()
    raw = held(BtcRegimeRotation(top_n=1), frame)
    residual = held(ResidualRotation(top_n=1), frame)
    assert raw.len() > 0
    assert residual.len() > 0
    assert (raw == "ETHUSDT").mean() > 0.5  # plain G1 takes the leveraged coin
    assert (residual == "SOLUSDT").mean() > 0.8  # residual momentum takes its own drift


def test_btc_scores_zero_and_own_news_outscores_leverage() -> None:
    scored = ResidualRotation()._score(market().sort("open_time"))
    late = scored.filter(pl.col("open_time") > MONDAY + timedelta(days=NEWS + 60))
    assert (late.filter(pl.col("symbol") == "BTCUSDT")["_r"] == 0.0).all()
    lever = late.filter(pl.col("symbol") == "ETHUSDT")["_r"].abs().median()
    own = late.filter(pl.col("symbol") == "SOLUSDT")["_r"].median()
    assert isinstance(lever, float)
    assert isinstance(own, float)
    assert own > 2 * lever  # leverage alone is noise around zero (standardised: about +-9)


def test_no_score_before_a_full_beta_window() -> None:
    scored = ResidualRotation()._score(market().sort("open_time"))
    early = scored.filter(
        (pl.col("symbol") == "SOLUSDT") & (pl.col("open_time") < MONDAY + timedelta(days=364))
    )
    assert early["_r"].is_null().all()


def test_no_lookahead_on_a_truncated_history() -> None:
    frame = market()
    cut = MONDAY + timedelta(days=510)
    full = ResidualRotation().target_weights(frame).filter(pl.col("open_time") <= cut)
    short = ResidualRotation().target_weights(frame.filter(pl.col("open_time") <= cut))
    assert full.equals(short)


@pytest.mark.parametrize("key", ["residual-rotation-8", "residual-rotation-h8", "btc-rotation-h8"])
def test_registered_with_its_coins_and_warm_up(key: str) -> None:
    spec = spec_for(key)
    assert spec.universe
    assert spec.warmup({p.name: p.default for p in spec.params}) >= 366
    assert make_portfolio_strategy(key, {}) is not None
    if key.endswith("h8"):
        assert spec.assets == HOLDOUT_8
    assert len(HOLDOUT_8) == 8
