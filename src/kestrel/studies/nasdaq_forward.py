"""A forward record of the Nasdaq intraday rule: ``kestrel ix-study forward``.

The frozen note a-forward-record-of-the-nasdaq-intraday-rule runs findings 71's rule
(an-intraday-trend-rule-on-the-nasdaq-before-2020 v1, main settings, NAS100 only) on the
Nasdaq sessions that opened after the note was frozen: data nobody had seen. Nothing is
traded. docs/rules.md (forward records, Luke 2026-12-07): sessions after a note's freeze are
a forward record, not the index holdout; 2025-01-01 to the freeze is read only as warm-up.

One command, run whenever; what it does depends on the record (``<data>/indices/forward/
<note>/record.json``):

1. No record yet: compute the collapse floor (the 5th percentile of the Sharpe over 2,000
   circular block-bootstrapped paths of findings 71's 2007-2019 daily R, each as long as
   the first 252 sessions' calendar days; seed 0) and write it, with the first session and
   both checkpoints' dates, before any forward candle is fetched.
2. Before a checkpoint: say how many sessions have closed. No candle is fetched and no
   result is computed, so nothing is seen early.
3. At 252 sessions (once): the collapse check (information, not a trial). COLLAPSED stops
   the record.
4. At 756 sessions (once): the verdict, one trial in the index pool. HOLDS only if the
   forward Sharpe is above zero and above the always-long control's, and the deflated
   Sharpe of 2007-2019 and the forward window joined (daily R) is at least 95%.

Sessions are counted with kestrel.data.nyse as written at the freeze: an exchange closure
nobody foresaw counts as a session without trading, and is reported.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from kestrel import ix_backtest as ixb
from kestrel.atomic import write_atomically
from kestrel.backtest.intraday import NEW_YORK, IntradayResult, metrics
from kestrel.backtest.ix_runs import IxRunStore
from kestrel.config import Config
from kestrel.data import index_cfd, nyse
from kestrel.research import ResearchStore
from kestrel.validation import decay
from kestrel.validation.deflated import deflated_sharpe, every_pool, format_pools
from kestrel.validation.log import Look, Study, ValidationLog

NOTE = "a-forward-record-of-the-nasdaq-intraday-rule"
KEY = "study:nasdaq-forward"
RULE_NOTE = ixb.NOTE
RULE_VERSION = 1
COLLAPSE_SESSIONS = 252
VERDICT_SESSIONS = 756
PATHS = 2_000
SEED = 0
SEEDS = 200
"""Random-direction runs reported at the verdict (not trials)."""

Fetch = Callable[[datetime, datetime], pl.DataFrame]
"""(start, stop) -> OANDA NAS100 5-minute candles in [start, stop)."""


# ---------- the calendar ----------


def first_session(frozen_at: datetime) -> date:
    """The first NYSE session whose 09:30 New York open is after the freeze."""
    d = frozen_at.astimezone(NEW_YORK).date()
    while True:
        opens = datetime.combine(d, index_cfd.SESSION_OPEN, NEW_YORK)
        if nyse.is_open(d) and opens > frozen_at:
            return d
        d += timedelta(days=1)


def nth_session(first: date, n: int) -> date:
    """The date of the ``n``th NYSE session counting ``first`` as the first."""
    d, k = first, 0
    while True:
        if nyse.is_open(d):
            k += 1
            if k == n:
                return d
        d += timedelta(days=1)


def closed_sessions(first: date, now: datetime) -> int:
    """Sessions from ``first`` whose New York day has ended by ``now``."""
    d, k = first, 0
    while datetime.combine(d + timedelta(days=1), datetime.min.time(), NEW_YORK) <= now:
        k += nyse.is_open(d)
        d += timedelta(days=1)
    return k


def calendar_days(first: date, last: date) -> int:
    return (last - first).days + 1


# ---------- daily R ----------


def daily_r(exit_days: list[date], rs: list[float], first: date, last: date) -> list[float]:
    """R summed by exit day, over every calendar day from ``first`` to ``last``."""
    by_day: dict[date, float] = {}
    for d, r in zip(exit_days, rs, strict=True):
        by_day[d] = by_day.get(d, 0.0) + r
    return [by_day.get(first + timedelta(days=k), 0.0) for k in range(calendar_days(first, last))]


def reference_run(data_dir: Path | str) -> dict[str, Any]:
    run = ixb._saved(data_dir, ixb.VERDICT, RULE_VERSION)
    if run is None:
        raise ValueError(f"findings 71's verdict run ({RULE_NOTE} v{RULE_VERSION}) is not saved")
    return run


def reference_daily_r(data_dir: Path | str) -> list[float]:
    """Findings 71's NAS100 2007-2019 run as daily R."""
    run_id = reference_run(data_dir)["id"]
    t = pl.read_parquet(IxRunStore(data_dir).root / run_id / "trades.parquet")
    exits = [x.astimezone(NEW_YORK).date() for x in t["exit_time"].to_list()]
    return daily_r(exits, t["r"].to_list(), ixb.VERDICT.start, ixb.VERDICT.end)


