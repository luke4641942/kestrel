"""OKX's public market data, for the OKX cash-and-carry study (note
cash-and-carry-on-okx-s-retail-perps).

- Daily candles (UTC days) for spot and USDT-margined swaps, from
  ``/api/v5/market/history-candles`` (100 a request, walked backwards). Only confirmed
  (closed) days are kept.
- Funding settlements, from OKX's monthly archive files (``market-data-history`` module 3
  lists them; static.okx.com serves them). The archive starts in September 2021; the API's
  own funding history covers only the last three months, so older funding is not OKX's.

Each instrument is stored whole in ``data/okx/`` and rewritten on each ingest, with the
download date in a sidecar (OKX may revise history; a rewrite is reported, not hidden).
Public endpoints only: no keys. HTTP is injected so tests run offline.
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl

BASE = "https://www.okx.com"
USER_AGENT = "kestrel-research/0.1"
PAUSE = 0.25
"""Seconds between requests (candles: 20 requests per 2 seconds allowed)."""
ARCHIVE_PAUSE = 3.0
MONTH_IN_NAME = re.compile(r"(\d{4}-\d{2})\.zip")

CANDLE_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "open_time": pl.Datetime("us", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
}
FUNDING_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "time": pl.Datetime("us", "UTC"),
    "rate": pl.Float64,
}


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, headers={"User-Agent": USER_AGENT}, timeout=30)


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def _at(ms: str | int) -> datetime:
    return datetime.fromtimestamp(int(ms) / 1000, tz=UTC)


def _ok(response: httpx.Response) -> list[object]:
    response.raise_for_status()
    body = response.json()
    if body.get("code") != "0":
        raise ValueError(f"OKX refused the request: {body.get('msg')}")
    data = body.get("data")
    if not isinstance(data, list):
        raise ValueError("OKX answered without data")
    return data


def daily_candles(
    http: httpx.Client,
    inst: str,
    start: datetime,
    end: datetime,
    sleep: Callable[[float], None] = time.sleep,
) -> pl.DataFrame:
    """Confirmed daily (UTC) candles of ``inst`` with open_time in [start, end)."""
    rows: list[tuple[datetime, float, float, float, float]] = []
    after = _ms(end)
    while True:
        params = {"instId": inst, "bar": "1Dutc", "after": str(after), "limit": "100"}
        data = _ok(http.get("/api/v5/market/history-candles", params=params))
        if not data:
            break
        for c in data:
            assert isinstance(c, list)
            t = _at(c[0])
            if c[8] == "1" and start <= t < end:
                rows.append((t, float(c[1]), float(c[2]), float(c[3]), float(c[4])))
        oldest = min(int(c[0]) for c in data if isinstance(c, list))
        if oldest <= _ms(start) or oldest >= after:
            break
        after = oldest
        sleep(PAUSE)
    frame = pl.DataFrame(rows, schema=CANDLE_SCHEMA, orient="row")
    return frame.unique("open_time").sort("open_time")


def months(first: datetime, last: datetime) -> list[datetime]:
    """The first instant of each month from ``first``'s to ``last``'s."""
    out, m = [], datetime(first.year, first.month, 1, tzinfo=UTC)
    while m <= last:
        out.append(m)
        m = datetime(m.year + (m.month == 12), m.month % 12 + 1, 1, tzinfo=UTC)
    return out


def archive_urls(
    http: httpx.Client,
    family: str,
    first: datetime,
    last: datetime,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, str]:
    """Monthly funding archive files for ``family`` (e.g. BTC-USDT) covering the months
    from ``first`` to ``last``: {"YYYY-MM": url}. Asked 9 months at a time (OKX allows 10)."""
    found: dict[str, str] = {}
    span = months(first, last)
    for i in range(0, len(span), 9):
        lo, hi = span[i], span[min(i + 8, len(span) - 1)]
        params = {
            "module": "3", "instType": "SWAP", "instFamilyList": family,
            "dateAggrType": "monthly", "begin": str(_ms(lo)),
            "end": str(_ms(hi + timedelta(days=27))),
        }  # fmt: skip
        data = _ok(http.get("/api/v5/public/market-data-history", params=params))
        for block in data:
            assert isinstance(block, dict)
            for detail in block.get("details", []):
                for g in detail.get("groupDetails", []):
                    # The month from the file's name: its dateTs is midnight in UTC+8,
                    # which is the previous day in UTC.
                    named = MONTH_IN_NAME.search(str(g.get("filename") or g["url"]))
                    if named is None:
                        raise ValueError(f"OKX archive file without a month: {g}")
                    month = named.group(1)
                    if first.strftime("%Y-%m") <= month <= last.strftime("%Y-%m"):
                        found[month] = str(g["url"])
        sleep(ARCHIVE_PAUSE)
    return found


def parse_funding(content: bytes) -> pl.DataFrame:
    """One archive file (a zip holding instrument_name,funding_rate,funding_time)."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        raw = pl.read_csv(z.read(name), schema_overrides={"funding_rate": pl.Float64})
    return raw.select(
        time=pl.from_epoch(pl.col("funding_time"), time_unit="ms").dt.replace_time_zone("UTC")
        .cast(pl.Datetime("us", "UTC")),
        rate=pl.col("funding_rate"),
    )  # fmt: skip


def funding(
    http: httpx.Client,
    family: str,
    first: datetime,
    last: datetime,
    sleep: Callable[[float], None] = time.sleep,
) -> pl.DataFrame:
    """Every funding settlement in OKX's archive for ``family``'s swap, ``first`` to
    ``last`` (whole months)."""
    frames = [pl.DataFrame(schema=FUNDING_SCHEMA)]
    for _, url in sorted(archive_urls(http, family, first, last, sleep).items()):
        response = http.get(url)
        response.raise_for_status()
        frames.append(parse_funding(response.content))
        sleep(PAUSE)
    return pl.concat(frames).unique("time").sort("time")


# ---------- storage ----------


def path(data_dir: Path | str, kind: str, inst: str) -> Path:
    return Path(data_dir) / "okx" / kind / f"{inst}.parquet"


def save(data_dir: Path | str, kind: str, inst: str, frame: pl.DataFrame) -> str | None:
    """Write ``frame``; returns a note if it changed rows already stored (a revision)."""
    p = path(data_dir, kind, inst)
    p.parent.mkdir(parents=True, exist_ok=True)
    note = None
    if p.exists():
        key = "open_time" if kind == "candles" else "time"
        old = pl.read_parquet(p)
        both = old.join(frame, on=key, how="inner", suffix="_new")
        cols = [c for c in old.columns if c != key]
        changed = both.filter(
            pl.any_horizontal([pl.col(c) != pl.col(f"{c}_new") for c in cols])
        ).height
        if changed:
            note = f"{inst} {kind}: {changed} stored rows revised by OKX"
    frame.write_parquet(p)
    meta = {"downloaded": datetime.now(UTC).isoformat(), "rows": frame.height}
    p.with_suffix(".json").write_text(json.dumps(meta))
    return note


def load(data_dir: Path | str, kind: str, inst: str) -> pl.DataFrame | None:
    p = path(data_dir, kind, inst)
    return pl.read_parquet(p) if p.exists() else None
