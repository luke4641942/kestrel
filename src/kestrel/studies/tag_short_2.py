"""The Monitoring Tag short on new tags (note shorting-the-monitoring-tag-on-new-tags, v1):
findings 43's rule (kestrel.studies.tag_short), unchanged, on the 14 tag announcements made
since. Hypothetical: a pass is recorded as needs-shorting, never traded. A study, not a trial.

Most windows fall in the holdout year (2025-11 to 2026-10), unread for these coins. The run
reads it once, recorded before any result is shown (``<data>/holdout/<note>.json``, refusing
a second run), with the list of every coin whose holdout-year prices it read: the tagged
coins (spot and perp) and each announcement's spot controls. The volumes of every candidate
coin before each announcement are read too, to pick the controls.

The tags in force before a day come from findings 43's frozen events and removals plus the
tag log (kestrel.data.tags), each coin's latest notice before the day deciding.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.data import funding
from kestrel.data.live import parse_rest
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.data.tags import Notice
from kestrel.studies import tag_short as ts
from kestrel.studies.delisting_short import PERP_VENUE, perp_symbols

SLUG = "shorting-the-monitoring-tag-on-new-tags"
EVENTS: tuple[tuple[date, tuple[str, ...]], ...] = (
    (date(2025, 10, 9), ("WAN",)),
    (date(2025, 12, 1), ("CHESS", "DENT", "DF", "GHST", "SXP")),
    (date(2026, 1, 2), ("ACA", "D", "DATA", "FLOW")),
    (date(2026, 3, 6), ("COS", "DEGO", "FORTH", "FUN", "HOOK", "LRC", "MBOX", "OXT", "WIF")),
    (date(2026, 3, 13), ("ATA", "A2Z", "FIO", "GTC", "NTRN", "PHB", "QI", "RDNT")),
    (date(2026, 4, 14), ("FARM", "HIGH", "MLN", "RESOLV", "SYS", "TRU", "VELODROME")),
    (date(2026, 4, 30), ("NFP", "NOM", "POND", "QUICK", "VIC")),
    (date(2026, 5, 22), ("ALCX", "COOKIE", "DODO", "EPIC", "HEI", "HFT", "STORJ", "SYN", "TLM")),
    (date(2026, 6, 18), ("ACT", "BLUR", "PIVX", "QKC")),
    (date(2026, 7, 3), ("AEUR", "PYR", "SCRT", "VANRY")),
    (date(2026, 7, 24), ("ACX", "LSK", "STX")),
    (date(2026, 8, 11), ("GLMR", "ICX", "MOVR", "RARE", "SOPH")),
    (date(2026, 9, 4), ("AVA", "GNS", "SCR", "TOWNS")),
    (date(2026, 10, 9), ("BICO", "CVC")),
)
"""The note's 14 announcements, exactly as frozen."""
SINCE = datetime(2025, 8, 1, tzinfo=UTC)
"""Enough before the first announcement for its 30-day volumes."""
UNTIL = datetime(2026, 12, 1, tzinfo=UTC)
"""Bars before this: the last window (2026-10-09) ends at 2026-11-09's open."""
FAPI = "https://fapi.binance.com/fapi/v1"


def history(notices: Sequence[Notice]) -> list[tuple[date, str, bool]]:
    """(day, coin, added?) for every tag change: findings 43's frozen events and removals,
    then the log's (later or not, deduplicated)."""
    out = {(d, c, True) for d, coins in ts.EVENTS for c in coins}
    out |= {(d, c, False) for c, d in ts.REMOVED.items()}
    for n in notices:
        day = date.fromisoformat(n.effective)
        out |= {(day, c, True) for c in n.added} | {(day, c, False) for c in n.removed}
    return sorted(out)


def in_force(changes: Sequence[tuple[date, str, bool]]) -> Callable[[date], set[str]]:
    """Coins whose tag is in force before ``day0``: added before it, and not removed by it
    (findings 43's reading: a removal on day 0 counts, an addition on day 0 doesn't)."""

    def tagged(day0: date) -> set[str]:
        state: dict[str, bool] = {}
        for day, coin, added in changes:
            if (added and day < day0) or (not added and day <= day0):
                state[coin] = added
        return {c for c, on in state.items() if on}

    return tagged