def result_daily_r(result: IntradayResult, first: date, last: date) -> list[float]:
    exits = [t.exit_time.astimezone(NEW_YORK).date() for t in result.trades]
    return daily_r(exits, [t.r for t in result.trades], first, last)


def moments(xs: list[float]) -> tuple[float, float]:
    s = pl.Series(xs)
    return float(s.skew() or 0.0), float(s.kurtosis(fisher=False) or 3.0)


# ---------- the record ----------


def folder(data_dir: Path | str) -> Path:
    return Path(data_dir) / "indices" / "forward" / NOTE


def record_path(data_dir: Path | str) -> Path:
    return folder(data_dir) / "record.json"


def candles_path(data_dir: Path | str) -> Path:
    return folder(data_dir) / f"{ixb.NAS}-5m.parquet"


def load_record(data_dir: Path | str) -> dict[str, Any] | None:
    p = record_path(data_dir)
    return json.loads(p.read_text()) if p.exists() else None


def _write(data_dir: Path | str, record: dict[str, Any]) -> None:
    p = record_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(p, lambda tmp: tmp.write_text(json.dumps(record, indent=2, default=str)))


def _gate(store: ResearchStore) -> tuple[int, datetime]:
    _, note = store.require_testable(NOTE)
    if note.implementation != KEY:
        raise ValueError(f"{NOTE} names {note.implementation}, not {KEY}")
    if note.frozen_at is None:
        raise ValueError(f"{NOTE} is not frozen")
    return note.version, datetime.fromisoformat(note.frozen_at)


def start_record(store: ResearchStore, data_dir: Path | str,
                 now: datetime) -> dict[str, Any]:  # fmt: skip
    """Write the floor and the dates, before any forward candle exists here."""
    version, frozen_at = _gate(store)
    if candles_path(data_dir).exists():
        raise ValueError("forward candles exist before the floor was recorded; refusing")
    first = first_session(frozen_at)
    collapse_last = nth_session(first, COLLAPSE_SESSIONS)
    days = calendar_days(first, collapse_last)
    floor, median = decay.sharpe_band(reference_daily_r(data_dir), days, resamples=PATHS,
                                      seed=SEED)  # fmt: skip
    record = {
        "note": NOTE, "version": version, "frozen_at": frozen_at.isoformat(),
        "rule": {"note": RULE_NOTE, "version": RULE_VERSION,
                 "reference_run": reference_run(data_dir)["id"]},
        "first_session": str(first),
        "collapse": {"sessions": COLLAPSE_SESSIONS, "last_session": str(collapse_last),
                     "days": days, "floor": floor, "median": median, "paths": PATHS,
                     "seed": SEED},
        "verdict": {"sessions": VERDICT_SESSIONS,
                    "last_session": str(nth_session(first, VERDICT_SESSIONS))},
        "recorded_at": now.isoformat(),
        "results": {},
    }  # fmt: skip
    _write(data_dir, record)
    return record


# ---------- the forward run ----------


def fetch_candles(data_dir: Path | str, fetch: Fetch, first: date, last: date) -> pl.DataFrame:
    """The forward window's candles (with the warm-up before it), fetched and stored apart
    from the research store; integrity errors refuse, gaps are reported."""
    start = datetime.combine(first - ixb.WARMUP, datetime.min.time(), NEW_YORK).astimezone(UTC)
    stop = datetime.combine(last + timedelta(days=1), datetime.min.time(),
                            NEW_YORK).astimezone(UTC)  # fmt: skip
    frame = fetch(start, stop).filter(pl.col("open_time") < stop)
    found = index_cfd.problems(frame, stop)
    if found:
        raise ValueError(f"forward candles not saved: {', '.join(found)}")
    target = candles_path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(target, lambda tmp: frame.sort("open_time").write_parquet(tmp))
    return frame.sort("open_time")


def forward_spec(first: date, last: date) -> ixb.Spec:
    return ixb.Spec("forward", ixb.NAS, first, last)


def simulate(bars: pl.DataFrame, first: date, last: date,
             seed: int | None = None) -> IntradayResult:  # fmt: skip
    stop = datetime.combine(last + timedelta(days=1), datetime.min.time(), NEW_YORK)
    bars = bars.filter(pl.col("open_time") < stop.astimezone(UTC))
    return ixb.simulate(bars, forward_spec(first, last), seed=seed)


