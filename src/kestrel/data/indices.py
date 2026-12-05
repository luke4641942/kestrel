"""Daily closes of national stock indices, in their own currency, for the month-end fix
study (note do-month-end-hedge-flows-move-currencies-into).

Source: Yahoo Finance's public chart endpoint (no key; a generic client name). Price
indices as published (the NZX 50 is a gross index, disclosed in the note). Index levels are
not revised, so there is no vintage problem. Each close is dated by its exchange's own
trading day (the endpoint's exchange time zone), so "the last close on or before a date"
means the same thing in Tokyo and New York.

Nothing at or after the forex holdout (2023-01-01) is requested or stored. A day the
endpoint serves without a close is counted and left out, never filled; duplicate dates
and non-positive closes are errors and the index is not saved.

Stored as ``<data>/external/index_<CURRENCY>.parquet`` (date, close).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import polars as pl

from kestrel.atomic import write_atomically

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
USER_AGENT = "Mozilla/5.0 (compatible; research client)"
INDICES: dict[str, tuple[str, str]] = {
    "USD": ("^GSPC", "S&P 500"),
    "EUR": ("^STOXX50E", "Euro Stoxx 50"),
    "JPY": ("^N225", "Nikkei 225"),
    "GBP": ("^FTSE", "FTSE 100"),
    "CHF": ("^SSMI", "SMI"),
    "CAD": ("^GSPTSE", "S&P/TSX Composite"),
    "AUD": ("^AXJO", "S&P/ASX 200"),
    "NZD": ("^NZ50", "NZX 50"),
}
"""Each currency's index, fixed by the note."""
WIDER: dict[str, tuple[str, str]] = {
    "NOK": ("OBX.OL", "OBX"),
    "SEK": ("^OMX", "OMX Stockholm 30"),
    "SGD": ("^STI", "Straits Times"),
    "ZAR": ("^J200.JO", "JSE Top 40"),
    "MXN": ("^MXX", "S&P/BMV IPC"),
    "TRY": ("XU100.IS", "BIST 100"),
}
"""The revival's 6 (note the-month-end-hedge-flow-on-13-currencies), fixed by that note."""
ALL = {**INDICES, **WIDER}
FIRST = datetime(2006, 12, 1, tzinfo=UTC)
HOLDOUT = datetime(2023, 1, 1, tzinfo=UTC)
SCHEMA = {"date": pl.Date, "close": pl.Float64}


class IndicesError(ValueError):
    """A reply that can't be read, or data that fails its checks: reported, never repaired."""


def parse(body: object) -> tuple[pl.DataFrame, int]:
    """The chart reply as (date, close) rows by exchange date, and the days without a close."""
    try:
        result = body["chart"]["result"][0]  # type: ignore[index]
        zone = ZoneInfo(result["meta"]["exchangeTimezoneName"])
        stamps = result.get("timestamp") or []
        closes = result["indicators"]["quote"][0]["close"] if stamps else []
    except (KeyError, IndexError, TypeError) as e:
        raise IndicesError(f"unreadable chart reply: {e}") from None
    dates, values, empty = [], [], 0
    for s, c in zip(stamps, closes, strict=True):
        if c is None:
            empty += 1
            continue
        dates.append(datetime.fromtimestamp(s, UTC).astimezone(zone).date())
        values.append(float(c))
    return pl.DataFrame({"date": dates, "close": values}, schema=SCHEMA), empty


def fetch(
    currency: str, http: httpx.Client, start: datetime = FIRST, stop: datetime = HOLDOUT
) -> tuple[pl.DataFrame, int]:
    symbol, _ = ALL[currency]
    r = http.get(
        CHART + symbol,
        params={
            "period1": int(start.timestamp()),
            "period2": int(stop.timestamp()),
            "interval": "1d",
        },
        headers={"User-Agent": USER_AGENT},
    )
    if r.status_code != 200:
        raise IndicesError(f"{symbol}: HTTP {r.status_code}: {r.text[:200]}")
    frame, empty = parse(r.json())
    return frame.filter(pl.col("date") < stop.date()), empty


def problems(frame: pl.DataFrame) -> list[str]:
    out = []
    if frame.select(pl.col("date").is_duplicated().any()).item():
        out.append("duplicate dates")
    if frame.filter(pl.col("close") <= 0).height:
        out.append("non-positive closes")
    if frame.filter(pl.col("date") >= HOLDOUT.date()).height:
        out.append("closes inside the forex holdout")
    return out


def path(data_dir: Path | str, currency: str) -> Path:
    return Path(data_dir) / "external" / f"index_{currency}.parquet"


def save(frame: pl.DataFrame, data_dir: Path | str, currency: str) -> Path:
    found = problems(frame)
    if found:
        raise IndicesError(f"{currency}: not saved: {', '.join(found)}")
    target = path(data_dir, currency)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: frame.sort("date").write_parquet(tmp))
    return target


def load(data_dir: Path | str, currency: str) -> dict[date, float]:
    target = path(data_dir, currency)
    if not target.exists():
        raise IndicesError(f"no {currency} index data; run kestrel ingest-fix-inputs")
    frame = pl.read_parquet(target)
    return dict(zip(frame["date"].to_list(), frame["close"].to_list(), strict=True))
