"""Coinbase Exchange daily candles before Binance existed (note
does-trend-vol-target-hold-up-on-bitcoin-before).

Binance's history starts 2017-08-17; Coinbase Exchange's daily candles start 2015-07-20 for
BTC-USD and 2016-05-18 for ETH-USD. They are stored as their own venue
(``<data>/klines/venue=coinbase/``), never mixed with Binance's, under the Binance symbol
the cost model knows (BTC-USD as BTCUSDT: USD is taken as USDT, which barely traded then),
and only up to ``LAST`` so the venues never overlap.

Coinbase gives open, high, low, close and base volume. Quote volume is base volume times
the close (an estimate; BTC and ETH have their own spreads in kestrel.toml, so it is never
used for costs); trade counts and taker volumes aren't published and are stored as 0.
A candle Coinbase didn't publish is a gap: reported by the quality check, never filled.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import httpx
import polars as pl

from kestrel.data.external import COINBASE, USER_AGENT, ExternalError
from kestrel.data.schema import conform

VENUE = "coinbase"
LAST = date(2017, 8, 16)
"""The day before Binance's first daily bar: Coinbase data stops here."""
PRODUCTS: dict[str, tuple[str, date]] = {
    "BTCUSDT": ("BTC-USD", date(2015, 7, 20)),
    "ETHUSDT": ("ETH-USD", date(2016, 5, 18)),
}
"""Stored symbol: (Coinbase product, its first daily candle, checked 2026-12-01)."""


def candles(rows: list[list[float]], start: date, end: date) -> pl.DataFrame:
    """Coinbase's ``[time, low, high, open, close, volume]`` rows as kline bars."""
    seen: dict[datetime, list[float]] = {}
    for row in rows:
        t = datetime.fromtimestamp(int(row[0]), UTC)
        if start <= t.date() <= end:
            seen[t] = [float(x) for x in row[1:6]]
    times = sorted(seen)
    low, high, open_, close, volume = (
        [seen[t][i] for t in times] for i in range(5)
    )  # fmt: skip
    return conform(
        pl.DataFrame(
            {
                "open_time": times,
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "quote_volume": [v * c for v, c in zip(volume, close, strict=True)],
                "trade_count": [0] * len(times),
                "taker_buy_base_volume": [0.0] * len(times),
                "taker_buy_quote_volume": [0.0] * len(times),
            }
        ).with_columns(pl.col("open_time").cast(pl.Datetime("us", "UTC")))
    )


def fetch(
    product: str,
    http: httpx.Client,
    start: date,
    end: date = LAST,
    sleep: Callable[[float], None] = time.sleep,
) -> pl.DataFrame:
    """Daily candles of ``product`` from ``start`` to ``end`` (inclusive), 300 a request."""
    if end > LAST:
        raise ValueError(f"Coinbase data is stored only to {LAST}, before Binance's history")
    rows: list[list[float]] = []
    chunk = start
    while chunk <= end:
        stop = min(chunk + timedelta(days=299), end)
        r = http.get(
            COINBASE.format(product=product),
            params={
                "granularity": 86400,
                "start": f"{chunk.isoformat()}T00:00:00Z",
                "end": f"{stop.isoformat()}T00:00:00Z",
            },
            headers={"User-Agent": USER_AGENT},
        )
        r.raise_for_status()
        body = r.json()
        if not isinstance(body, list):
            raise ExternalError(f"coinbase {product}: unexpected reply {str(body)[:80]}")
        rows.extend(body)
        chunk = stop + timedelta(days=1)
        sleep(0.2)  # well under Coinbase's public rate limit
    return candles(rows, start, end)
