"""Hypothetical: shorting coins newly given Binance's Monitoring Tag (note
shorting-coins-given-binance-s-monitoring-tag; a study, not a trial; a pass is recorded as
needs-shorting and never traded).

The events are fixed by the frozen note (built from Binance's announcement titles and the
tags' launch article, no prices read): 14 tag-addition announcements, 97 coins, whose 30
days end before the holdout. Day 0 is the announcement's UTC date. Per coin, the USDT-M perp
(XUSDT or 1000XUSDT) is shorted at day 1's open and covered at day 31's open; if the perp
stops trading first, at its last traded close (flagged). Funding, liquidation at 2x (a daily
high 1.45x entry: -45%) and 1x (1.95x: -95%), and costs follow the delisting short
(``kestrel.studies.delisting_short``): C is a round trip at the perp taker fee plus the
coin's spot half-spread band (by its 30-day median quote volume before day 0) on each side;
the test charges 2C.

The control is spot only: per announcement, the 20 coins not tagged that day, not already
tagged and not under a delisting notice, trading on day 1 and day 31, whose 30-day median
daily quote volume before day 0 is nearest (in log terms) the tagged coins' median of the
same. The gap is the tagged coins' mean spot return (day 1's open to day 31's open) less the
control's.

Tests: (1) at least 10 announcements with a counted coin, else INSUFFICIENT; (2) the mean
net at 2x over announcements above zero with bootstrap P >= 90%; (3) the mean gap below
zero with bootstrap P >= 90%. Both needed for PROCEED.
"""

from __future__ import annotations

import dataclasses
import json
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.data import funding
from kestrel.data.binance_vision import UM_KLINES_URL, BinanceVisionClient, Month
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.studies.delisting import share_above_zero
from kestrel.studies.delisting_short import LEVERAGE, PERP_TAKER_FEE, PERP_VENUE, perp_symbols


def _coins(text: str) -> tuple[str, ...]:
    return tuple(text.split())


EVENTS: tuple[tuple[date, tuple[str, ...]], ...] = (
    (date(2023, 7, 26), _coins(
        "AKRO AMB ARK BTS CREAM DREP ELF FTT GFT JASMY LINA LOOM MLN MULTI OAX OMG OOKI PERL "
        "PNT REN SNM SRM TORN VGX WRX YFII")),
    (date(2023, 10, 4), _coins("BETA BOND WTC XEM")),
    (date(2024, 1, 4), _coins("ANT FIRO KP3R MDX MOB REEF VAI XMR ZEC ZEN")),
    (date(2024, 4, 3), _coins("EPX FOR UNFI WAVES WNXM")),
    (date(2024, 7, 1), _coins("BAL CTXC CVP CVX DOCK HARD IRIS MBL POLS SNT SUN")),
    (date(2024, 10, 3), _coins("BLZ CLV KEY PROS VITE")),
    (date(2025, 1, 2), _coins("STMX TROY")),
    (date(2025, 3, 4), _coins("AERGO ALPACA AST BADGER BURGER COMBO NULS STPT UFT VIDT")),
    (date(2025, 3, 7), _coins("GPS")),
    (date(2025, 4, 3), _coins("ARDR BSW FLM LTO NKN PDA PERP VIB VOXEL WING")),
    (date(2025, 5, 7), _coins("ALPHA HIFI LEVER MOVE PORTAL REI")),
    (date(2025, 6, 5), _coins("BIFI FIS KMD MDT")),
    (date(2025, 7, 7), _coins("BAKE IDEX SLF")),
)  # fmt: skip
"""The frozen note's events: (day 0, coins tagged)."""
LAUNCH = date(2023, 7, 26)
REMOVED: dict[str, date] = {
    "MLN": date(2024, 7, 1),
    "ZEN": date(2024, 7, 1),
    "CVX": date(2025, 1, 2),
    "SUN": date(2025, 1, 2),
    "ZEC": date(2025, 7, 9),
    "GPS": date(2025, 10, 9),
    "MBL": date(2025, 10, 9),
}
"""Monitoring Tags removed before the holdout (from the same titles)."""
HOLD_DAYS = 30
VOLUME_DAYS = 30
CONTROL_N = 20
MIN_EVENTS = 10
CONFIDENCE = 0.90
RESAMPLES = 5000
SEED = 0
CFD_FINANCING = 0.05
"""The note's assumed yearly financing on a 2:1 CFD short's notional (the CFD view)."""

