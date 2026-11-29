"""The calmest of the large coins (research; note do-the-calmest-large-coins-beat-the-rest).

The low-risk anomaly: investors who want lottery-like upside, and can't or won't borrow,
overpay for volatile assets and leave the dull ones cheap. Kaya and Mostowfi (Finance
Research Letters, 2022) report that equal-weighted portfolios of the least volatile liquid
cryptocurrencies earn significant excess returns.

Each month's last daily close (UTC) is a decision. From the month's large-coin basket
(kestrel.strategies.basket: the ``basket_n`` coins with the highest 30-day median volume
and ``min_history_days`` of unbroken history), each coin's volatility is the standard
deviation of its last ``vol_days`` daily log returns, today's included. The ``hold_n``
calmest are held at ``1 / hold_n`` each. Always invested once the basket exists. Pegged,
wrapped and staked copies of other coins (``COPIES``) are never ranked: their calm is
borrowed. Stablecoins, fiat and gold are already outside the universe
(kestrel.data.universe).

Its comparisons: the same basket held equally (``large-basket``, top_n 20) and BTC and ETH
at half each (``btc-eth-half``), so a win can't come from simply holding the largest coins.
"""

from __future__ import annotations

import polars as pl

from kestrel.strategies.basket import (
    MONTH_END,
    as_decisions,
    no_decisions,
    require_daily,
    weekly_basket,
)

COPIES = frozenset({"WBTCUSDT", "WBETHUSDT", "BETHUSDT", "BNSOLUSDT"})
"""Wrapped or staked copies of BTC, ETH, BNB and SOL listed against USDT (checked against
the universe's pairs, 2026-11-29)."""


class LowVolBasket:
    def __init__(
        self,
        symbol: str = "UNIVERSE",
        hold_n: int = 3,
        basket_n: int = 20,
        vol_days: int = 60,
        min_history_days: int = 180,
        min_volume_musd: int = 20,
    ) -> None:
        if not hold_n <= basket_n:
            raise ValueError("hold_n must be at most basket_n")
        if vol_days < 2:
            raise ValueError("vol_days must be at least 2")
        self.symbol = symbol
        self.hold_n, self.basket_n, self.vol_days = hold_n, basket_n, vol_days
        self.min_history, self.min_volume = min_history_days, min_volume_musd
        self.name = f"calmest {hold_n} of the top {basket_n} coins ({vol_days}d volatility)"

    def target_weights(self, panel: pl.DataFrame) -> pl.DataFrame:
        coins = panel.filter(~pl.col("symbol").is_in(sorted(COPIES)))
        if coins.is_empty():
            return no_decisions()
        require_daily(coins, self.name)
        vol = pl.col("close").log().diff().rolling_std(self.vol_days, min_samples=self.vol_days)
        basket = weekly_basket(
            coins, self.basket_n, self.min_history, self.min_volume, {"_vol": vol}, MONTH_END
        )
        chosen = (
            basket.filter(pl.col("_vol").is_not_null())
            .sort(["open_time", "_vol", "symbol"])
            .with_columns(_rank=pl.int_range(pl.len()).over("open_time"))
            .filter(pl.col("_rank") < self.hold_n)
        )
        return as_decisions(coins, chosen.with_columns(weight=pl.lit(1 / self.hold_n)), MONTH_END)
