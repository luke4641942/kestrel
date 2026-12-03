"""Trend following with volatility targeting (research).

At each bar's close, for each of three lookbacks (default 20, 60 and 120 days), a vote is
1 if the close is above the close that many days earlier. The trend is the average of the
three votes: 0, 1/3, 2/3 or 1. Averaging several lookbacks, rather than choosing one, is
deliberate: picking the best single lookback on past data is how a trend backtest fools
you.

Volatility is the standard deviation of log returns over the last ``vol_days`` days,
annualised. The target weight is ``trend x min(1, target_vol / volatility)``: fully in at
most (spot, no leverage), less when the market is wilder than the target. Cash until the
longest lookback and the volatility window have filled.

Lookbacks are in days and converted to bars from the data's own bar spacing, so the rule
means the same on daily or 4h bars.
"""

from __future__ import annotations

import math
from datetime import timedelta

import polars as pl

from kestrel.data.stablecoins import FEATURE
from kestrel.strategies.conditions import Waiting, above_past

DAYS_PER_YEAR = 365


class TrendVolTarget:
    def __init__(
        self,
        symbol: str = "BTCUSDT",
        fast_days: int = 20,
        mid_days: int = 60,
        slow_days: int = 120,
        vol_days: int = 30,
        target_vol_pct: int = 50,
    ) -> None:
        if not fast_days < mid_days < slow_days:
            raise ValueError("lookbacks must increase: fast_days < mid_days < slow_days")
        self.symbol = symbol
        self.lookbacks = (fast_days, mid_days, slow_days)
        self.vol_days = vol_days
        self.target_vol = target_vol_pct / 100
        self.name = (
            f"trend {fast_days}/{mid_days}/{slow_days}d, vol target {target_vol_pct}% {symbol}"
        )

    def target_weights(self, bars: pl.DataFrame) -> pl.Series:
        return self._decide(bars)["weight"]

    def vote_count(self, bars: pl.DataFrame) -> pl.Series:
        """How many of the three trends are up at each close (0 until the longest
        lookback and the volatility window have filled)."""
        return self._decide(bars)["votes"]

    def waiting(self, bars: pl.DataFrame) -> Waiting | None:
        """Its three trend votes at the latest close (kestrel.strategies.conditions): each one
        up holds a third of the volatility-sized position. Daily bars only."""
        if type(self) is not TrendVolTarget or bars.height < 2:
            return None  # variants with extra votes don't describe them
        step = bars["open_time"].diff().median()
        if step != timedelta(days=1):
            return None
        coin = self.symbol.removesuffix("USDT")
        closes = bars["close"].to_list()
        tests = [
            above_past(f"{coin} up over {d} days", self.symbol, closes, d) for d in self.lookbacks
        ]
        if any(t is None for t in tests):
            return None
        return Waiting(bars["open_time"][-1], "any", [t for t in tests if t is not None])

    def _extra_votes(self, bars: pl.DataFrame) -> list[pl.Expr]:
        """Votes beyond the three trends; none here (see TrendVolTargetStablecoin)."""
        return []

    def _volatility(self, log_return: pl.Expr, window: int) -> pl.Expr:
        """Per-bar volatility over ``window`` bars: the standard deviation of log returns."""
        return log_return.rolling_std(window)

    def _decide(self, bars: pl.DataFrame) -> pl.DataFrame:
        if bars.height < 2:
            zeros = pl.Series([0.0] * bars.height, dtype=pl.Float64)
            return pl.DataFrame({"votes": zeros, "weight": zeros})
        # Bars per day from the median spacing: robust to the odd missing bar.
        step = bars["open_time"].diff().median()
        assert isinstance(step, timedelta)
        per_day = timedelta(days=1) / step

        def bars_for(days: int) -> int:
            return max(1, round(days * per_day))

        close = pl.col("close")
        votes = [(close > close.shift(bars_for(days))).cast(pl.Float64) for days in self.lookbacks]
        votes += self._extra_votes(bars)
        log_return = (close / close.shift(1)).log()
        vol = self._volatility(log_return, bars_for(self.vol_days)) * math.sqrt(
            DAYS_PER_YEAR * per_day
        )
        # A shift into the start of the data is null, so the vote is null until it fills.
        ready = close.shift(bars_for(max(self.lookbacks))).is_not_null() & vol.is_not_null()
        for extra in self._extra_votes(bars):
            ready = ready & extra.is_not_null()
        count = pl.sum_horizontal(votes)
        weight = (count / len(votes)) * (self.target_vol / vol).clip(upper_bound=1.0)
        return bars.select(
            votes=pl.when(ready).then(count).otherwise(0.0).fill_null(0.0),
            weight=pl.when(ready).then(weight).otherwise(0.0).fill_nan(0.0).fill_null(0.0),
        )


class TrendVolTargetStablecoin(TrendVolTarget):
    """Trend-vol-target with a fourth vote: 1 when the stablecoin supply known at the close
    grew over the last 4 weeks (``stablecoins_up``, kestrel.data.features). The trend is then
    the average of four votes, so money leaving trims the position by a quarter."""

    def __init__(self, symbol: str = "BTCUSDT", **params: int) -> None:
        super().__init__(symbol, **params)
        self.name += ", stablecoin vote"

    def _extra_votes(self, bars: pl.DataFrame) -> list[pl.Expr]:
        if FEATURE not in bars.columns:
            raise ValueError(f"{self.name} needs the {FEATURE} feature attached to its bars")
        return [pl.col(FEATURE)]


class TrendDownsideVol(TrendVolTarget):
    """Trend-vol-target sized by downside volatility (note: sizing-trend-vol-target-by-downside-
    volatility): the root mean square of the window's negative log returns (positive ones count
    as zero), times sqrt(2) so a symmetric market reads about the same as the standard deviation.
    Up days no longer shrink the position; only falls do. Everything else is trend-vol-target."""

    def __init__(self, symbol: str = "BTCUSDT", **params: int) -> None:
        super().__init__(symbol, **params)
        self.name += ", downside vol"

    def _volatility(self, log_return: pl.Expr, window: int) -> pl.Expr:
        down = pl.when(log_return < 0).then(log_return).otherwise(0.0)
        return (down.pow(2).rolling_mean(window)).sqrt() * math.sqrt(2)
