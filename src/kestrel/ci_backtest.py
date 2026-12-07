"""Run the crypto intraday note: ``kestrel ci-backtest``.

The runs are the frozen note's (the-nasdaq-intraday-trend-rule-on-btc-and-eth), declared
before any of them, each a trial in the main crypto pool:

- ``main``: BTCUSDT and ETHUSDT, on 5-minute candles and on hourly bars, long only and
  both sides (8 runs), 2020-01-01 to 2025-10-31;
- ``neighbours``: breakout over 6 and 10, ER above 0.35 and 0.45, only for each long-only
  main run that passed test 1 (as the note fixes);
- ``random``: 200 random-entry runs for each main run (the test 9 control; not trials);
- ``scorecard``: the note's nine tests for each main run, read from the saved runs.

The rule and the engine are the Nasdaq note's (kestrel.strategies.intraday_trend,
kestrel.backtest.intraday), with the crypto changes the note fixes:

- Binance spot candles, one price: the bid and ask are the price less and plus the
  configured half-spread, and the taker fee is charged on each fill's notional (the
  engine's ``fee``), so a round trip costs 2 x (fee + half-spread);
- hourly bars are built from the 5-minute candles, anchored at :30 (New York's offset from
  UTC is whole hours, so one bar opens at 09:30 New York); a bar missing any of its twelve
  candles is left out (counted), so no entry fills across it;
- the session's last bar opens at 15:55 (5 minutes) or 15:30 (hourly): the previous close
  C is its close and positions are closed at its open; on an NYSE early close (13:00) at
  12:55 or 12:30. Crypto keeps trading, so the engine is told those days (``flat_by``);
- notional capped at 1x equity (spot), entries under Binance's 5 USDT minimum skipped.

Test 1's benchmark is holding the same coin at the run's average exposure, rebalanced
daily without costs. A fixed share of a coin has that coin's Sharpe, so the comparison is
the coin's daily Sharpe (closes at 00:00 UTC, annualised by 365) over the same days; its
return at that exposure is reported beside it.

Random entries (test 9): for each New York day, as many entries as the rule took that day,
at random closes of the entry window (long for a long-only run, a coin flip of side for a
both-sides run), with the bar's own stop and trail; the engine takes one only when flat,
so a random run can trade a little less (its trade count is reported).
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from kestrel.atomic import write_atomically
from kestrel.backtest.fx_runs import FxRunStore
from kestrel.backtest.intraday import (
    NEW_YORK,
    IntradayMetrics,
    IntradayResult,
    Session,
    Sizing,
    metrics,
    run_intraday,
)
from kestrel.backtest.ix_runs import IxRunStore, intraday_summaries
from kestrel.backtest.runs import RunStore
from kestrel.config import Config
from kestrel.data import nyse
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.ix_backtest import sharpe_between
from kestrel.research import ResearchStore
from kestrel.strategies import intraday_trend
from kestrel.validation.deflated import deflated_sharpe, every_pool, format_pools
from kestrel.validation.log import ValidationLog

NOTE = "the-nasdaq-intraday-trend-rule-on-btc-and-eth"
KEY = "ci:intraday-trend"
CASH = 330.0
RISK = 0.01
LEVERAGE = 1.0
MIN_ORDER = 5.0
START = date(2020, 1, 1)
END = date(2025, 10, 31)
SEEDS = 200
COINS = ("BTCUSDT", "ETHUSDT")
STEPS = {"5m": timedelta(minutes=5), "1h": timedelta(hours=1)}
LAST = {"5m": time(15, 55), "1h": time(15, 30)}
EARLY_LAST = {"5m": time(12, 55), "1h": time(12, 30)}
SPLIT = 2024
"""The prediction: the ETF years (2024 on) against 2020-2023, information only."""


@dataclass(frozen=True)
class Spec:
    symbol: str
    bar: str
    long_only: bool
    breakout: int = intraday_trend.BREAKOUT
    er: float = intraday_trend.ER_THRESHOLD
    run: str = "main"

    @property
    def params(self) -> dict[str, float]:
        return {"breakout": self.breakout, "er": self.er, "long_only": int(self.long_only)}

    @property
    def label(self) -> str:
        sides = "long only" if self.long_only else "both sides"
        return f"{self.symbol} {self.bar} {sides}"

    @property
    def slug(self) -> str:
        return f"{self.symbol}-{self.bar}-{'long' if self.long_only else 'both'}"


MAIN = tuple(
    Spec(coin, bar, long_only)
    for long_only in (True, False)
    for bar in ("5m", "1h")
    for coin in COINS
)


def neighbours_of(spec: Spec) -> tuple[Spec, ...]:
    return (
        replace(spec, run="neighbours", breakout=6),
        replace(spec, run="neighbours", breakout=10),
        replace(spec, run="neighbours", er=0.35),
        replace(spec, run="neighbours", er=0.45),
    )


# ---------- data ----------


def load_candles(data_dir: Path | str, config: Config, symbol: str) -> pl.DataFrame:
    """5-minute candles from the start to the end, before the crypto holdout only."""
    if symbol not in COINS:
        raise ValueError(f"{symbol} is not one of the note's coins")
    holdout = config.backtest.holdout_start
    if holdout.date() <= END:
        raise ValueError("the run reaches the crypto holdout; research stays before it")
    after = datetime.combine(END + timedelta(days=1), time(), NEW_YORK).astimezone(UTC)
    until = min(after, holdout)  # New York's last evening runs past midnight UTC: cut there
    frame = ParquetStore(data_dir).read(symbol, Interval.M5)
    return (
        frame.filter(pl.col("open_time") < until)
        .select("open_time", "open", "high", "low", "close")
        .sort("open_time")
    )


def hourly(candles: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """Hourly bars at :30 from 5-minute candles; bars missing a candle are left out."""
    bars = (
        candles.group_by_dynamic("open_time", every="1h", offset="30m", closed="left", label="left")
        .agg(
            pl.col("open").first(),
            pl.col("high").max(),
            pl.col("low").min(),
            pl.col("close").last(),
            pl.len().alias("n"),
        )
        .sort("open_time")
    )
    partial = bars.filter(pl.col("n") != 12).height
    return bars.filter(pl.col("n") == 12).drop("n"), partial


def with_quotes(bars: pl.DataFrame, half_spread: float) -> pl.DataFrame:
    """Bid and ask columns: the price less and plus the half-spread."""
    return bars.with_columns(
        *[(pl.col(c) * (1 - half_spread)).alias(f"bid_{c}") for c in ("open", "low", "close")],
        *[(pl.col(c) * (1 + half_spread)).alias(f"ask_{c}") for c in ("open", "high", "close")],
    )


def early_exits(bar: str) -> dict[date, time]:
    out: dict[date, time] = {}
    d = START
    while d <= END:
        if nyse.early_close(d):
            out[d] = EARLY_LAST[bar]
        d += timedelta(days=1)
    return out


@dataclass
class Prepared:
    bars: pl.DataFrame
    frame: pl.DataFrame
    """The engine's signal input (direction, stop, trail)."""
    counts: Counter[str]


