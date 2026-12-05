"""Hourly forex candles from OANDA (bid, ask and mid), for the month-end fix study (note
do-month-end-hedge-flows-move-currencies-into).

The same source, token and row layout as the daily candles (``kestrel.data.fx``): each
candle's ``open_time`` is the start of a UTC hour; ``open/high/low/close`` are mid, and a
buy fills at the ask and a sell at the bid. Only complete candles are kept. Nothing at or
after the forex holdout (2023-01-01) is ever fetched or stored: the request stops there.

Quality: duplicates, stamps off the hour, crossed quotes (bid above ask) and non-positive
prices are integrity errors, and a pair with any is not saved (reported, never repaired).
Hours with no candle are normal (weekends, quiet hours); a study that needs one hour and
finds none reports it.

Stored as ``<data>/fx/oanda/<PAIR>-1h.parquet``, one file per pair, replaced atomically.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.data import fx

FIRST = datetime(2007, 3, 1, tzinfo=UTC)
"""The month-end study's first equity month is 2007-04 (Euro Stoxx 50 from 2007-03)."""
HOLDOUT = datetime(2023, 1, 1, tzinfo=UTC)


def fetch_hourly(
    pair: str,
    http: httpx.Client,
    auth: str,
    start: datetime = FIRST,
    stop: datetime = HOLDOUT,
    base: str = fx.PRACTICE,
) -> pl.DataFrame:
    """Every complete hourly candle from ``start`` up to (not including) ``stop``."""
    frames: list[pl.DataFrame] = []
    since, first = start, True
    while since < stop:
        r = http.get(
            f"{base}/v3/instruments/{fx.instrument(pair)}/candles",
            params={
                "price": "MBA",
                "granularity": "H1",
                "from": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "count": fx.PAGE,
                "includeFirst": "true" if first else "false",
            },
            headers={"Authorization": f"Bearer {auth}"},
        )
        if r.status_code != 200:
            # The body names the problem; the request (and its token) is never echoed.
            raise fx.FxError(f"OANDA {pair}: HTTP {r.status_code}: {r.text[:200]}")
        body = r.json()
        candles = body.get("candles") if isinstance(body, dict) else None
        if not isinstance(candles, list):
            raise fx.FxError(f"OANDA {pair}: unexpected reply {str(body)[:120]}")
        frames.append(fx.parse(candles))
        # A page after the first leaves out its first candle, so a full page is PAGE - 1
        # long: stop on an empty page or one that doesn't move forward, never on a count.
        if not candles:
            break
        nxt = datetime.fromisoformat(str(candles[-1]["time"])[:19]).replace(tzinfo=UTC)
        if nxt <= since:
            break
        since, first = nxt, False
    frame = pl.concat(frames) if frames else pl.DataFrame(schema=fx.FX_SCHEMA)
    return frame.filter(pl.col("open_time") < stop)


def problems(frame: pl.DataFrame) -> list[str]:
    """Integrity errors (an empty list when clean)."""
    out = []
    t = pl.col("open_time")
    if frame.select(t.is_duplicated().any()).item():
        out.append("duplicate hours")
    if frame.filter((t.dt.minute() != 0) | (t.dt.second() != 0)).height:
        out.append("stamps off the hour")
    for p in fx.PRICES:
        if frame.filter(pl.col(f"bid_{p}") > pl.col(f"ask_{p}")).height:
            out.append(f"crossed {p} quotes")
    prices = [p for p in fx.FX_SCHEMA if p not in ("open_time", "ticks")]
    if frame.filter(pl.any_horizontal([pl.col(p) <= 0 for p in prices])).height:
        out.append("non-positive prices")
    if frame.filter(t >= HOLDOUT).height:
        out.append("candles inside the forex holdout")
    return out


def path(data_dir: Path | str, pair: str) -> Path:
    return Path(data_dir) / "fx" / "oanda" / f"{pair.upper()}-1h.parquet"


def save(frame: pl.DataFrame, data_dir: Path | str, pair: str) -> Path:
    found = problems(frame)
    if found:
        raise fx.FxError(f"{pair}: not saved: {', '.join(found)}")
    target = path(data_dir, pair)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(
        target, lambda tmp: frame.select(list(fx.FX_SCHEMA)).sort("open_time").write_parquet(tmp)
    )
    return target


def load(data_dir: Path | str, pair: str) -> pl.DataFrame:
    target = path(data_dir, pair)
    if not target.exists():
        raise fx.FxError(f"no {pair.upper()} hourly data; run kestrel ingest-fx-hourly")
    return pl.read_parquet(target)