Day = dict[str, Any]
"""One daily bar: open, high, close, quote_volume."""
Bars = dict[date, Day]


def by_day(frame: pl.DataFrame) -> Bars:
    return {
        r["open_time"].date(): r
        for r in frame.select("open_time", "open", "high", "close", "quote_volume").iter_rows(
            named=True
        )
    }


def tagged_before(day0: date) -> set[str]:
    """Coins tagged at an earlier announcement whose tag wasn't removed by ``day0``."""
    out: set[str] = set()
    for when, coins in EVENTS:
        if when < day0:
            out.update(c for c in coins if not (c in REMOVED and REMOVED[c] <= day0))
    return out


def traded(bar: Day | None) -> bool:
    return bar is not None and float(bar["quote_volume"]) > 0


def median_volume(bars: Bars, day0: date, need: int = VOLUME_DAYS) -> float | None:
    """The median daily quote volume over the 30 days before day 0, with at least ``need``."""
    vols = [float(bars[d]["quote_volume"]) for k in range(1, VOLUME_DAYS + 1)
            if (d := day0 - timedelta(days=k)) in bars]  # fmt: skip
    return statistics.median(vols) if len(vols) >= need and vols else None


def band(volume: float | None, tiers: Sequence[tuple[float, float]]) -> float:
    """The half-spread band (fraction) for a 30-day median volume; the widest when unknown."""
    widest = max(b for _, b in tiers)
    if volume is None:
        return widest
    for floor, half in sorted(tiers, reverse=True):
        if volume >= floor:
            return half
    return widest


@dataclass(frozen=True)
class TagShort:
    coin: str
    announced: date
    perp: str
    short_return: float
    funding: float
    worst_rise: float
    round_trip: float
    nights: int
    flag: str | None = None

    def net(self, leverage: int) -> float:
        trigger, loss = LEVERAGE[leverage]
        made = loss if 1 + self.worst_rise >= trigger else self.short_return
        return made + self.funding

    def liquidated(self, leverage: int) -> bool:
        return 1 + self.worst_rise >= LEVERAGE[leverage][0]

    def cfd(self) -> float:
        """2:1 CFD view: no funding, the assumed financing instead, 2C."""
        trigger, loss = LEVERAGE[2]
        made = loss if 1 + self.worst_rise >= trigger else self.short_return
        return made - CFD_FINANCING * self.nights / 365 - 2 * self.round_trip


def _midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def short_window(
    coin: str,
    day0: date,
    perp_symbol: str,
    perp: Bars,
    rates: pl.DataFrame | None,
    half_spread: float,
) -> TagShort | str:
    """One coin's short from day 1's open to day 31's open, or why it doesn't count."""
    day1, exit_day = day0 + timedelta(days=1), day0 + timedelta(days=HOLD_DAYS + 1)
    first = perp.get(day1)
    if not traded(first):
        return f"{coin} ({day0}): {perp_symbol} didn't trade on day 1"
    assert first is not None
    flag = None
    if traded(perp.get(exit_day)):
        exit_price, end = float(perp[exit_day]["open"]), _midnight(exit_day)
        held = [d for d in perp if day1 <= d < exit_day]
    else:
        last = max(d for d in perp if day1 <= d < exit_day and traded(perp[d]))
        exit_price, end = float(perp[last]["close"]), _midnight(last) + timedelta(days=1)
        held = [d for d in perp if day1 <= d <= last]
        flag = f"perp stopped: covered at {last}'s close"
    entry = float(first["open"])
    worst = max(float(perp[d]["high"]) for d in held) / entry - 1
    received = 0.0
    if rates is None or rates.is_empty():
        flag = (flag + "; " if flag else "") + "no funding history: counted as zero"
    else:
        start = _midnight(day1)
        received = float(
            rates.filter((pl.col("time") > start) & (pl.col("time") <= end))["rate"].sum()
        )
    return TagShort(
        coin=coin,
        announced=day0,
        perp=perp_symbol,
        short_return=(entry - exit_price) / entry,
        funding=received,
        worst_rise=worst,
        round_trip=2 * (PERP_TAKER_FEE + half_spread),
        nights=(end - _midnight(day1)).days,
        flag=flag,
    )