def prepare(candles: pl.DataFrame, spec: Spec, config: Config) -> Prepared:
    counts: Counter[str] = Counter()
    bars = candles
    if spec.bar == "1h":
        bars, partial = hourly(candles)
        counts["hourly bars left out: a 5-minute candle missing"] = partial
    bars = with_quotes(bars, float(config.costs.half_spread_bps) / 10_000)
    sig = intraday_trend.signals(bars, spec.breakout, spec.er, step=STEPS[spec.bar],
                                 last=LAST[spec.bar])  # fmt: skip
    counts.update(sig.counts)
    frame = sig.frame
    if spec.long_only:
        frame = frame.with_columns(pl.col("direction").clip(0, 1).cast(pl.Int8))
    return Prepared(bars, frame, counts)


def simulate(prep: Prepared, spec: Spec, config: Config,
             frame: pl.DataFrame | None = None) -> IntradayResult:  # fmt: skip
    result = run_intraday(
        prep.bars,
        prep.frame if frame is None else frame,
        spec.symbol,
        Session(flat_at=LAST[spec.bar]),
        Sizing(CASH, RISK, LEVERAGE, MIN_ORDER),
        step=STEPS[spec.bar],
        fee=float(config.costs.taker_fee_bps) / 10_000,
        flat_by=early_exits(spec.bar),
    )
    result.counts.update(prep.counts)
    result.equity = result.equity.filter(pl.col("day") >= START)
    return result


# ---------- the comparison with holding ----------


