"""Run the index CFD note (P7): ``kestrel ix-backtest``.

The runs are the frozen note's, declared before any of them (note
an-intraday-trend-rule-on-the-nasdaq-before-2020), each a trial in the index pool:

- ``reproduce``: NAS100 2020-2024 (seen data), compared by year with the published shape;
  first, before anything else may run;
- ``verdict``: NAS100 2007-2019;
- ``indices``: the same rule on SPX500, US30 and US2000, 2007-2019 (reported);
- ``neighbours``: breakout over 6 and 10, ER above 0.35 and 0.45, on the verdict data;
- ``random``: 200 random-direction runs on the verdict data (the test 9 control; not trials);
- ``scorecard``: the note's nine tests, read from the saved runs.

Every run reads candles from 60 days before its start (so the indicators and the noise band
have their history) and trades from its start; data before the index holdout only (the
store refuses anything else). Accounting in USD from 330 (the account); 1% risk; 20x cap.

The always-long control (test 1): each trade's window held long, same units and spread:
a long trade is unchanged, a short one earns the move it bet against. In mid terms a
trade's gross move is ``side x (pnl + spread)``, so the control's P&L is ``side x (pnl +
spread) - spread``.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import polars as pl

from kestrel.atomic import write_atomically
from kestrel.backtest.fx_runs import FxRunStore
from kestrel.backtest.intraday import (
    NEW_YORK,
    IntradayMetrics,
    IntradayResult,
    Sizing,
    calendar_equity,
    metrics,
    random_directions,
    run_intraday,
)
from kestrel.backtest.ix_runs import IxRunStore, intraday_summaries
from kestrel.backtest.runs import RunStore
from kestrel.config import Config
from kestrel.data import index_cfd
from kestrel.research import ResearchStore
from kestrel.strategies import intraday_trend
from kestrel.validation.deflated import deflated_sharpe, every_pool, format_pools
from kestrel.validation.log import ValidationLog

NOTE = "an-intraday-trend-rule-on-the-nasdaq-before-2020"
KEY = "ix:intraday-trend"
CASH = 330.0
RISK = 0.01
LEVERAGE = 20.0
WARMUP = timedelta(days=60)
SEEDS = 200
NAS = "NAS100_USD"


@dataclass(frozen=True)
class Spec:
    run: str
    instrument: str
    start: date
    end: date
    breakout: int = intraday_trend.BREAKOUT
    er: float = intraday_trend.ER_THRESHOLD

    @property
    def params(self) -> dict[str, float]:
        return {"breakout": self.breakout, "er": self.er}


REPRODUCE = Spec("reproduce", NAS, date(2020, 1, 1), date(2024, 12, 31))
VERDICT = Spec("verdict", NAS, date(2007, 1, 1), date(2019, 12, 31))
INDICES = tuple(replace(VERDICT, run="indices", instrument=i)
                for i in ("SPX500_USD", "US30_USD", "US2000_USD"))  # fmt: skip
NEIGHBOURS = (
    replace(VERDICT, run="neighbours", breakout=6),
    replace(VERDICT, run="neighbours", breakout=10),
    replace(VERDICT, run="neighbours", er=0.35),
    replace(VERDICT, run="neighbours", er=0.45),
)
RUNS: dict[str, tuple[Spec, ...]] = {
    "reproduce": (REPRODUCE,),
    "verdict": (VERDICT,),
    "indices": INDICES,
    "neighbours": NEIGHBOURS,
}


# ---------- one simulation ----------


def load_bars(data_dir: Path | str, config: Config, spec: Spec) -> pl.DataFrame:
    if config.indices is None:
        raise ValueError("no [indices] section in the config")
    if spec.instrument not in config.indices.instruments:
        raise ValueError(f"{spec.instrument} is not in the fixed index universe")
    frame = index_cfd.load(data_dir, spec.instrument, config.indices.holdout_start)
    first = datetime.combine(spec.start - WARMUP, datetime.min.time(), NEW_YORK)
    after = datetime.combine(spec.end + timedelta(days=1), datetime.min.time(), NEW_YORK)
    holdout = config.indices.holdout_start
    if spec.end >= holdout.date():
        raise ValueError("the run reaches the index holdout; research stays before it")
    until = min(after.astimezone(UTC), holdout)
    return frame.filter(
        (pl.col("open_time") >= first.astimezone(UTC)) & (pl.col("open_time") < until)
    ).sort("open_time")


def simulate(bars: pl.DataFrame, spec: Spec, seed: int | None = None) -> IntradayResult:
    """The rule on ``bars``: signals from the warm-up on, trades from ``spec.start``.
    ``seed`` replaces each direction with a coin flip (the random-direction control)."""
    sig = intraday_trend.signals(bars, spec.breakout, spec.er)
    local_day = bars.select(
        pl.col("open_time").dt.convert_time_zone("America/New_York").dt.date().alias("d")
    )["d"]
    frame = sig.frame.with_columns(
        pl.when(local_day < spec.start).then(0).otherwise(pl.col("direction")).cast(pl.Int8)
        .alias("direction")
    )  # fmt: skip
    if seed is not None:
        frame = random_directions(frame, seed)
    result = run_intraday(bars, frame, spec.instrument, sizing=Sizing(CASH, RISK, LEVERAGE))
    result.counts.update(sig.counts)
    result.equity = result.equity.filter(pl.col("day") >= spec.start)
    return result


def always_long(result: IntradayResult) -> IntradayResult:
    """Test 1's control: long in every trade's window, same units and spread."""
    trades = [replace(t, side=1, pnl=t.side * (t.pnl + t.spread) - t.spread)
              for t in result.trades]  # fmt: skip
    by_day: dict[date, float] = {}
    for t in trades:
        d = t.exit_time.astimezone(NEW_YORK).date()
        by_day[d] = by_day.get(d, 0.0) + t.pnl
    eq, rows = result.initial_equity, []
    for d in result.equity["day"].to_list():
        eq += by_day.get(d, 0.0)
        rows.append(eq)
    frame = pl.DataFrame({"day": result.equity["day"], "equity": rows},
                         schema={"day": pl.Date, "equity": pl.Float64})  # fmt: skip
    return IntradayResult(result.instrument, result.initial_equity, trades, frame)


def sharpe_between(result: IntradayResult, first: date, until: date) -> float:
    daily = [(d, e) for d, e in calendar_equity(result) if first <= d < until]
    rets = [b / a - 1 for (_, a), (_, b) in pairwise(daily)]
    if len(rets) < 2:
        return math.nan
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - mean) ** 2 for x in rets) / (len(rets) - 1))
    return mean / sd * math.sqrt(365) if sd > 0 else math.nan


@dataclass(frozen=True)
class Detail:
    control_sharpe: float
    windows: list[tuple[int, float, float]]
    """(first year, Sharpe, control's Sharpe) for each 2-year window."""
    years: dict[int, tuple[int, float]]
    """Exit year: (trades, total R)."""
    break_even: float | None
    """How many times the actual spread would wipe out the profit (None: no profit)."""
    spread_paid: float

    @property
    def windows_passed(self) -> int:
        return sum(1 for _, s, c in self.windows if s > 0 and s > c)

    @property
    def years_positive(self) -> int:
        return sum(1 for _, r in self.years.values() if r > 0)


def detail(result: IntradayResult, spec: Spec) -> Detail:
    control = always_long(result)
    cm = metrics(control)
    windows = [
        (y, sharpe_between(result, date(y, 1, 1), date(y + 2, 1, 1)),
         sharpe_between(control, date(y, 1, 1), date(y + 2, 1, 1)))
        for y in range(spec.start.year, spec.end.year)
    ]  # fmt: skip
    years: dict[int, tuple[int, float]] = {}
    for t in result.trades:
        y = t.exit_time.astimezone(NEW_YORK).year
        n, r = years.get(y, (0, 0.0))
        years[y] = (n + 1, r + t.r)
    spread = sum(t.spread for t in result.trades)
    gross = sum(t.pnl + t.spread for t in result.trades)
    break_even = gross / spread if spread > 0 and gross > spread else None
    return Detail(cm.sharpe, windows, dict(sorted(years.items())), break_even, spread)


# ---------- the runs ----------


def _all_runs(data_dir: Path | str) -> list[dict[str, Any]]:
    return [*RunStore(data_dir).summaries(), *FxRunStore(data_dir).summaries(),
            *intraday_summaries(data_dir)]  # fmt: skip


def _saved(data_dir: Path | str, spec: Spec, version: int) -> dict[str, Any] | None:
    for r in IxRunStore(data_dir).summaries():
        if (
            (r.get("research") or {}).get("version") == version
            and (r.get("research") or {}).get("slug") == NOTE
            and r["symbol"] == spec.instrument
            and r["start"] == str(spec.start)
            and r["end"] == str(spec.end)
            and r["params"] == spec.params
        ):
            return r
    return None


def _gate(store: ResearchStore) -> int:
    _, note = store.require_testable(NOTE)
    if note.implementation != KEY:
        raise ValueError(f"{NOTE} names {note.implementation}, not {KEY}")
    return note.version


@dataclass
class Ran:
    spec: Spec
    run_id: str
    metrics: IntradayMetrics
    detail: Detail
    counts: Counter[str]
    dsr: float | None


def run(store: ResearchStore, data_dir: Path | str, config: Config, which: str,
        code: dict[str, Any] | None = None) -> tuple[list[Ran], str]:  # fmt: skip
    """One declared group of runs, saved as trials, with its report."""
    if which not in RUNS:
        raise ValueError(f"no run {which!r}; one of {', '.join(RUNS)}")
    version = _gate(store)
    if which != "reproduce" and _saved(data_dir, REPRODUCE, version) is None:
        raise ValueError("the note runs the reproduction first: kestrel ix-backtest reproduce")
    ran: list[Ran] = []
    for spec in RUNS[which]:
        if _saved(data_dir, spec, version) is not None:
            raise ValueError(f"{spec.instrument} {spec.params} is already saved: the same trial")
        result = simulate(load_bars(data_dir, config, spec), spec)
        m = metrics(result)
        d = detail(result, spec)
        run_id = IxRunStore(data_dir).save(
            result, m, strategy=KEY, params=spec.params, start=str(spec.start),
            end=str(spec.end), research={"slug": NOTE, "version": version}, code=code,
            detail={"run": spec.run, **asdict(d), "windows_passed": d.windows_passed,
                    "years_positive": d.years_positive},
        )  # fmt: skip
        ran.append(Ran(spec, run_id, m, d, result.counts, None))
    store.mark_backtested(NOTE, version)
    pools = every_pool(_all_runs(data_dir), ValidationLog(data_dir).studies())
    for r in ran:
        days, skew, kurt = daily_moments_of(data_dir, r.run_id)
        r.dsr = deflated_sharpe(r.metrics.sharpe if math.isfinite(r.metrics.sharpe) else None,
                                days, skew, kurt, pools["indices"])  # fmt: skip
    return ran, format_runs(ran, format_pools(pools, "indices"))


def daily_moments_of(data_dir: Path | str, run_id: str) -> tuple[int, float, float]:
    meta = json.loads((IxRunStore(data_dir).root / run_id / "run.json").read_text())
    m = meta["metrics"]
    return int(m["days"]), float(m["skew"]), float(m["kurtosis"])


def _r(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:+.1f}R"


def _s(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:.2f}"


def format_runs(ran: list[Ran], pools_line: str) -> str:
    lines: list[str] = []
    for r in ran:
        m, d = r.metrics, r.detail
        lines += [
            f"{r.spec.run}: {r.spec.instrument} {r.spec.start} to {r.spec.end}, breakout "
            f"{r.spec.breakout}, ER above {r.spec.er:.2f}  (run {r.run_id})",
            f"  Trades {m.trades}, total {_r(m.total_r)}, profit factor {m.profit_factor:.2f}, "
            f"win rate {m.win_rate:.0%}, median trade {_r(m.median_r)}",
            f"  Without the best 5% of trades: {_r(m.r_without_best_5pct)}; longest losing "
            f"streak {m.longest_losing_streak}; longest without a new high "
            f"{m.longest_without_high_days} days",
            f"  Sharpe {_s(m.sharpe)} (always-long control {_s(d.control_sharpe)}), max drawdown "
            f"{m.max_drawdown:.1%}, 330 USD to {m.final_equity:,.2f}",
            f"  Deflated Sharpe {'n/a' if r.dsr is None else f'{r.dsr:.0%}'}; break-even spread "
            + (f"{d.break_even:.1f}x" if d.break_even else "no profit"),
            f"  2-year windows above zero and above the control: {d.windows_passed} of "
            f"{len(d.windows)}; years positive {d.years_positive} of {len(d.years)}",
            "  By year (trades, R): "
            + ", ".join(f"{y} {n} {_r(x)}" for y, (n, x) in d.years.items()),
        ]
        if r.counts:
            lines.append("  Counted: " + "; ".join(f"{k} {v}" for k, v in sorted(r.counts.items())))
        lines.append("")
    lines.append(pools_line)
    return "\n".join(lines)


# ---------- the random-direction control (test 9) ----------


def random_control(store: ResearchStore, data_dir: Path | str, config: Config,
                   seeds: int = SEEDS) -> tuple[list[float], str]:  # fmt: skip
    """``seeds`` random-direction runs on the verdict data (not trials), saved apart."""
    _gate(store)
    bars = load_bars(data_dir, config, VERDICT)
    totals = [simulate(bars, VERDICT, seed=k).total_r for k in range(seeds)]
    target = Path(data_dir) / "indices" / "controls" / f"{NOTE}-random.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {"note": NOTE, "seeds": seeds, "measured_at": datetime.now(UTC).isoformat(),
           "total_r": totals}  # fmt: skip
    write_atomically(target, lambda tmp: tmp.write_text(json.dumps(doc, indent=2)))
    ordered = sorted(totals)
    return totals, (
        f"Random directions on {VERDICT.instrument} {VERDICT.start} to {VERDICT.end}: "
        f"{seeds} runs, median {_r(ordered[len(ordered) // 2])}, 95th percentile "
        f"{_r(ordered[int(0.95 * len(ordered)) - 1])}, best {_r(ordered[-1])}. Saved: {target}"
    )