def spot_return(bars: Bars, day0: date) -> tuple[float, str | None] | None:
    """Day 1's open to day 31's open (or the last traded close before it, flagged)."""
    day1, exit_day = day0 + timedelta(days=1), day0 + timedelta(days=HOLD_DAYS + 1)
    if not traded(bars.get(day1)):
        return None
    entry = float(bars[day1]["open"])
    if traded(bars.get(exit_day)):
        return float(bars[exit_day]["open"]) / entry - 1, None
    last = max(d for d in bars if day1 <= d < exit_day and traded(bars[d]))
    return float(bars[last]["close"]) / entry - 1, f"spot stopped: {last}'s close"


def day0_move(bars: Bars, day0: date) -> float | None:
    bar = bars.get(day0)
    return None if not traded(bar) else float(bar["close"]) / float(bar["open"]) - 1  # type: ignore[index]


def control(
    day0: date,
    target: float,
    candidates: Mapping[str, Bars],
    excluded: set[str],
    n: int = CONTROL_N,
) -> list[tuple[str, float]]:
    """The ``n`` eligible coins nearest ``target`` in log 30-day median volume (ties by
    name), with their spot returns over the window."""
    day1, exit_day = day0 + timedelta(days=1), day0 + timedelta(days=HOLD_DAYS + 1)
    scored = []
    for coin, bars in candidates.items():
        if coin in excluded or not traded(bars.get(day1)) or not traded(bars.get(exit_day)):
            continue
        v = median_volume(bars, day0)
        if v is None or v <= 0:
            continue
        ret = float(bars[exit_day]["open"]) / float(bars[day1]["open"]) - 1
        scored.append((abs(math.log(v) - math.log(target)), coin, ret))
    scored.sort()
    return [(coin, ret) for _, coin, ret in scored[:n]]


@dataclass(frozen=True)
class EventResult:
    day0: date
    shorts: list[TagShort]
    tagged_spot: list[tuple[str, float]]
    control: list[tuple[str, float]]
    day0_moves: list[float]

    @property
    def net2(self) -> float | None:
        if not self.shorts:
            return None
        return statistics.fmean(s.net(2) - 2 * s.round_trip for s in self.shorts)

    @property
    def net1(self) -> float | None:
        if not self.shorts:
            return None
        return statistics.fmean(s.net(1) - 2 * s.round_trip for s in self.shorts)

    @property
    def gap(self) -> float | None:
        if not self.tagged_spot or not self.control:
            return None
        return statistics.fmean(r for _, r in self.tagged_spot) - statistics.fmean(
            r for _, r in self.control
        )


@dataclass
class TagShortResult:
    events: list[EventResult]
    problems: list[str] = field(default_factory=list)
    later_delisted: list[str] = field(default_factory=list)

    @property
    def counted(self) -> list[EventResult]:
        return [e for e in self.events if e.shorts]

    @property
    def nets(self) -> list[float]:
        return [e.net2 for e in self.counted if e.net2 is not None]

    @property
    def gaps(self) -> list[float]:
        return [g for e in self.events if (g := e.gap) is not None]

    @property
    def p_net(self) -> float | None:
        return share_above_zero(self.nets, RESAMPLES, SEED) if self.nets else None

    @property
    def p_gap(self) -> float | None:
        return share_above_zero([-g for g in self.gaps], RESAMPLES, SEED) if self.gaps else None

    @property
    def test1(self) -> bool:
        return len(self.counted) >= MIN_EVENTS

    @property
    def test2(self) -> bool:
        return (
            bool(self.nets) and statistics.fmean(self.nets) > 0 and (self.p_net or 0) >= CONFIDENCE
        )

    @property
    def test3(self) -> bool:
        return (
            bool(self.gaps) and statistics.fmean(self.gaps) < 0 and (self.p_gap or 0) >= CONFIDENCE
        )

    @property
    def verdict(self) -> str:
        if not self.test1:
            return "INSUFFICIENT"
        return "PROCEED" if self.test2 and self.test3 else "KILL"


