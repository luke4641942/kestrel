"""BTC-regime momentum rotation (research; graduates G1 and G2 of the exploration
experiment's round 2, research/exploration/log.md).

Daily bars, decided at each Sunday close (UTC) and filled at Monday's open; positions only
change on Sundays. At a Sunday close:

1. Regime: BTC's close must be more than ``margin_pct``% above its ``btc_days``-day
   average. Otherwise hold nothing.
2. Eligible coins (from the strategy's fixed set): at least 365 days of unbroken history,
   and a known ``lookback_days`` return.
3. The top ``top_n`` by ``lookback_days`` return, each given ``1 / top_n`` of equity times
   min(1, ``target_vol_pct``% / its annualised volatility of the last ``vol_days`` daily
   log returns); the rest in cash.

BTC is in each set, both as the regime and as a coin that can be held. G1 holds the top 3
of 8 large coins; G2 the top 1 of BTC, ETH, SOL and BNB.
"""

from __future__ import annotations

import math
from datetime import datetime

import polars as pl

from kestrel.strategies.basket import (
    BY,
    DECISIONS,
    as_decisions,
    no_decisions,
    require_daily,
    weekly_basket,
)
from kestrel.strategies.conditions import Waiting, above_average

BTC = "BTCUSDT"
LARGE_8 = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "DOGEUSDT", "LINKUSDT", "DOTUSDT", "LTCUSDT",
)  # fmt: skip
LARGE_4 = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT")
MIN_HISTORY = 365


class BtcRegimeRotation:
    coins: tuple[str, ...] = LARGE_8
    label = "8 large coins"

    def __init__(
        self,
        symbol: str = "UNIVERSE",
        top_n: int = 3,
        lookback_days: int = 90,
        btc_days: int = 50,
        margin_pct: int = 3,
        vol_days: int = 30,
        target_vol_pct: int = 50,
    ) -> None:
        self.symbol = symbol
        self.top_n, self.lookback, self.btc_days = top_n, lookback_days, btc_days
        self.margin, self.vol_days, self.target = margin_pct / 100, vol_days, target_vol_pct / 100
        self.name = (
            f"BTC-regime rotation, top {top_n} of {self.label} by {lookback_days}d "
            f"(BTC > {btc_days}d +{margin_pct}%)"
        )

    def _candidates(self, panel: pl.DataFrame) -> pl.DataFrame:
        """The panel rows it may rank: its fixed coin set."""
        return panel.filter(pl.col("symbol").is_in(self.coins))

    def _score(self, coins: pl.DataFrame) -> pl.DataFrame:
        """Adds ``_r``, the ranking score: the ``lookback_days`` return (sorted by time)."""
        close = pl.col("close")
        return coins.with_columns(_r=(close / close.shift(self.lookback)).over(BY) - 1)

    def _members(self, panel: pl.DataFrame) -> pl.DataFrame | None:
        """(open_time, symbol) each Sunday may hold, beyond the fixed set; None: no limit."""
        return None

    def target_weights(self, panel: pl.DataFrame) -> pl.DataFrame:
        coins = self._candidates(panel)
        if coins.is_empty():
            return no_decisions()
        require_daily(panel, self.name)
        close = pl.col("close")
        scored = self._score(coins.sort("open_time")).with_columns(
            _age=pl.int_range(1, pl.len() + 1).over(BY),
            _vol=close.log().diff().rolling_std(self.vol_days, min_samples=self.vol_days).over(BY)
            * math.sqrt(365),
        )
        btc = (
            scored.filter(pl.col("symbol") == BTC)
            .with_columns(_ma=close.rolling_mean(self.btc_days, min_samples=self.btc_days).over(BY))
            .select("open_time", _on=close > pl.col("_ma") * (1 + self.margin))
        )
        sundays = scored.filter(pl.col("open_time").dt.weekday() == 7).join(
            btc, on="open_time", how="left"
        )
        members = self._members(panel)
        if members is not None:
            sundays = sundays.join(members, on=["open_time", "symbol"], how="semi")
        chosen = (
            sundays.filter(
                pl.col("_on").fill_null(False)
                & pl.col("_r").is_not_null()
                & (pl.col("_age") >= MIN_HISTORY)
                & pl.col("_vol").is_not_null()
                & (pl.col("_vol") > 0)
            )
            .sort(["open_time", "_r", "symbol"], descending=[False, True, False])
            .group_by("open_time", maintain_order=True)
            .head(self.top_n)
            .with_columns(
                weight=pl.min_horizontal(pl.lit(1.0), pl.lit(self.target) / pl.col("_vol"))
                / self.top_n
            )
            .select(list(DECISIONS))
        )
        days = sundays.select("open_time").unique()
        idle = days.join(chosen, on="open_time", how="anti").select(
            "open_time", symbol=pl.lit(None, pl.Utf8), weight=pl.lit(0.0)
        )
        out = pl.concat([chosen, idle]).select([pl.col(c).cast(t) for c, t in DECISIONS.items()])
        return out.sort("open_time", "symbol", nulls_last=True)

    def waiting(self, panel: pl.DataFrame) -> Waiting | None:
        """Its BTC test at the latest close (kestrel.strategies.conditions), decided on
        Sundays, and the coins it would hold if the test were met now."""
        btc = panel.filter(pl.col("symbol") == BTC).sort("open_time")
        test = above_average(
            f"BTC above its {self.btc_days}-day average + {self.margin:.0%}", BTC,
            btc["close"].to_list(), self.btc_days, self.margin,
        )  # fmt: skip
        if test is None:
            return None
        last = btc["open_time"][-1]
        # The ranking as it would be at the latest close, whatever the day of the week.
        return Waiting(last, "all", [test], "Sunday closes", self._ranked(panel, last))

    def _ranked(self, panel: pl.DataFrame, at: datetime) -> list[str]:
        close = pl.col("close")
        scored = (
            self._score(panel.filter(pl.col("symbol").is_in(self.coins)).sort("open_time"))
            .with_columns(
                _age=pl.int_range(1, pl.len() + 1).over(BY),
                _vol=close.log().diff().rolling_std(self.vol_days, min_samples=self.vol_days)
                .over(BY),
            )
            .filter(
                (pl.col("open_time") == at)
                & pl.col("_r").is_not_null()
                & (pl.col("_age") >= MIN_HISTORY)
                & (pl.col("_vol") > 0)
            )
        )  # fmt: skip
        top = scored.sort(["_r", "symbol"], descending=[True, False]).head(self.top_n)
        return top["symbol"].to_list()