def missing_sessions(bars: pl.DataFrame, first: date, last: date) -> list[str]:
    """NYSE sessions in the window without their 09:30 candle (no signal that day)."""
    stamps = set(bars["open_time"].to_list())
    out, d = [], first
    while d <= last:
        opens = datetime.combine(d, index_cfd.SESSION_OPEN, NEW_YORK).astimezone(UTC)
        if nyse.is_open(d) and opens not in stamps:
            out.append(str(d))
        d += timedelta(days=1)
    return out


def reproduces(data_dir: Path | str, config: Config) -> bool:
    """Findings 71's verdict run, run again from today's code: same trades and total R."""
    saved = reference_run(data_dir)
    again = ixb.simulate(ixb.load_bars(data_dir, config, ixb.VERDICT), ixb.VERDICT)
    m = metrics(again)
    return bool(m.trades == saved["metrics"]["trades"]
                and abs(m.total_r - saved["metrics"]["total_r"]) < 1e-9)  # fmt: skip


@dataclass(frozen=True)
class Window:
    first: date
    last: date
    trades: int
    total_r: float
    sharpe: float
    """Of the forward daily R."""
    equity_sharpe: float
    control_sharpe: float
    max_drawdown: float
    break_even: float | None
    years: dict[int, tuple[int, float]]
    missing: list[str]
    counts: dict[str, int]


def window(result: IntradayResult, bars: pl.DataFrame, first: date, last: date) -> Window:
    m = metrics(result)
    d = ixb.detail(result, forward_spec(first, last))
    return Window(
        first, last, m.trades, m.total_r,
        decay.sharpe(result_daily_r(result, first, last)),
        m.sharpe, d.control_sharpe, m.max_drawdown, d.break_even, d.years,
        missing_sessions(bars, first, last), dict(result.counts),
    )  # fmt: skip


def collapse_check(record: dict[str, Any], w: Window) -> dict[str, Any]:
    floor = record["collapse"]["floor"]
    word = "COLLAPSED" if w.sharpe < floor else "CONTINUES"
    return {"word": word, "floor": floor, **asdict(w)}


def verdict_of(w: Window, joined_dsr: float | None) -> tuple[str, list[str]]:
    failed = []
    if not (w.equity_sharpe > 0 and w.equity_sharpe > w.control_sharpe):
        failed.append("1. forward Sharpe above zero and above the always-long control's")
    if joined_dsr is None or joined_dsr < 0.95:
        failed.append("2. deflated Sharpe of 2007-2019 and the forward window at least 95%")
    return ("HOLDS" if not failed else "FAILS"), failed


def _all_runs(data_dir: Path | str) -> list[dict[str, Any]]:
    return ixb._all_runs(data_dir)