# ---------- the scorecard ----------


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool | None
    """None when its input hasn't been run yet."""
    detail: str


def scorecard(store: ResearchStore, data_dir: Path | str) -> tuple[list[Check], str]:
    version = _gate(store)
    verdict = _saved(data_dir, VERDICT, version)
    if verdict is None:
        raise ValueError("run the verdict first: kestrel ix-backtest verdict")
    m, d = verdict["metrics"], verdict["detail"]
    sharpe = m["sharpe"] if m["sharpe"] is not None else math.nan
    pools = every_pool(_all_runs(data_dir), ValidationLog(data_dir).studies())
    dsr = deflated_sharpe(m["sharpe"], m["days"], m["skew"], m["kurtosis"], pools["indices"])
    neighbours = [_saved(data_dir, n, version) for n in NEIGHBOURS]
    random_file = Path(data_dir) / "indices" / "controls" / f"{NOTE}-random.json"
    randoms = json.loads(random_file.read_text())["total_r"] if random_file.exists() else None
    wins = d["windows_passed"]
    total_windows = len(d["windows"])
    checks = [
        Check("1. Sharpe above zero and above the always-long control's",
              sharpe > 0 and sharpe > d["control_sharpe"],
              f"{_s(sharpe)} vs {_s(d['control_sharpe'])}"),
        Check("2. Deflated Sharpe at least 95% (index pool)", dsr is not None and dsr >= 0.95,
              "n/a" if dsr is None else f"{dsr:.0%} ({pools['indices'].count} trials)"),
        Check("3. More than half the 2-year windows above zero and above the control",
              2 * wins > total_windows, f"{wins} of {total_windows}"),
        Check("4. At least 9 of the 13 years positive", d["years_positive"] >= 9,
              f"{d['years_positive']} of {len(d['years'])}"),
        Check("5. Break-even spread at least 2x", (d["break_even"] or 0) >= 2.0,
              f"{d['break_even']:.1f}x" if d["break_even"] else "no profit"),
        Check("6. At least 30 trades", m["trades"] >= 30, str(m["trades"])),
        Check("7. Max drawdown no worse than -50%", m["max_drawdown"] >= -0.5,
              f"{m['max_drawdown']:.1%}"),
    ]  # fmt: skip
    if any(n is None for n in neighbours):
        checks.append(Check("8. All four neighbours pass test 1", None, "not run yet"))
    else:
        ok = [n is not None and (n["metrics"]["sharpe"] or -1) > 0
              and (n["metrics"]["sharpe"] or -1) > n["detail"]["control_sharpe"]
              for n in neighbours]  # fmt: skip
        checks.append(Check("8. All four neighbours pass test 1", all(ok),
                            f"{sum(ok)} of 4"))  # fmt: skip
    if randoms is None:
        checks.append(Check("9. Total R above 95% of 200 random-direction runs", None,
                            "not run yet"))  # fmt: skip
    else:
        beaten = sum(1 for x in randoms if m["total_r"] > x)
        checks.append(Check("9. Total R above 95% of 200 random-direction runs",
                            beaten >= 0.95 * len(randoms),
                            f"{m['total_r']:+.1f}R beats {beaten} of {len(randoms)}"))  # fmt: skip
    mark = {True: "pass", False: "FAIL", None: "--  "}
    lines = [f"Scorecard: {NOTE} v{version}, verdict run {verdict['id']}", ""]
    lines += [f"  {mark[c.passed]:4}  {c.name}: {c.detail}" for c in checks]
    done = all(c.passed is not None for c in checks)
    verdict_word = ("PASS" if all(c.passed for c in checks) else "FAIL") if done else "INCOMPLETE"
    lines += ["", f"  {format_pools(pools, 'indices')}", f"  Verdict: {verdict_word}"]
    return checks, "\n".join(lines)
