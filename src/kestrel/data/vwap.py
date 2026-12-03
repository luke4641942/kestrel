"""Each UTC day's VWAP, from that day's 24 hourly bars: the sum of typical price ((high + low +
close) / 3) times quote volume, over the sum of quote volume. A day missing an hour, or with no
volume, has none (null), never a partial one. Known at the day's close, so it goes on the daily
bar of the same day (findings 52's definition, as kestrel.studies.volatile_vwap computes it).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import polars as pl

from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore

FEATURE = "vwap"
HOURS = 24


def daily(hourly: pl.DataFrame) -> pl.DataFrame:
    """open_time (the day's 00:00 UTC) and vwap, for every day with all 24 hours and volume."""
    if hourly.is_empty():
        return pl.DataFrame(schema={"open_time": pl.Datetime("us", "UTC"), FEATURE: pl.Float64})
    return (
        hourly.with_columns(
            day=pl.col("open_time").dt.truncate("1d"),
            _pv=(pl.col("high") + pl.col("low") + pl.col("close")) / 3 * pl.col("quote_volume"),
        )
        .group_by("day")
        .agg(_n=pl.len(), _pv=pl.col("_pv").sum(), _v=pl.col("quote_volume").sum())
        .filter((pl.col("_n") == HOURS) & (pl.col("_v") > 0))
        .select(
            pl.col("day").cast(pl.Datetime("us", "UTC")).alias("open_time"),
            (pl.col("_pv") / pl.col("_v")).alias(FEATURE),
        )
        .sort("open_time")
    )


def attach(
    bars: pl.DataFrame, symbol: str, interval: Interval, data_dir: Path | str
) -> pl.DataFrame:
    """One coin's daily bars with its day's VWAP (null where the hours are incomplete)."""
    if interval is not Interval.D1:
        raise ValueError(f"{FEATURE} goes on daily bars")
    if bars.is_empty():
        return bars.with_columns(pl.lit(None, pl.Float64).alias(FEATURE))
    first = bars["open_time"].min()
    assert isinstance(first, datetime)
    hourly = ParquetStore(data_dir).read(symbol.upper(), Interval.H1, first, None)
    if hourly.is_empty():
        raise ValueError(f"no stored {symbol.upper()} 1h bars for its VWAP; ingest them first")
    return bars.join(daily(hourly), on="open_time", how="left").sort("open_time")