def step(store: ResearchStore, data_dir: Path | str, config: Config, fetch: Fetch | None,
         now: datetime) -> str:  # fmt: skip
    """Do whatever the record is due for, and report it."""
    record = load_record(data_dir)
    if record is None:
        record = start_record(store, data_dir, now)
        c = record["collapse"]
        return (
            f"Forward record started for {NOTE}: first session {record['first_session']}.\n"
            f"Collapse floor (5th percentile of {c['paths']:,} paths of {c['days']} days from "
            f"findings 71's 2007-2019 daily R): Sharpe {c['floor']:.2f} (median "
            f"{c['median']:.2f}).\nCollapse check at session {c['sessions']} "
            f"({c['last_session']}); verdict at session {record['verdict']['sessions']} "
            f"({record['verdict']['last_session']}). Nothing fetched."
        )
    version, _ = _gate(store)
    if record["version"] != version:
        raise ValueError(f"the record is for v{record['version']}, the note is v{version}")
    first = date.fromisoformat(record["first_session"])
    done = closed_sessions(first, now)
    results = record["results"]
    if "collapse" in results and results["collapse"]["word"] == "COLLAPSED":
        return f"The record stopped at the collapse check ({results['collapse']['last']})."
    due = None
    if "collapse" not in results and done >= COLLAPSE_SESSIONS:
        due = "collapse"
    elif "collapse" in results and "verdict" not in results and done >= VERDICT_SESSIONS:
        due = "verdict"
    if due is None:
        if "verdict" in results:
            return f"The record is complete: {results['verdict']['word']}."
        nxt = "verdict" if "collapse" in results else "collapse"
        return (f"{done} sessions closed since {first}; nothing is due. Next: the {nxt} at "
                f"session {record[nxt]['sessions']} ({record[nxt]['last_session']}). "
                "Nothing fetched, nothing computed.")  # fmt: skip
    if fetch is None:
        raise ValueError(f"the {due} is due: it needs OANDA candles (KESTREL_OANDA_TOKEN)")
    last = date.fromisoformat(record[due]["last_session"])
    bars = fetch_candles(data_dir, fetch, first, last)
    result = simulate(bars, first, last)
    w = window(result, bars, first, last)
    same = reproduces(data_dir, config)
    if due == "collapse":
        results["collapse"] = {**collapse_check(record, w), "reproduces": same,
                               "at": now.isoformat()}  # fmt: skip
        _write(data_dir, record)
        return report_collapse(results["collapse"])
    joined = reference_daily_r(data_dir) + result_daily_r(result, first, last)
    joined_sharpe = decay.sharpe(joined)
    skew, kurt = moments(joined)
    study = Study(
        kind="forward-record", strategy=KEY, symbol=ixb.NAS, interval="5m",
        start=str(first), end=str(last), looks=[Look({"forward": 1}, joined_sharpe)],
        verdict="pending",
        detail={"note": NOTE, "version": version, "joined_days": len(joined)},
        market="indices",
    )  # fmt: skip
    this = {"id": "pending", "created_at": now.isoformat(), **asdict(study)}
    pools = every_pool(_all_runs(data_dir), [*ValidationLog(data_dir).studies(), this])
    dsr = deflated_sharpe(joined_sharpe, len(joined), skew, kurt, pools["indices"])
    word, failed = verdict_of(w, dsr)
    randoms = [simulate(bars, first, last, seed=k).total_r for k in range(SEEDS)]
    beaten = sum(1 for x in randoms if w.total_r > x)
    ValidationLog(data_dir).save(Study(
        **{**asdict(study), "looks": study.looks, "verdict": word,
           "detail": {**study.detail, "joined_sharpe": joined_sharpe, "dsr": dsr,
                      "failed": failed, **asdict(w), "random_beaten": beaten}},
    ))  # fmt: skip
    results["verdict"] = {"word": word, "failed": failed, "joined_sharpe": joined_sharpe,
                          "dsr": dsr, "random_beaten": beaten, "reproduces": same,
                          "at": now.isoformat(), **asdict(w)}  # fmt: skip
    _write(data_dir, record)
    store.mark_backtested(NOTE, version)
    return report_verdict(results["verdict"], format_pools(pools, "indices"))


# ---------- reports ----------


def _window_lines(r: dict[str, Any]) -> list[str]:
    be = r["break_even"]
    return [
        f"  {r['first']} to {r['last']}: {r['trades']} trades, total {r['total_r']:+.1f}R; "
        f"Sharpe of daily R {r['sharpe']:.2f}; equity Sharpe {r['equity_sharpe']:.2f} "
        f"(always-long control {r['control_sharpe']:.2f}); max drawdown "
        f"{r['max_drawdown']:.1%}; break-even spread " + (f"{be:.1f}x" if be else "no profit"),
        "  By year (trades, R): "
        + ", ".join(f"{y} {n} {x:+.1f}R" for y, (n, x) in r["years"].items()),
        f"  Sessions without their 09:30 candle: {len(r['missing'])}"
        + (f" ({', '.join(r['missing'][:10])})" if r["missing"] else ""),
        "  Findings 71's verdict run reproduces from today's code: "
        + ("yes" if r["reproduces"] else "NO (disclosed: the code changed)"),
    ]


def report_collapse(r: dict[str, Any]) -> str:
    return "\n".join([
        f"Collapse check ({COLLAPSE_SESSIONS} sessions): {r['word']}",
        *_window_lines(r),
        f"  Floor: Sharpe {r['floor']:.2f}; forward {r['sharpe']:.2f}. Information, not a trial.",
    ])  # fmt: skip


def report_verdict(r: dict[str, Any], pools_line: str) -> str:
    dsr = r["dsr"]
    return "\n".join([
        f"Verdict ({VERDICT_SESSIONS} sessions): {r['word']}",
        *_window_lines(r),
        f"  2007-2019 and the forward window joined: Sharpe {r['joined_sharpe']:.2f}, "
        f"deflated {'n/a' if dsr is None else f'{dsr:.0%}'}",
        f"  Random directions: beats {r['random_beaten']} of {SEEDS} (not trials)",
        *(f"  Failed: {f}" for f in r["failed"]),
        f"  {pools_line}",
        "  Expectation stated in the note: a Sharpe near 0.45 after publication.",
    ])  # fmt: skip