def run(
    perps: Mapping[str, tuple[str, Bars, pl.DataFrame | None]],
    spot: Mapping[str, Bars],
    delisted: Mapping[str, list[date]],
    tiers: Sequence[tuple[float, float]],
    holdout: date,
    events: Sequence[tuple[date, tuple[str, ...]]] = EVENTS,
    in_force: Callable[[date], set[str]] = tagged_before,
) -> TagShortResult:
    """``perps``: coin -> (perp symbol, its bars, its funding); ``spot``: every USDT coin's
    spot bars (tagged coins and control candidates); ``delisted``: coin -> delisting
    announcement dates (UTC) before the holdout. ``events`` and ``in_force`` (the tags in
    force before a day) default to findings 43's; ``holdout`` is the date every window must
    end before (the revival note passes the end of its data)."""
    out = TagShortResult([])
    for day0, coins in events:
        if day0 + timedelta(days=HOLD_DAYS + 1) >= holdout:
            raise ValueError(f"{day0}'s window reaches the holdout")
        shorts: list[TagShort] = []
        tagged_spot: list[tuple[str, float]] = []
        moves: list[float] = []
        volumes: list[float] = []
        for coin in coins:
            bars = spot.get(coin, {})
            v = median_volume(bars, day0, need=1)
            if v is not None:
                volumes.append(v)
            got = spot_return(bars, day0) if bars else None
            if got is not None:
                tagged_spot.append((coin, got[0]))
                if got[1]:
                    out.problems.append(f"{coin} ({day0}): {got[1]}")
            else:
                out.problems.append(f"{coin} ({day0}): no spot bars on day 1 (left out of the gap)")
            move = day0_move(bars, day0)
            if move is not None:
                moves.append(move)
            if coin not in perps:
                out.problems.append(f"{coin} ({day0}): no perp")
                continue
            symbol, perp, rates = perps[coin]
            measured = short_window(coin, day0, symbol, perp, rates, band(v, tiers))
            if isinstance(measured, str):
                out.problems.append(measured)
            else:
                shorts.append(measured)
            if any(day0 < d < holdout for d in delisted.get(coin, [])):
                out.later_delisted.append(f"{coin} ({day0})")
        excluded = (
            set(coins)
            | in_force(day0)
            | {c for c, ds in delisted.items() if any(d <= day0 for d in ds)}
        )
        ctl = control(day0, statistics.median(volumes), spot, excluded) if volumes else []
        out.events.append(EventResult(day0, shorts, tagged_spot, ctl, moves))
    return out


