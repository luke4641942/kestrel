"""The pursued strategies in one account (note pursued-strategies-combined-in-one-account).

Four sleeves, a quarter of equity each, fixed by rule: trend-vol-target on BTC, on ETH and on
SOL (each sized inside its quarter exactly as alone), and G1 (btc-rotation-8, its weights
decided on Sundays and held until the next). At each daily close a coin's target is the sum
of a quarter of each sleeve's weight for it, so the sleeves' trades on the same coin net out
before any order. A sleeve whose coin has no bars yet leaves its quarter in cash.

One difference from running G1 alone, by construction: alone, its weights drift between
Sundays; here its quarter is re-targeted each day like the trend sleeves (the no-trade band
still suppresses small changes).
"""

from __future__ import annotations

from datetime import datetime

import polars as pl

from kestrel.strategies.basket import DECISIONS, no_decisions, require_daily
from kestrel.strategies.btc_rotation import LARGE_8, MIN_HISTORY, BtcRegimeRotation
from kestrel.strategies.trend import TrendVolTarget

TREND_COINS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
SLEEVES = len(TREND_COINS) + 1
ASSETS = LARGE_8
WARMUP_DAYS = MIN_HISTORY


class PursuedMix:
    def __init__(self, symbol: str = "UNIVERSE") -> None:
        self.symbol = symbol
        self.name = (
            "Pursued strategies combined: trend-vol-target BTC, ETH, SOL and G1, a quarter each"
        )

    def sleeves(self, panel: pl.DataFrame) -> dict[str, pl.DataFrame]:
        """Each sleeve's own daily weights (open_time, symbol, weight), before the quarter."""
        days = panel.select("open_time").unique().sort("open_time")
        out: dict[str, pl.DataFrame] = {}
        for coin in TREND_COINS:
            bars = panel.filter(pl.col("symbol") == coin).sort("open_time")
            if bars.is_empty():
                continue
            w = TrendVolTarget(coin).target_weights(bars)
            out[coin] = bars.select("open_time", "symbol").with_columns(weight=w.fill_null(0.0))
        g1 = BtcRegimeRotation().target_weights(panel)
        sundays: dict[datetime, list[tuple[str, float]]] = {}
        for t, sym, w in g1.iter_rows():
            sundays.setdefault(t, [])
            if sym is not None and w > 0:
                sundays[t].append((sym, w))
        rows: list[tuple[datetime, str, float]] = []
        current: list[tuple[str, float]] = []
        for (t,) in days.iter_rows():
            if t in sundays:
                current = sundays[t]
            rows.extend((t, s, w) for s, w in current)
        out["G1"] = pl.DataFrame(rows, schema=DECISIONS, orient="row")
        return out

    def target_weights(self, panel: pl.DataFrame) -> pl.DataFrame:
        coins = panel.filter(pl.col("symbol").is_in(ASSETS))
        if coins.is_empty():
            return no_decisions()
        require_daily(panel, self.name)
        parts = [
            df.select(list(DECISIONS)).with_columns(pl.col("weight") / SLEEVES)
            for df in self.sleeves(coins).values()
        ]
        summed = (
            pl.concat([p.select([pl.col(c).cast(t) for c, t in DECISIONS.items()]) for p in parts])
            .group_by("open_time", "symbol")
            .agg(pl.col("weight").sum())
        )
        # A coin's bar must exist on the day it is targeted.
        held = summed.filter(pl.col("weight") > 0).join(
            coins.select("open_time", "symbol"), on=["open_time", "symbol"], how="semi"
        )
        days = coins.select("open_time").unique()
        idle = days.join(held, on="open_time", how="anti").select(
            "open_time", symbol=pl.lit(None, pl.Utf8), weight=pl.lit(0.0)
        )
        out = pl.concat([held.select(list(DECISIONS)), idle])
        return out.select([pl.col(c).cast(t) for c, t in DECISIONS.items()]).sort(
            "open_time", "symbol", nulls_last=True
        )