def coin_closes(data_dir: Path | str, symbol: str) -> dict[date, float]:
    daily = ParquetStore(data_dir).read(symbol, Interval.D1)
    return {
        t.date(): c
        for t, c in zip(daily["open_time"].to_list(), daily["close"].to_list(), strict=True)
        if START - timedelta(days=1) <= t.date() <= END
    }


def holding_sharpe(closes: dict[date, float], first: date, until: date) -> float:
    days = sorted(d for d in closes if first - timedelta(days=1) <= d < until)
    rets = [closes[b] / closes[a] - 1 for a, b in pairwise(days)]
    if len(rets) < 2:
        return math.nan
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - mean) ** 2 for x in rets) / (len(rets) - 1))
    return mean / sd * math.sqrt(365) if sd > 0 else math.nan


def windows() -> list[tuple[date, date]]:
    """Two-year windows starting each January and July that end by the run's end."""
    out: list[tuple[date, date]] = []
    y, m = START.year, 1
    while True:
        first = date(y, m, 1)
        until = date(y + 2, m, 1)
        if until > END + timedelta(days=1):
            return out
        out.append((first, until))
        y, m = (y, 7) if m == 1 else (y + 1, 1)


@dataclass(frozen=True)
class Detail:
    holding_sharpe: float
    exposure: float
    """Average share of equity held (notional over equity, time-weighted)."""
    holding_return: float
    """Holding the coin at that exposure, rebalanced daily, without costs."""
    windows: list[tuple[str, float, float]]
    """(first day, Sharpe, holding's Sharpe) for each 2-year window."""
    years: dict[int, tuple[int, float]]
    """Exit year: (trades, total R)."""
    break_even: float | None
    """How many times the actual costs would wipe out the profit (None: no profit)."""
    costs_paid: float
    cost_r: float
    """Median costs per trade in R."""
    before_split: float
    from_split: float
    """Total R exiting before 2024, and from 2024 (the prediction)."""

    @property
    def windows_passed(self) -> int:
        return sum(1 for _, s, h in self.windows if s > h)

    @property
    def years_positive(self) -> int:
        return sum(1 for _, r in self.years.values() if r > 0)


def detail(result: IntradayResult, closes: dict[date, float]) -> Detail:
    trades = result.trades
    equity, held = result.initial_equity, 0.0
    for t in trades:
        hours = (t.exit_time - t.entry_time).total_seconds() / 3600
        held += t.units * t.entry_price / equity * hours
        equity += t.pnl
    span = (datetime.combine(END + timedelta(days=1), time(), UTC)
            - datetime.combine(START, time(), UTC)).total_seconds() / 3600  # fmt: skip
    exposure = held / span
    days = sorted(closes)
    growth = 1.0
    for a, b in pairwise(days):
        growth *= 1 + exposure * (closes[b] / closes[a] - 1)
    years: dict[int, tuple[int, float]] = {}
    for t in trades:
        y = t.exit_time.astimezone(NEW_YORK).year
        n, r = years.get(y, (0, 0.0))
        years[y] = (n + 1, r + t.r)
    costs = sum(t.spread for t in trades)
    gross = sum(t.pnl + t.spread for t in trades)
    cost_r = [t.spread / (t.units * t.stop_distance) for t in trades]
    end = END + timedelta(days=1)
    return Detail(
        holding_sharpe=holding_sharpe(closes, START, end),
        exposure=exposure,
        holding_return=growth - 1,
        windows=[
            (str(a), sharpe_between(result, a, b), holding_sharpe(closes, a, b))
            for a, b in windows()
        ],
        years=dict(sorted(years.items())),
        break_even=gross / costs if costs > 0 and gross > costs else None,
        costs_paid=costs,
        cost_r=float(np.median(cost_r)) if cost_r else math.nan,
        before_split=sum(t.r for t in trades if t.exit_time.astimezone(NEW_YORK).year < SPLIT),
        from_split=sum(t.r for t in trades if t.exit_time.astimezone(NEW_YORK).year >= SPLIT),
    )


# ---------- the runs ----------


def _all_runs(data_dir: Path | str) -> list[dict[str, Any]]:
    return [*RunStore(data_dir).summaries(), *FxRunStore(data_dir).summaries(),
            *intraday_summaries(data_dir)]  # fmt: skip