def format_result(
    r: TagShortResult, events: Sequence[tuple[date, tuple[str, ...]]] = EVENTS
) -> str:
    def pct(x: float | None) -> str:
        return "n/a" if x is None else f"{x:+.2%}"

    def mean(xs: Sequence[float]) -> float | None:
        return statistics.fmean(xs) if xs else None

    mark = {True: "pass", False: "FAIL"}
    shorts = [s for e in r.events for s in e.shorts]
    lines = [
        "Shorting the Monitoring Tag (hypothetical)  ·  USDT-M perps, day 1's open to day 31's "
        "open, before the holdout",
        "",
        f"  {'day 0':<11}{'tagged':>7}{'shorted':>8}{'short':>9}{'funding':>9}{'net 2x':>9}"
        f"{'net 1x':>9}{'spot gap':>10}",
    ]
    for e in r.events:
        n_coins = len(next(c for d, c in events if d == e.day0))
        lines.append(
            f"  {e.day0!s:<11}{n_coins:>7}{len(e.shorts):>8}"
            f"{pct(mean([s.short_return for s in e.shorts])):>9}"
            f"{pct(mean([s.funding for s in e.shorts])):>9}{pct(e.net2):>9}{pct(e.net1):>9}"
            f"{pct(e.gap):>10}"
        )
    p_net = "n/a" if r.p_net is None else f"{r.p_net:.0%}"
    p_gap = "n/a" if r.p_gap is None else f"{r.p_gap:.0%}"
    lines += [
        "",
        f"  1. Announcements with a shorted coin: {len(r.counted)} ({MIN_EVENTS} needed): "
        f"{mark[r.test1]}",
        f"  2. Net at 2x, mean over announcements {pct(mean(r.nets))}, P(> 0) {p_net} "
        f"(90% needed): {mark[r.test2]}",
        f"  3. Tagged less control (spot), mean {pct(mean(r.gaps))}, P(< 0) {p_gap} "
        f"(90% needed): {mark[r.test3]}",
        "",
        f"  Verdict: {r.verdict}",
        "",
        "  Reported, deciding nothing:",
    ]
    rest = [x for e in r.counted if e.day0 != LAUNCH and (x := e.net2) is not None]
    gaps_rest = [g for e in r.events if e.day0 != LAUNCH and (g := e.gap) is not None]
    net1 = mean([x for e in r.counted if (x := e.net1) is not None])
    cfd = mean([statistics.fmean(s.cfd() for s in e.shorts) for e in r.counted])
    worst = max((s.worst_rise for s in shorts), default=None)
    liq2, liq1 = sum(s.liquidated(2) for s in shorts), sum(s.liquidated(1) for s in shorts)
    short_mean = mean([s.short_return for s in shorts])
    funding_mean = mean([s.funding for s in shorts])
    trip = mean([s.round_trip for s in shorts])
    day0 = mean([m for e in r.events for m in e.day0_moves])
    lines += [
        f"    Without the launch batch: net 2x {pct(mean(rest))} over {len(rest)}, "
        f"gap {pct(mean(gaps_rest))}",
        f"    At 1x: {pct(net1)}; as a 2:1 CFD (5% a year financing, no funding): {pct(cfd)}",
        f"    Coins shorted {len(shorts)}; liquidated at 2x {liq2}, at 1x {liq1}; "
        f"worst rise {pct(worst)}",
        f"    Per coin: short {pct(short_mean)}, funding {pct(funding_mean)}, round trip "
        f"{pct(trip)}",
        f"    Day 0 (spot, open to close, before entry): {pct(day0)} on average per coin",
        f"    Later announced for delisting before the holdout: {len(r.later_delisted)} of the "
        "shortable coins" + (f" ({', '.join(r.later_delisted)})" if r.later_delisted else ""),
    ]
    flagged = [s for s in shorts if s.flag]
    if flagged:
        lines += ["", "  Flagged:"] + [f"    {s.coin} ({s.announced}): {s.flag}" for s in flagged]
    if r.problems:
        lines += ["", "  Not counted or left out:"] + [f"    {p}" for p in r.problems]
    return "\n".join(lines)


def save(
    r: TagShortResult,
    slug: str,
    report: str,
    data_dir: Path | str,
    commit: str | None,
    name: str = "short-monitoring-tag",
) -> Path:
    doc = {
        "name": name,
        "note": slug,
        "hypothetical": True,
        "measured_at": datetime.now(UTC).isoformat(),
        "commit": commit,
        "verdict": r.verdict,
        "announcements": len(r.counted),
        "mean_net2": statistics.fmean(r.nets) if r.nets else None,
        "p_net2": r.p_net,
        "mean_gap": statistics.fmean(r.gaps) if r.gaps else None,
        "p_gap": r.p_gap,
        "tests": [r.test1, r.test2, r.test3],
        "report": report,
    }
    target = Path(data_dir) / "studies" / f"{name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    return target