class BtcRegimeRotation4(BtcRegimeRotation):
    coins = LARGE_4
    label = "BTC/ETH/SOL/BNB"

    def __init__(
        self,
        symbol: str = "UNIVERSE",
        top_n: int = 1,
        lookback_days: int = 90,
        btc_days: int = 50,
        margin_pct: int = 3,
        vol_days: int = 30,
        target_vol_pct: int = 50,
    ) -> None:
        super().__init__(
            symbol, top_n, lookback_days, btc_days, margin_pct, vol_days, target_vol_pct
        )


# Confirmation baskets (exploration round 2, 2026-11-16): BTC plus the largest coins of the
# locked confirmation half, ranked by median daily quote volume over 2025-05 to 2025-10
# among those with a year of history by 2025-11-01 (volume only, no returns read).
CONFIRM_8 = (
    "BTCUSDT", "XRPUSDT", "SUIUSDT", "TRXUSDT", "ADAUSDT", "AVAXUSDT", "UNIUSDT", "ARBUSDT",
)  # fmt: skip
CONFIRM_4 = ("BTCUSDT", "XRPUSDT", "SUIUSDT", "TRXUSDT")


class BtcRegimeRotationConfirm8(BtcRegimeRotation):
    coins = CONFIRM_8
    label = "8 confirmation-half large coins"


class BtcRegimeRotationConfirm4(BtcRegimeRotation4):
    coins = CONFIRM_4
    label = "BTC and 3 confirmation-half large coins"


class OwnCoinsBasket:
    """G1's control (strategy review, 2026-11-26): its 8 coins held in equal weights with
    no signal. Each Sunday close, every coin with ``MIN_HISTORY`` days of unbroken history
    (G1's own eligibility rule) gets ``1 / 8`` of equity; the slots of coins not yet
    eligible stay in cash, as in ``large-basket``. If G1 can't beat this, its regime and
    ranking add nothing to holding the coins it was chosen from."""

    coins: tuple[str, ...] = LARGE_8

    def __init__(self, symbol: str = "UNIVERSE") -> None:
        self.symbol = symbol
        self.name = f"{len(self.coins)} large coins (G1's), equal weight, weekly"

    def target_weights(self, panel: pl.DataFrame) -> pl.DataFrame:
        coins = panel.filter(pl.col("symbol").is_in(self.coins))
        if coins.is_empty():
            return no_decisions()
        require_daily(panel, self.name)
        held = (
            coins.sort("open_time")
            .with_columns(_age=pl.int_range(1, pl.len() + 1).over(BY))
            .filter((pl.col("open_time").dt.weekday() == 7) & (pl.col("_age") >= MIN_HISTORY))
            .with_columns(weight=pl.lit(1 / len(self.coins)))
        )
        return as_decisions(coins, held)