def _store(data_dir: Path | str) -> IxRunStore:
    return IxRunStore(data_dir, "crypto")


def saved(data_dir: Path | str, spec: Spec, version: int) -> dict[str, Any] | None:
    for r in _store(data_dir).summaries():
        if (
            (r.get("research") or {}).get("version") == version
            and (r.get("research") or {}).get("slug") == NOTE
            and r["symbol"] == spec.symbol
            and r["interval"] == spec.bar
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
    dsr: float | None = None


def specs_for(data_dir: Path | str, which: str, version: int) -> tuple[Spec, ...]:
    if which == "main":
        return MAIN
    if which != "neighbours":
        raise ValueError(f"no run {which!r}; one of main, neighbours, random, scorecard")
    out: list[Spec] = []
    for spec in MAIN:
        if not spec.long_only:
            continue
        found = saved(data_dir, spec, version)
        if found is None:
            raise ValueError("run the main runs first: kestrel ci-backtest main")
        if passes_test_1(found):
            out.extend(neighbours_of(spec))
    return tuple(out)


def passes_test_1(run: dict[str, Any]) -> bool:
    sharpe = run["metrics"]["sharpe"]
    return sharpe is not None and sharpe > run["detail"]["holding_sharpe"]


def run(store: ResearchStore, data_dir: Path | str, config: Config, which: str,
        code: dict[str, Any] | None = None) -> tuple[list[Ran], str]:  # fmt: skip
    """One declared group of runs, saved as trials, with its report."""
    version = _gate(store)
    specs = specs_for(data_dir, which, version)
    if not specs:
        return [], "No neighbours to run: no long-only main run passed test 1 (the note's rule)."
    for spec in specs:
        if saved(data_dir, spec, version) is not None:
            raise ValueError(f"{spec.label} {spec.params} is already saved: the same trial")
    ran: list[Ran] = []
    candles: dict[str, pl.DataFrame] = {}
    for spec in specs:
        if spec.symbol not in candles:
            candles[spec.symbol] = load_candles(data_dir, config, spec.symbol)
        result = simulate(prepare(candles[spec.symbol], spec, config), spec, config)
        m = metrics(result)
        d = detail(result, coin_closes(data_dir, spec.symbol))
        run_id = _store(data_dir).save(
            result, m, strategy=KEY, params=spec.params, start=str(START), end=str(END),
            research={"slug": NOTE, "version": version}, code=code, interval=spec.bar,
            detail={"run": spec.run, **asdict(d), "windows_passed": d.windows_passed,
                    "years_positive": d.years_positive},
        )  # fmt: skip
        ran.append(Ran(spec, run_id, m, d, result.counts))
    store.mark_backtested(NOTE, version)
    pools = every_pool(_all_runs(data_dir), ValidationLog(data_dir).studies())
    for r in ran:
        meta = json.loads((_store(data_dir).root / r.run_id / "run.json").read_text())
        mm = meta["metrics"]
        r.dsr = deflated_sharpe(mm["sharpe"], mm["days"], mm["skew"], mm["kurtosis"],
                                pools["main"])  # fmt: skip
    return ran, format_runs(ran, format_pools(pools, "main"))


def _r(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:+.1f}R"


def _s(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:.2f}"


def format_runs(ran: list[Ran], pools_line: str) -> str:
    lines: list[str] = []
    for r in ran:
        m, d = r.metrics, r.detail
        lines += [
            f"{r.spec.run}: {r.spec.label}, breakout {r.spec.breakout}, ER above "
            f"{r.spec.er:.2f}, {START} to {END}  (run {r.run_id})",
            f"  Trades {m.trades}, total {_r(m.total_r)}, profit factor {m.profit_factor:.2f}, "
            f"win rate {m.win_rate:.0%}, median trade {_r(m.median_r)}; costs a median "
            f"{d.cost_r:.2f}R a trade",
            f"  Without the best 5% of trades: {_r(m.r_without_best_5pct)}; longest losing "
            f"streak {m.longest_losing_streak}; longest without a new high "
            f"{m.longest_without_high_days} days",
            f"  Sharpe {_s(m.sharpe)} against holding at the same exposure "
            f"{_s(d.holding_sharpe)} (exposure {d.exposure:.1%}; holding there "
            f"{d.holding_return:+.1%}); max drawdown {m.max_drawdown:.1%}; 330 USDT to "
            f"{m.final_equity:,.2f}",
            f"  Deflated Sharpe {'n/a' if r.dsr is None else f'{r.dsr:.0%}'}; break-even costs "
            + (f"{d.break_even:.1f}x" if d.break_even else "no profit"),
            f"  2-year windows above holding: {d.windows_passed} of {len(d.windows)}; years "
            f"positive {d.years_positive} of {len(d.years)}; before {SPLIT} "
            f"{_r(d.before_split)}, from {SPLIT} {_r(d.from_split)}",
            "  By year (trades, R): "
            + ", ".join(f"{y} {n} {_r(x)}" for y, (n, x) in d.years.items()),
        ]
        shown = {k: v for k, v in r.counts.items() if v}
        if shown:
            lines.append("  Counted: " + "; ".join(f"{k} {v}" for k, v in sorted(shown.items())))
        lines.append("")
    lines.append(pools_line)
    return "\n".join(lines)


# ---------- the random-entry control (test 9) ----------


def random_frame(prep: Prepared, entries: dict[date, int], long_only: bool, seed: int,
                 eligible: dict[date, list[int]]) -> pl.DataFrame:  # fmt: skip
    """The day's entry count placed at random entry-window bars, each with its own stop."""
    rnd = random.Random(seed)
    direction = np.zeros(prep.frame.height, dtype=np.int8)
    for day, k in entries.items():
        bars = eligible.get(day, [])
        for i in rnd.sample(bars, min(k, len(bars))):
            direction[i] = 1 if long_only else rnd.choice((1, -1))
    return prep.frame.with_columns(pl.Series("direction", direction, dtype=pl.Int8))


def eligible_bars(prep: Prepared, bar: str) -> dict[date, list[int]]:
    """Each NYSE day's bars whose close is in the entry window and that have a stop."""
    session = Session()
    step = STEPS[bar]
    stops = prep.frame["stop"].to_list()
    out: dict[date, list[int]] = {}
    for i, t in enumerate(prep.bars["open_time"].to_list()):
        lt = t.astimezone(NEW_YORK)
        if lt.date() < START or not nyse.is_open(lt.date()) or stops[i] is None:
            continue
        if session.entry_from <= (lt + step).time() <= session.entry_to:
            out.setdefault(lt.date(), []).append(i)
    return out


def _controls(data_dir: Path | str) -> Path:
    return Path(data_dir) / "crypto-intraday" / "controls"


def random_control(store: ResearchStore, data_dir: Path | str, config: Config,
                   seeds: int = SEEDS) -> str:  # fmt: skip
    """``seeds`` random-entry runs for each main run (not trials), saved apart."""
    version = _gate(store)
    lines = []
    candles: dict[str, pl.DataFrame] = {}
    for spec in MAIN:
        found = saved(data_dir, spec, version)
        if found is None:
            raise ValueError("run the main runs first: kestrel ci-backtest main")
        if spec.symbol not in candles:
            candles[spec.symbol] = load_candles(data_dir, config, spec.symbol)
        prep = prepare(candles[spec.symbol], spec, config)
        trades = pl.read_parquet(_store(data_dir).root / found["id"] / "trades.parquet")
        entries = Counter(t.astimezone(NEW_YORK).date() for t in trades["entry_time"].to_list())
        eligible = eligible_bars(prep, spec.bar)
        totals, counts = [], []
        for k in range(seeds):
            frame = random_frame(prep, dict(entries), spec.long_only, k, eligible)
            result = simulate(prep, spec, config, frame)
            totals.append(result.total_r)
            counts.append(len(result.trades))
        target = _controls(data_dir) / f"{NOTE}-{spec.slug}-random.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        doc = {"note": NOTE, "run": found["id"], "seeds": seeds, "total_r": totals,
               "trades": counts, "measured_at": datetime.now(UTC).isoformat()}  # fmt: skip
        text = json.dumps(doc, indent=2)

        def write(tmp: Path, text: str = text) -> None:
            tmp.write_text(text)

        write_atomically(target, write)
        ordered = sorted(totals)
        lines.append(
            f"{spec.label}: rule {found['metrics']['total_r']:+.1f}R over "
            f"{found['metrics']['trades']} trades; random median {_r(ordered[len(ordered) // 2])}"
            f", 95th percentile {_r(ordered[math.ceil(0.95 * len(ordered)) - 1])}, best "
            f"{_r(ordered[-1])}; random trades a median {sorted(counts)[len(counts) // 2]}"
        )
    return "\n".join(lines)


