"""Five-minute index CFD candles from OANDA (bid, ask and mid), for P7 (docs/rules.md, index
CFDs, 2026-12-07).

The same source, token and row layout as the forex candles (``kestrel.data.fx``): each
candle's ``open_time`` is the start of a UTC 5-minute interval; ``open/high/low/close``
are mid, and a buy fills at the ask and a sell at the bid. Only complete candles are kept.
Nothing at or after the index holdout (``[indices] holdout_start``, 2025-01-01) is ever
fetched or stored: the request stops there.

Quality: duplicates, stamps off the 5-minute grid, crossed quotes (bid above ask),
non-positive prices and candles inside the holdout are integrity errors, and an
instrument with any is not saved (reported, never repaired). Missing candles are normal
(nights, weekends, holidays, quiet minutes); ``coverage`` reports, per year, how complete
the New York regular session (09:30 to 16:00, daylight saving followed) is on weekdays,
so a gap is seen before any study reads it.

Stored as ``<data>/indices/oanda/<INSTRUMENT>-5m.parquet``, replaced atomically.
"""

from __future__ import annotations

import time as clock
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.data import fx

FIRST = datetime(2005, 1, 1, tzinfo=UTC)
"""OANDA's 5-minute history for the four indices starts on 2005-01-02/03."""
NEW_YORK = ZoneInfo("America/New_York")
SESSION_OPEN = time(9, 30)
SESSION_CLOSE = time(16, 0)
SESSION_CANDLES = 78
"""5-minute candles from 09:30 to 16:00 New York."""
RETRIES = 5
"""A server error (HTTP 5xx, e.g. a 504 gateway timeout) is retried this many times, waiting
2, 4, 8, 16 and 32 seconds; any other error fails at once."""


def fetch(
    instrument: str,
    http: httpx.Client,
    auth: str,
    stop: datetime,
    start: datetime = FIRST,
    base: str = fx.PRACTICE,
    sleep: Callable[[float], None] = clock.sleep,
) -> pl.DataFrame:
    """Every complete 5-minute candle from ``start`` up to (not including) ``stop``."""
    frames: list[pl.DataFrame] = []
    since, first = start, True
    while since < stop:
        for attempt in range(RETRIES + 1):
            r = http.get(
                f"{base}/v3/instruments/{instrument}/candles",
                params={
                    "price": "MBA",
                    "granularity": "M5",
                    "from": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "count": fx.PAGE,
                    "includeFirst": "true" if first else "false",
                },
                headers={"Authorization": f"Bearer {auth}"},
            )
            if r.status_code < 500 or attempt == RETRIES:
                break
            sleep(2.0 ** (attempt + 1))
        if r.status_code != 200:
            # The body names the problem; the request (and its token) is never echoed.
            raise fx.FxError(f"OANDA {instrument}: HTTP {r.status_code}: {r.text[:200]}")
        body = r.json()
        candles = body.get("candles") if isinstance(body, dict) else None
        if not isinstance(candles, list):
            raise fx.FxError(f"OANDA {instrument}: unexpected reply {str(body)[:120]}")
        frames.append(fx.parse(candles))
        # A page after the first leaves out its first candle (findings 67's paging fix):
        # stop on an empty page or one that doesn't move forward, never on a count.
        if not candles:
            break
        nxt = datetime.fromisoformat(str(candles[-1]["time"])[:19]).replace(tzinfo=UTC)
        if nxt <= since:
            break
        since, first = nxt, False
    frame = pl.concat(frames) if frames else pl.DataFrame(schema=fx.FX_SCHEMA)
    return frame.filter(pl.col("open_time") < stop)


def problems(frame: pl.DataFrame, holdout: datetime) -> list[str]:
    """Integrity errors (an empty list when clean)."""
    out = []
    t = pl.col("open_time")
    if frame.select(t.is_duplicated().any()).item():
        out.append("duplicate candles")
    if frame.filter((t.dt.minute() % 5 != 0) | (t.dt.second() != 0)).height:
        out.append("stamps off the 5-minute grid")
    for p in fx.PRICES:
        if frame.filter(pl.col(f"bid_{p}") > pl.col(f"ask_{p}")).height:
            out.append(f"crossed {p} quotes")
    prices = [p for p in fx.FX_SCHEMA if p not in ("open_time", "ticks")]
    if frame.filter(pl.any_horizontal([pl.col(p) <= 0 for p in prices])).height:
        out.append("non-positive prices")
    if frame.filter(t >= holdout).height:
        out.append("candles inside the index holdout")
    return out


@dataclass(frozen=True)
class YearCoverage:
    year: int
    weekdays: int
    """Weekdays with at least one regular-session candle (holidays have none)."""
    complete: int
    """Of those, days with all 78 session candles."""
    missing: int
    """Session candles missing on the days that traded."""


def coverage(frame: pl.DataFrame) -> list[YearCoverage]:
    """How complete each year's New York regular sessions are (09:30-16:00, local time)."""
    local = frame.select(pl.col("open_time").dt.convert_time_zone("America/New_York").alias("t"))
    session = local.filter(
        (pl.col("t").dt.weekday() <= 5)
        & (pl.col("t").dt.time() >= SESSION_OPEN)
        & (pl.col("t").dt.time() < SESSION_CLOSE)
    )
    days = session.group_by(pl.col("t").dt.date().alias("day")).agg(pl.len().alias("n"))
    out = []
    for (year,), g in sorted(days.group_by(pl.col("day").dt.year()), key=lambda x: x[0]):
        n = g["n"]
        out.append(
            YearCoverage(
                int(year),
                g.height,
                int((n >= SESSION_CANDLES).sum()),
                int((SESSION_CANDLES - n.clip(upper_bound=SESSION_CANDLES)).sum()),
            )
        )
    return out


def path(data_dir: Path | str, instrument: str) -> Path:
    return Path(data_dir) / "indices" / "oanda" / f"{instrument.upper()}-5m.parquet"


def save(frame: pl.DataFrame, data_dir: Path | str, instrument: str, holdout: datetime) -> Path:
    found = problems(frame, holdout)
    if found:
        raise fx.FxError(f"{instrument}: not saved: {', '.join(found)}")
    target = path(data_dir, instrument)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(
        target, lambda tmp: frame.select(list(fx.FX_SCHEMA)).sort("open_time").write_parquet(tmp)
    )
    return target


def load(data_dir: Path | str, instrument: str, holdout: datetime) -> pl.DataFrame:
    """The stored candles, refusing any inside the holdout (a second guard to the fetch)."""
    target = path(data_dir, instrument)
    if not target.exists():
        raise fx.FxError(f"no {instrument.upper()} 5-minute data; run kestrel ingest-indices")
    frame = pl.read_parquet(target)
    if frame.filter(pl.col("open_time") >= holdout).height:
        raise fx.FxError(f"{instrument}: stored candles reach the index holdout; refusing")
    return frame


def session_span(day: datetime) -> tuple[datetime, datetime]:
    """A New York day's regular session in UTC (09:30 to 16:00 local, DST followed)."""
    d = day.date()
    start = datetime.combine(d, SESSION_OPEN, NEW_YORK).astimezone(UTC)
    return start, start + timedelta(hours=6, minutes=30)
