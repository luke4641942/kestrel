"""Macro data as first published: the OECD's "Short-term economic statistics revisions".

Each monthly *edition* is a snapshot of the Main Economic Indicators as published that month
(dataflow ``OECD.SDD.STES,DSD_STES_REVISIONS@DF_STES_REVISIONS``, editions from 1999-02).
Reading only an edition published before a decision keeps revised data, which knows the
future, out of it: the point-in-time defence for the economic-momentum study (note
does-economic-momentum-pick-currencies).

Three measures for the eight economies of the forex universe: the consumer price index
(``CP``, an index), industrial production (``PRVM``, an index; ``BTE`` industry excluding
construction, or ``C`` manufacturing) and the unemployment rate (``UNEMP``, percent of the
labour force). The euro area is published under the code current at the time (EA18 to
2015-01, EA19 to 2023-03, then EA20), so all three are downloaded and the study picks.

Each edition is fetched with the three years of observations before it, which is all a
12-month change of a year-on-year rate needs. Observations after 2022 are never stored:
the forex holdout starts 2023-01-01 (the macro data isn't market data, but nothing after it
is kept). Duplicate rows are an error, reported, never repaired; an edition the OECD has no
rows for is reported.

Stored as ``<data>/macro/oecd-revisions.parquet``, replaced atomically.
"""

from __future__ import annotations

import io
import time
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

import httpx
import polars as pl

from kestrel.atomic import write_atomically

API = (
    "https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES_REVISIONS@DF_STES_REVISIONS,4.0/"
)
USER_AGENT = "kestrel-research/0.1"
AREAS = ("USA", "EA18", "EA19", "EA20", "JPN", "GBR", "CHE", "CAN", "AUS", "NZL")
MEASURES = ("CP", "PRVM", "UNEMP")
LAST_PERIOD = "2022-12"
"""No observation after the month before the forex holdout is stored."""
YEARS_BEFORE = 3
PAUSE_SECONDS = 1.0
SCHEMA = {
    "edition": pl.String,
    "area": pl.String,
    "freq": pl.String,
    "measure": pl.String,
    "unit": pl.String,
    "activity": pl.String,
    "period": pl.String,
    "value": pl.Float64,
}
KEY = ["edition", "area", "freq", "measure", "unit", "activity", "period"]


class RevisionsError(ValueError):
    """The served data is malformed: reported, never repaired."""


def editions(first: str, last: str) -> list[str]:
    """Every edition (YYYYMM) from ``first`` to ``last``, inclusive."""
    y, m = int(first[:4]), int(first[4:])
    out = []
    while f"{y:04d}{m:02d}" <= last:
        out.append(f"{y:04d}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _sort_key(period: str) -> tuple[int, int]:
    """'2004-01' and '2004-Q1' as (year, month of the period's last month)."""
    y, rest = period[:4], period[5:]
    month = int(rest[1]) * 3 if rest.startswith("Q") else int(rest)
    return int(y), month


def parse(text: str) -> pl.DataFrame:
    """The SDMX CSV of one request, in SCHEMA, observations after LAST_PERIOD dropped."""
    if not text.strip():
        return pl.DataFrame(schema=SCHEMA)
    raw = pl.read_csv(io.StringIO(text), infer_schema=False)
    need = ["EDITION", "REF_AREA", "FREQ", "MEASURE", "UNIT_MEASURE", "ACTIVITY",
            "TIME_PERIOD", "OBS_VALUE"]  # fmt: skip
    missing = [c for c in need if c not in raw.columns]
    if missing:
        raise RevisionsError(f"OECD response without columns {missing}")
    frame = raw.select(
        pl.col("EDITION").alias("edition"),
        pl.col("REF_AREA").alias("area"),
        pl.col("FREQ").alias("freq"),
        pl.col("MEASURE").alias("measure"),
        pl.col("UNIT_MEASURE").alias("unit"),
        pl.col("ACTIVITY").alias("activity"),
        pl.col("TIME_PERIOD").alias("period"),
        pl.col("OBS_VALUE").cast(pl.Float64, strict=False).alias("value"),
    ).drop_nulls("value")
    last = _sort_key(LAST_PERIOD)
    keep = [_sort_key(p) <= last for p in frame["period"].to_list()]
    return frame.filter(pl.Series(keep, dtype=pl.Boolean)) if keep else frame


def url(edition: str) -> str:
    return f"{API}{'+'.join(AREAS)}..{'+'.join(MEASURES)}...{edition}"


def fetch(
    http: httpx.Client,
    wanted: Sequence[str],
    sleep: Callable[[float], None] = time.sleep,
    progress: Callable[[str, int], None] | None = None,
) -> tuple[pl.DataFrame, list[str]]:
    """Every edition in ``wanted`` with its YEARS_BEFORE years of history; the editions the
    OECD had no rows for."""
    parts, empty = [], []
    for i, edition in enumerate(wanted):
        start = f"{int(edition[:4]) - YEARS_BEFORE}-01"
        response = http.get(
            url(edition),
            params={"startPeriod": start},
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/vnd.sdmx.data+csv; charset=utf-8",
            },
        )
        if response.status_code == 404:  # the OECD's "no results"
            empty.append(edition)
        else:
            response.raise_for_status()
            part = parse(response.text)
            if part.is_empty():
                empty.append(edition)
            else:
                bad = part.filter(pl.col("edition") != edition)
                if not bad.is_empty():
                    raise RevisionsError(f"edition {edition} served rows of another edition")
                parts.append(part)
        if progress is not None:
            progress(edition, i + 1)
        if i + 1 < len(wanted):
            sleep(PAUSE_SECONDS)
    frame = pl.concat(parts) if parts else pl.DataFrame(schema=SCHEMA)
    duplicated = frame.filter(frame.select(KEY).is_duplicated())
    if not duplicated.is_empty():
        raise RevisionsError(f"{duplicated.height} duplicate rows, first {duplicated.row(0)}")
    return frame, empty


def path(data_dir: Path | str) -> Path:
    return Path(data_dir) / "macro" / "oecd-revisions.parquet"


def save(frame: pl.DataFrame, data_dir: Path | str) -> Path:
    target = path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: frame.sort(KEY).write_parquet(tmp))
    return target


def load(data_dir: Path | str) -> pl.DataFrame:
    target = path(data_dir)
    if not target.exists():
        raise RevisionsError("no OECD revisions data; run kestrel ingest-oecd-revisions")
    return pl.read_parquet(target)


def month_of(edition: str) -> date:
    return date(int(edition[:4]), int(edition[4:]), 1)