# ---------- the scorecard ----------


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool | None
    detail: str


def scorecard_of(data_dir: Path | str, spec: Spec, version: int,
                 pools: Any) -> tuple[list[Check], str]:  # fmt: skip
    found = saved(data_dir, spec, version)
    if found is None:
        raise ValueError("run the main runs first: kestrel ci-backtest main")
    m, d = found["metrics"], found["detail"]
    sharpe = m["sharpe"] if m["sharpe"] is not None else math.nan
    dsr = deflated_sharpe(m["sharpe"], m["days"], m["skew"], m["kurtosis"], pools["main"])
    wins, total = d["windows_passed"], len(d["windows"])
    years = len(d["years"])
    checks = [
        Check("1. Sharpe above holding at the same exposure", passes_test_1(found),
              f"{_s(sharpe)} vs {_s(d['holding_sharpe'])}"),
        Check("2. Deflated Sharpe at least 95% (crypto pool)", dsr is not None and dsr >= 0.95,
              "n/a" if dsr is None else f"{dsr:.0%} ({pools['main'].count} trials)"),
        Check("3. More than half the 2-year windows above holding", 2 * wins > total,
              f"{wins} of {total}"),
        Check("4. More than half the years positive", 2 * d["years_positive"] > years,
              f"{d['years_positive']} of {years}"),
        Check("5. Break-even costs at least 2x", (d["break_even"] or 0) >= 2.0,
              f"{d['break_even']:.1f}x" if d["break_even"] else "no profit"),
        Check("6. At least 30 trades", m["trades"] >= 30, str(m["trades"])),
        Check("7. Max drawdown no worse than -50%", m["max_drawdown"] >= -0.5,
              f"{m['max_drawdown']:.1%}"),
    ]  # fmt: skip
    if not spec.long_only:
        checks.append(Check("8. All four neighbours pass test 1", None,
                            "declared for long-only runs only"))  # fmt: skip
    elif not passes_test_1(found):
        checks.append(Check("8. All four neighbours pass test 1", False,
                            "not run: the run itself fails test 1"))  # fmt: skip
    else:
        near = [saved(data_dir, n, version) for n in neighbours_of(spec)]
        if any(n is None for n in near):
            checks.append(Check("8. All four neighbours pass test 1", None, "not run yet"))
        else:
            ok = [passes_test_1(n) for n in near if n is not None]
            checks.append(Check("8. All four neighbours pass test 1", all(ok), f"{sum(ok)} of 4"))
    target = _controls(data_dir) / f"{NOTE}-{spec.slug}-random.json"
    if not target.exists():
        checks.append(Check("9. Total R above 95% of 200 random-entry runs", None, "not run yet"))
    else:
        randoms = json.loads(target.read_text())["total_r"]
        beaten = sum(1 for x in randoms if m["total_r"] > x)
        checks.append(Check("9. Total R above 95% of 200 random-entry runs",
                            beaten >= 0.95 * len(randoms),
                            f"{m['total_r']:+.1f}R beats {beaten} of {len(randoms)}"))  # fmt: skip
    mark = {True: "pass", False: "FAIL", None: "--  "}
    decided = [c for c in checks if not (c.passed is None and "declared" in c.detail)]
    done = all(c.passed is not None for c in decided)
    word = ("PASS" if all(c.passed for c in decided) else "FAIL") if done else "INCOMPLETE"
    if done and any(c.passed is False for c in decided):
        word = "FAIL"
    lines = [f"{spec.label} (run {found['id']}): {word}"]
    lines += [f"  {mark[c.passed]:4}  {c.name}: {c.detail}" for c in checks]
    return checks, "\n".join(lines)


def scorecard(store: ResearchStore, data_dir: Path | str) -> str:
    version = _gate(store)
    pools = every_pool(_all_runs(data_dir), ValidationLog(data_dir).studies())
    parts = [f"Scorecard: {NOTE} v{version}", ""]
    for spec in MAIN:
        _, text = scorecard_of(data_dir, spec, version, pools)
        parts += [text, ""]
    parts.append(format_pools(pools, "main"))
    return "\n".join(parts)
