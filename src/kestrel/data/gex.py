"""S&P 500 dealer gamma (SqueezeMetrics' GEX), for the dealer-gamma study (P7).

SqueezeMetrics publishes a free daily file (date, price, dix, gex) a few hours after each
US close: ``gex`` is their estimate, in dollars, of options dealers' gamma exposure on S&P
500 options; negative means dealers are short gamma. It is a model, not a measurement, and
its history before 2017 was computed afterwards (note dealer-gamma-and-the-nasdaq-intraday-rule).

Stored once, as downloaded, under ``<data>/indices/gex/`` with its download time and
SHA-256, never overwritten: a later download is a different file. For personal research;
never committed or published. Problems are reported, never repaired.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from kestrel.atomic import write_atomically

URL = "https://squeezemetrics.com/monitor/static/DIX.csv"
USER_AGENT = "kestrel-research"
HEADER = ("date", "price", "dix", "gex")


class GexError(ValueError):
    """The file is malformed: reported, never repaired."""


def fetch(http: httpx.Client) -> bytes:
    """The file's bytes, as served (stored and hashed as they are: it has CRLF line ends)."""
    response = http.get(URL, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.content


def parse(content: bytes | str) -> pl.DataFrame:
    """``date`` and ``gex``, one row a trading day, in date order."""
    text = content.decode() if isinstance(content, bytes) else content
    lines = [x for x in text.strip().splitlines() if x.strip()]
    if not lines or tuple(c.strip() for c in lines[0].split(",")) != HEADER:
        raise GexError(f"unexpected header: {lines[0] if lines else '(empty)'!r}")
    rows: list[tuple[date, float]] = []
    for k, line in enumerate(lines[1:], start=2):
        cells = line.split(",")
        if len(cells) != len(HEADER):
            raise GexError(f"line {k}: {len(cells)} fields")
        try:
            rows.append((date.fromisoformat(cells[0].strip()), float(cells[3])))
        except ValueError as e:
            raise GexError(f"line {k}: {e}") from None
    frame = pl.DataFrame(rows, schema={"date": pl.Date, "gex": pl.Float64}, orient="row")
    if frame["date"].n_unique() != frame.height:
        raise GexError("duplicate dates")
    if not frame["date"].is_sorted():
        raise GexError("dates out of order")
    return frame


def folder(data_dir: Path | str) -> Path:
    return Path(data_dir) / "indices" / "gex"


def save(content: bytes, data_dir: Path | str, now: datetime | None = None) -> dict[str, Any]:
    """Store the file's bytes as downloaded, with its metadata; refuse to replace one."""
    frame = parse(content)
    target = folder(data_dir) / "DIX.csv"
    if target.exists():
        raise GexError(f"{target} exists: the study reads the file it first stored")
    target.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "url": URL,
        "downloaded_at": (now or datetime.now(UTC)).isoformat(),
        "sha256": hashlib.sha256(content).hexdigest(),
        "rows": frame.height,
        "first": str(frame["date"].min()),
        "last": str(frame["date"].max()),
    }
    write_atomically(target, lambda tmp: tmp.write_bytes(content))
    write_atomically(target.with_suffix(".json"),
                     lambda tmp: tmp.write_text(json.dumps(meta, indent=2)))  # fmt: skip
    return meta


def load(data_dir: Path | str) -> tuple[pl.DataFrame, dict[str, Any]]:
    """The stored file, checked against its recorded SHA-256."""
    target = folder(data_dir) / "DIX.csv"
    if not target.exists():
        raise GexError("no gamma file: run kestrel ingest-gex")
    content = target.read_bytes()
    meta = json.loads(target.with_suffix(".json").read_text())
    if hashlib.sha256(content).hexdigest() != meta["sha256"]:
        raise GexError(f"{target} changed since it was stored")
    return parse(content), meta
