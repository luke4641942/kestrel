"""Binance's Monitoring Tag notices, logged as they appear (append-only).

Binance tags projects it judges at risk of delisting; a user must then pass a quiz to trade
them (findings 43). Its announcements feed lists the notices, mostly in "Latest Binance
News" (catalog 49), sometimes in "Delisting" (161). Each run reads the newest pages of both,
parses every Monitoring Tag title into the coins it adds and removes, and appends notices
not seen before to ``<data>/tags/log.jsonl`` with the time they were first seen. Nothing is
rewritten, so every notice first seen after the log began (2026-12-01) is provably recorded
before anything happened next; older ones are backfilled and marked as such. A title that
mentions the tag but can't be parsed is logged with ``parse_error`` and reported, never
guessed. Titles only: no prices are read here.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from kestrel.data.delistings import LIST_URL, _get

CATALOGS = (49, 161)
STARTED = datetime(2026, 12, 1, tzinfo=UTC)
"""The log began here: notices published earlier are backfilled, not seen live."""
COIN = re.compile(r"\b[A-Z0-9]{1,12}\b")
_END = r"(?=,? (?:and )?(?:Remove|the Seed)|,? and the Seed| on \d{4}-\d{2}-\d{2}|$)"
ADDED = re.compile(r"Monitoring Tag to (?:Include )?(.+?)" + _END)
"""'Include' is sometimes left out (2025-03-07: "Extend the Monitoring Tag to GPS")."""
REMOVED = re.compile(r"Remove the Monitoring Tag for (.+?)" + _END)
ON = re.compile(r" on (\d{4}-\d{2}-\d{2})")


def coins(text: str) -> list[str]:
    return COIN.findall(text.replace(" & ", ", ").replace(" and ", ", "))


@dataclass(frozen=True)
class Notice:
    code: str
    catalog: int
    title: str
    published_at: str
    effective: str
    """The date in the title ("on 2026-11-20"), else the publication date."""
    added: list[str]
    removed: list[str]
    first_seen: str
    backfilled: bool
    parse_error: str | None = None


def parse(code: str, catalog: int, title: str, published: datetime, now: datetime) -> Notice:
    added = [c for m in ADDED.finditer(title) for c in coins(m.group(1))]
    removed = [c for m in REMOVED.finditer(title) for c in coins(m.group(1))]
    on = ON.search(title)
    return Notice(
        code=code,
        catalog=catalog,
        title=title,
        published_at=published.isoformat(),
        effective=on.group(1) if on else published.date().isoformat(),
        added=added,
        removed=removed,
        first_seen=now.isoformat(),
        backfilled=published < STARTED,
        parse_error=None if added or removed else "no coins found in the title",
    )


def recent(
    http: httpx.Client, catalog: int, since: date, page_size: int = 50, pause: float = 0.3
) -> list[tuple[str, str, datetime]]:
    """(code, title, published) of the catalog's articles back to ``since``, newest first."""
    out: list[tuple[str, str, datetime]] = []
    page = 1
    while True:
        params = {"type": 1, "catalogId": catalog, "pageNo": page, "pageSize": page_size}
        catalogs = _get(http, LIST_URL, params).json()["data"]["catalogs"]
        rows: list[dict[str, Any]] = catalogs[0]["articles"] if catalogs else []
        if not rows:
            return out
        for r in rows:
            out.append(
                (
                    str(r["code"]),
                    str(r["title"]).strip(),
                    datetime.fromtimestamp(int(r["releaseDate"]) / 1000, UTC),
                )
            )
        if (
            min(datetime.fromtimestamp(int(r["releaseDate"]) / 1000, UTC) for r in rows).date()
            < since
        ):
            return out
        page += 1
        time.sleep(pause)


def path(data_dir: Path | str) -> Path:
    return Path(data_dir) / "tags" / "log.jsonl"


def load(data_dir: Path | str) -> list[Notice]:
    target = path(data_dir)
    if not target.exists():
        return []
    return [Notice(**json.loads(line)) for line in target.read_text().splitlines() if line]


def ingest(
    http: httpx.Client, data_dir: Path | str, since: date, now: datetime | None = None
) -> list[Notice]:
    """Append the tag notices not yet logged (oldest first); return them."""
    now = now or datetime.now(UTC)
    seen = {n.code for n in load(data_dir)}
    found: dict[str, Notice] = {}
    for catalog in CATALOGS:
        for code, title, published in recent(http, catalog, since):
            if "Monitoring Tag" in title and code not in seen and published.date() >= since:
                found[code] = parse(code, catalog, title, published, now)
    new = sorted(found.values(), key=lambda n: n.published_at)
    if new:
        target = path(data_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a") as f:  # append-only: earlier lines are never rewritten
            for n in new:
                f.write(json.dumps(asdict(n)) + "\n")
    return new
