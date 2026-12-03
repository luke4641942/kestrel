"""Volatility-warning continuation basket (note
volatility-warning-continuation-basket-on-15; findings 56's study as a trading rule).

Daily bars, a decision at every close (UTC), filled at the next open. A coin's event, from
bars up to that close only: its 4h volatility model warns at the 4h bar closing at the day's
close (``regime_volatile_4h``, its own fit), its close is above the day's VWAP (``vwap``,
kestrel.data.vwap), and its MACD 12/26/9 histogram is above zero.

Up to ``SLOTS`` coins are held, each with ``1 / SLOTS`` of equity, the rest in cash. A coin
with an event takes a free slot; when more coins have events than there are free slots, the
highest 30-day median quote volume goes first. A held coin is held through ``hold_days``
decisions and dropped at the next (sold at the following open), unless it has an event that
day, which restarts its count (no round trip). A coin with no bar on a day is dropped.
"""

from __future__ import annotations

import polars as pl

from kestrel.data.features import REGIME_VOLATILE_4H
from kestrel.data.vwap import FEATURE as VWAP
from kestrel.indicators import macd
from kestrel.strategies.basket import BY, DECISIONS, no_decisions, require_daily
from kestrel.strategies.btc_rotation import OwnCoinsBasket

COINS_15 = tuple(
    f"{c}USDT"
    for c in ("BNB", "DOGE", "LINK", "LTC", "DOT", "GALA", "ATOM", "AAVE", "ETC", "FET", "ICP",
              "SAND", "HBAR", "CAKE", "GRT")
)  # fmt: skip
"""The note's 15 coins (findings 56's study coins)."""
COINS_10 = tuple(
    c for c in COINS_15 if c not in ("BNBUSDT", "DOGEUSDT", "LINKUSDT", "LTCUSDT", "CAKEUSDT")
)
"""Those whose holdout year is unread (findings 49 read the other five): the holdout set."""
SLOTS = 3
MACD_DAYS = 26 + 9
"""Bars before MACD's histogram is defined."""
VOLUME_DAYS = 30


class VolContinuation:
    coins: tuple[str, ...] = COINS_15
    label = "15 alts"

    def __init__(self, symbol: str = "UNIVERSE", hold_days: int = 7) -> None:
        if hold_days < 1:
            raise ValueError("hold_days must be at least 1")
        self.symbol, self.hold = symbol, hold_days
        self.name = (
            f"Volatility-warning continuation, {SLOTS} slots of {self.label}, held {hold_days} days"
        )

    def events(self, panel: pl.DataFrame) -> pl.DataFrame:
        """open_time, symbol, event (bool) and _volume for every bar of its coins."""
        coins = panel.filter(pl.col("symbol").is_in(self.coins)).sort("open_time")
        parts = []
        for _, rows in coins.group_by(BY, maintain_order=True):
            hist = macd(rows["close"]).histogram
            parts.append(
                rows.with_columns(
                    _hist=hist,
                    _age=pl.int_range(1, pl.len() + 1),
                    _volume=pl.col("quote_volume").rolling_median(
                        VOLUME_DAYS, min_samples=VOLUME_DAYS
                    ),
                )
            )
        if not parts:
            return pl.DataFrame()
        return (
            pl.concat(parts)
            .with_columns(
                event=(
                    (pl.col(REGIME_VOLATILE_4H) == 1.0)
                    & (pl.col("close") > pl.col(VWAP))
                    & (pl.col("_hist") > 0)
                    & (pl.col("_age") > MACD_DAYS)
                ).fill_null(False)
            )
            .select("open_time", "symbol", "event", pl.col("_volume").fill_null(0.0))
        )

    def target_weights(self, panel: pl.DataFrame) -> pl.DataFrame:
        if panel.filter(pl.col("symbol").is_in(self.coins)).is_empty():
            return no_decisions()
        require_daily(panel, self.name)
        rows = self.events(panel)
        # Every day of the panel decides, so a held coin with no bar that day is dropped.
        by_day: dict[object, list[tuple[str, bool, float]]] = {
            t: [] for t in panel["open_time"].unique().to_list()
        }
        for t, sym, ev, vol in rows.sort("open_time").iter_rows():
            by_day.setdefault(t, []).append((sym, ev, vol))
        held: dict[str, int] = {}  # coin -> decisions held since its (re)entry
        out: list[tuple[object, str | None, float]] = []
        for t in sorted(by_day):  # type: ignore[type-var]
            today = {s: (e, v) for s, e, v in by_day[t]}
            kept: dict[str, int] = {}
            for coin, n in held.items():
                if coin not in today:
                    continue
                if n + 1 < self.hold:
                    kept[coin] = n + 1
                elif today[coin][0]:
                    kept[coin] = 0
            ranked = sorted(
                (s for s, (e, _) in today.items() if e and s not in kept),
                key=lambda s: (-today[s][1], s),
            )
            for coin in ranked[: SLOTS - len(kept)]:
                kept[coin] = 0
            held = kept
            if held:
                out.extend((t, coin, 1 / SLOTS) for coin in sorted(held))
            else:
                out.append((t, None, 0.0))
        return pl.DataFrame(out, schema=DECISIONS, orient="row").sort(
            "open_time", "symbol", nulls_last=True
        )


class VolContinuation10(VolContinuation):
    coins = COINS_10
    label = "10 alts (holdout set)"


class OwnCoins15(OwnCoinsBasket):
    """The note's control: its 15 coins held in equal weights, rebalanced each Sunday once
    each has a year of history (OwnCoinsBasket's rule), with no signal."""

    coins = COINS_15


class OwnCoins10(OwnCoinsBasket):
    """The holdout year's control: the 10 holdout-set coins held equally."""

    coins = COINS_10