def topup_perp(
    http: httpx.Client, data_dir: Path | str, symbol: str, start: date, until: datetime
) -> int:
    """Perp daily bars and funding the monthly archive doesn't have yet (the current month),
    from Binance's public futures API; merged into what is stored, never replacing it."""
    since = datetime(start.year, start.month, start.day, tzinfo=UTC)
    r = http.get(
        f"{FAPI}/klines",
        params={"symbol": symbol, "interval": "1d", "startTime": int(since.timestamp() * 1000),
                "limit": 100},
    )  # fmt: skip
    r.raise_for_status()
    bars = parse_rest(r.json()).filter((pl.col("open_time") + timedelta(days=1)) <= until)
    store = ParquetStore(data_dir, venue=PERP_VENUE)
    if not bars.is_empty():
        first = datetime(start.year, start.month, 1, tzinfo=UTC)
        old = store.read(symbol, Interval.D1, first, until)
        merged = pl.concat([old, bars]).unique("open_time", keep="first").sort("open_time")
        store.write(symbol, Interval.D1, merged)
    f = http.get(
        f"{FAPI}/fundingRate",
        params={"symbol": symbol, "startTime": int(since.timestamp() * 1000), "limit": 1000},
    )
    f.raise_for_status()
    rows = [x for x in f.json() if int(x["fundingTime"]) < until.timestamp() * 1000]
    if rows:
        times = [datetime.fromtimestamp(int(x["fundingTime"]) / 1000, UTC) for x in rows]
        try:
            stored = funding.load(data_dir, symbol)
        except ValueError:
            stored = None
        last: datetime | None = (
            stored["time"].max() if stored is not None and stored.height else None  # type: ignore[assignment]
        )
        hours = []
        for i, t in enumerate(times):
            before = times[i - 1] if i else last
            gap = round((t - before).total_seconds() / 3600) if before is not None else 8
            hours.append(gap if gap in (1, 2, 4, 8) else 8)
        fresh = pl.DataFrame(
            {
                "time": times,
                "interval_hours": hours,
                "rate": [float(x["fundingRate"]) for x in rows],
            }
        ).with_columns(
            pl.col("time").cast(pl.Datetime("us", "UTC")), pl.col("interval_hours").cast(pl.Int16)
        )
        merged = (
            fresh
            if stored is None
            else pl.concat([stored, fresh.select(stored.columns)])
            .unique("time", keep="first")
            .sort("time")
        )
        funding.save(funding.FundingHistory(symbol, merged), data_dir)
    return bars.height


def coins_read(result: ts.TagShortResult) -> list[str]:
    """Every coin whose holdout-year prices the run read: tagged coins and controls."""
    out = {c for _, coins in EVENTS for c in coins}
    for e in result.events:
        out |= {c for c, _ in e.control}
    return sorted(out)


def record(data_dir: Path | str, version: int, result: ts.TagShortResult) -> Path:
    """Written before the result is shown; refuses a second run."""
    target = Path(data_dir) / "holdout" / f"{SLUG}.json"
    if target.exists():
        raise ValueError(f"{SLUG} has already read the holdout; it is used once")
    doc: dict[str, Any] = {
        "research": SLUG,
        "version": version,
        "recorded_at": datetime.now(UTC).isoformat(),
        "kind": "study",
        "study": "short-monitoring-tag-2",
        "verdict": result.verdict,
        "passes": result.verdict == "PROCEED",
        "announcements": len(result.counted),
        "net2": result.nets,
        "gaps": result.gaps,
        "p_net": result.p_net,
        "p_gap": result.p_gap,
        "holdout_coins_read": coins_read(result),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2, default=str)))
    return target


def run(
    perps: Mapping[str, tuple[str, ts.Bars, pl.DataFrame | None]],
    spot: Mapping[str, ts.Bars],
    delisted: Mapping[str, list[date]],
    tiers: Sequence[tuple[float, float]],
    notices: Sequence[Notice],
) -> ts.TagShortResult:
    return ts.run(
        perps, spot, delisted, tiers, UNTIL.date(), events=EVENTS,
        in_force=in_force(history(notices)),
    )  # fmt: skip


def perp_windows() -> dict[str, date]:
    """Each tagged coin's first day of interest (30 days of volume before its day 0)."""
    return {c: d - timedelta(days=ts.VOLUME_DAYS + 1) for d, coins in EVENTS for c in coins}


__all__ = ["EVENTS", "SLUG", "perp_symbols"]