# ---------- data ----------


def window_months(day0: date) -> tuple[Month, Month]:
    first = day0 - timedelta(days=VOLUME_DAYS + 1)
    last = day0 + timedelta(days=HOLD_DAYS + 1)
    return Month(first.year, first.month), Month(last.year, last.month)


def ingest_perps(
    data_dir: Path | str,
    http: httpx.Client,
    on_coin: Callable[[str, str], None] | None = None,
    events: Sequence[tuple[date, tuple[str, ...]]] = EVENTS,
) -> dict[tuple[str, date], str | None]:
    """Each tagged coin's perp daily bars and funding over its window (perp bars to the
    binance-um venue; funding merged into any stored history, never replacing it)."""
    store = ParquetStore(data_dir, venue=PERP_VENUE)
    client = BinanceVisionClient(http, base=UM_KLINES_URL)
    found: dict[tuple[str, date], str | None] = {}
    for day0, coins in events:
        start, end = window_months(day0)
        for coin in coins:
            found[(coin, day0)] = None
            for symbol in perp_symbols(coin):
                got = client.fetch_range(symbol, Interval.D1, start, end)
                if not got.frames:
                    continue
                store.write(symbol, Interval.D1, pl.concat(got.frames))
                with suppress(funding.FundingError):
                    fresh = funding.fetch(symbol, start, end, http)
                    with suppress(ValueError):
                        old = funding.load(data_dir, symbol)
                        merged = (
                            pl.concat([old, fresh.frame.select(old.columns)])
                            .unique("time", keep="last")
                            .sort("time")
                        )
                        fresh = dataclasses.replace(fresh, frame=merged)
                    funding.save(fresh, data_dir)
                found[(coin, day0)] = symbol
                break
            if on_coin is not None:
                on_coin(f"{coin} ({day0})", found[(coin, day0)] or "no perp")
    return found


def load_perp(
    data_dir: Path | str,
    coin: str,
    holdout: datetime,
    since: datetime = datetime(2023, 6, 1, tzinfo=UTC),
) -> tuple[str, Bars, pl.DataFrame | None] | None:
    """The coin's stored perp bars (either name) before the holdout, and its funding."""
    store = ParquetStore(data_dir, venue=PERP_VENUE)
    for symbol in perp_symbols(coin):
        bars = store.read(symbol, Interval.D1, since, holdout)
        if bars.is_empty():
            continue
        try:
            rates: pl.DataFrame | None = funding.load(data_dir, symbol).filter(
                pl.col("time") < holdout
            )
        except ValueError:
            rates = None
        return symbol, by_day(bars), rates
    return None


def load_spot(
    data_dir: Path | str, holdout: datetime, since: datetime = datetime(2023, 6, 1, tzinfo=UTC)
) -> dict[str, Bars]:
    """Every stored USDT spot coin's daily bars from 2023-06 to the holdout, leaving out the
    pairs the universe excludes (tokenized stocks, leveraged tokens...: the manifest's
    ``excluded``), so none can be a control (found 2026-12-01, findings 51; before June 2026
    no tokenized stock was listed, so findings 43 is unaffected)."""
    store = ParquetStore(data_dir)
    root = Path(data_dir) / "klines" / "venue=binance"
    manifest = Path(data_dir) / "universe" / "1d.json"
    excluded = (
        {e["symbol"] for e in json.loads(manifest.read_text()).get("excluded", [])}
        if manifest.exists()
        else set()
    )
    out: dict[str, Bars] = {}
    for d in sorted(root.glob("symbol=*USDT")):
        symbol = d.name.removeprefix("symbol=")
        if symbol in excluded:
            continue
        bars = store.read(symbol, Interval.D1, since, holdout)
        if not bars.is_empty():
            out[symbol.removesuffix("USDT")] = by_day(bars)
    return out