class BtcRegimeRotationTop8(BtcRegimeRotation):
    """G1's rule on a coin set picked at each date, with no hindsight (note
    does-g1-s-rule-work-on-coins-picked-at-the-time): each Sunday it may hold only that
    week's 8 coins with the highest 30-day median volume among those with ``MIN_HISTORY``
    days of unbroken history (``weekly_basket``, as ``large-basket`` picks them). Everything
    else is G1's. BTC's close is still the regime, whatever its rank."""

    label = "the week's top 8 by volume"
    BASKET = 8
    MIN_VOLUME_MUSD = 1

    def _candidates(self, panel: pl.DataFrame) -> pl.DataFrame:
        return panel

    def _members(self, panel: pl.DataFrame) -> pl.DataFrame:
        basket = weekly_basket(panel, self.BASKET, MIN_HISTORY, self.MIN_VOLUME_MUSD)
        return basket.select("open_time", "symbol")


# Residual momentum (note: residual momentum in G1's rule; 2026-12-04). One change to G1: the
# ranking. The holdout set is BTC and the 7 most-traded coins (median daily quote volume in
# 2025-10) of the 10 whose holdout year is unread (vol_continuation.COINS_10), fixed before any
# holdout price was read.
BETA_DAYS = 365
HOLDOUT_8 = (
    "BTCUSDT", "HBARUSDT", "AAVEUSDT", "DOTUSDT", "FETUSDT", "ICPUSDT", "ETCUSDT", "GALAUSDT",
)  # fmt: skip


class ResidualRotation(BtcRegimeRotation):
    """G1 ranked by residual momentum (Blitz, Huij and Martens 2011, on BTC as the market):
    at each close, regress each coin's daily log returns on BTC's over the last
    ``BETA_DAYS`` days (alpha and beta); its residuals over the last ``lookback_days`` use
    that alpha and beta; the score is their sum over their standard deviation. BTC's
    residual is zero by construction, so it scores 0: another coin outranks it only with
    positive residual momentum. Everything else is G1's."""

    label = "8 large coins, residual momentum"

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.name = self.name.replace(f"by {self.lookback}d", f"by {self.lookback}d residual")

    def _score(self, coins: pl.DataFrame) -> pl.DataFrame:
        w, n = BETA_DAYS, self.lookback
        ret = pl.col("close").log().diff().over(BY)
        frame = coins.with_columns(_ret=ret)
        btc = frame.filter(pl.col("symbol") == BTC).select("open_time", _b=pl.col("_ret"))
        r, b = pl.col("_ret"), pl.col("_b")

        def mean(x: pl.Expr, k: int) -> pl.Expr:
            return x.rolling_mean(k, min_samples=k).over(BY)

        beta = (mean(r * b, w) - mean(r, w) * mean(b, w)) / (mean(b * b, w) - mean(b, w) ** 2)
        scored = frame.join(btc, on="open_time", how="left").with_columns(_beta=beta)
        alpha = mean(r, w) - pl.col("_beta") * mean(b, w)
        total = (mean(r, n) - alpha - pl.col("_beta") * mean(b, n)) * n
        var = (
            mean(r * r, n) - mean(r, n) ** 2
            + pl.col("_beta") ** 2 * (mean(b * b, n) - mean(b, n) ** 2)
            - 2 * pl.col("_beta") * (mean(r * b, n) - mean(r, n) * mean(b, n))
        )  # fmt: skip
        sd = var.clip(lower_bound=0).sqrt()
        score = pl.when(sd > 1e-12).then(total / sd).otherwise(None)
        return scored.with_columns(
            _r=pl.when(pl.col("symbol") == BTC).then(pl.lit(0.0)).otherwise(score)
        ).drop("_ret", "_b", "_beta")


class ResidualRotationHoldout(ResidualRotation):
    coins = HOLDOUT_8
    label = "BTC and 7 unread coins, residual momentum"


class BtcRegimeRotationHoldout(BtcRegimeRotation):
    """Plain G1 on the residual note's holdout set: its comparison there."""

    coins = HOLDOUT_8
    label = "BTC and 7 unread coins"
