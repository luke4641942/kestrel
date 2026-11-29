"""On-chain activity and market cap, daily, from Coin Metrics' free Community API (v4).

Two metrics per asset: ``AdrActCnt`` (addresses active in the day: senders or receivers of a
successful transaction) and ``CapMrktCurUSD`` (market cap at the day's close, in USD). A
row's ``date`` is the UTC day it covers, so it is complete only at that day's close.

Cautions, reported rather than repaired: the history is Coin Metrics' series as served today,
not what was published at the time (restatements can't be ruled out); an "active address"
means different things on different chains; and missing days are reported, never filled.
The download stops before the holdout (2025-11-01): nothing after it is ever stored.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path

import httpx
import polars as pl

from kestrel.atomic import write_atomically

API = "https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
USER_AGENT = "kestrel-research/0.1"
METRICS = {"AdrActCnt": "active_addresses", "CapMrktCurUSD": "market_cap"}
SCHEMA = {
    "asset": pl.String,
    "date": pl.Date,
    "active_addresses": pl.Float64,
    "market_cap": pl.Float64,
}
PAUSE_SECONDS = 0.7
"""Between requests: under the free tier's 10 requests per 6 seconds."""


class CoinMetricsError(ValueError):
    """The served history is malformed: reported, never repaired."""


def _value(raw: object) -> float | None:
    return None if raw is None or raw == "" else float(str(raw))


def fetch(
    http: httpx.Client,
    assets: Sequence[str],
    start: date,
    end: date,
    sleep: Callable[[float], None] = time.sleep,
) -> pl.DataFrame:
    """Every day from ``start`` to ``end`` (inclusive) for ``assets``, following pages."""
    params: dict[str, str] | None = {
        "assets": ",".join(a.lower() for a in assets),
        "metrics": ",".join(METRICS),
        "frequency": "1d",
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "page_size": "10000",
    }
    url: str | None = API
    rows: list[tuple[str, date, float | None, float | None]] = []
    while url is not None:
        response = http.get(url, params=params, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        body = response.json()
        for point in body.get("data", []):
            day = datetime.fromisoformat(str(point["time"])[:10]).date()
            rows.append(
                (
                    str(point["asset"]),
                    day,
                    _value(point.get("AdrActCnt")),
                    _value(point.get("CapMrktCurUSD")),
                )
            )
        url = body.get("next_page_url")
        params = None  # the next page's URL carries every parameter
        if url is not None:
            sleep(PAUSE_SECONDS)
    frame = pl.DataFrame(rows, schema=SCHEMA, orient="row").sort("asset", "date")
    if frame.select(pl.struct("asset", "date").is_duplicated().any()).item():
        raise CoinMetricsError("duplicate asset-days in the Coin Metrics history")
    if frame.height and frame["date"].max() > end:  # type: ignore[operator]
        raise CoinMetricsError("Coin Metrics served days after the requested end")
    return frame


def gaps(frame: pl.DataFrame) -> dict[str, int]:
    """Missing days (or a day missing either metric) per asset, between its first and last."""
    out: dict[str, int] = {}
    for (asset,), part in frame.group_by("asset"):
        first, last = part["date"].min(), part["date"].max()
        assert isinstance(first, date) and isinstance(last, date)  # noqa: PT018
        known = part.drop_nulls(["active_addresses", "market_cap"]).height
        out[str(asset)] = (last - first).days + 1 - known
    return out


def path(data_dir: Path | str) -> Path:
    return Path(data_dir) / "onchain" / "coinmetrics.parquet"


def save(frame: pl.DataFrame, data_dir: Path | str) -> Path:
    target = path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: frame.write_parquet(tmp))
    return target


def load(data_dir: Path | str) -> pl.DataFrame:
    p = path(data_dir)
    if not p.exists():
        raise CoinMetricsError("no Coin Metrics data stored; run kestrel ingest-coinmetrics")
    return pl.read_parquet(p)
