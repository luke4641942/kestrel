"""Dealer gamma and the Nasdaq intraday rule: ``kestrel ix-study gamma``.

The frozen note dealer-gamma-and-the-nasdaq-intraday-rule splits the intraday trend rule's
saved trades (findings 71's runs, read from ``<data>/indices/runs``, never re-run) by the
previous trading day's S&P 500 dealer gamma (SqueezeMetrics' GEX, kestrel.data.gex):

- a trade on New York day d uses the gex of the NYSE trading day before d (published after
  that day's close, so known before d's open); a trade whose previous trading day has no
  gex value is left out, counted;
- low gamma: that gex below 0 (dealers short gamma); high: 0 or above. If fewer than 30
  NAS100 trades fall on low days, the split becomes the bottom third of the gex ranked
  against its previous 252 trading days (the rank known at the time) against the rest;
- the statistic: NAS100's mean R a trade on low days less on high days, with a 95% interval
  from 10,000 resamples of calendar months (seed 0). SUPPORTED if above zero with the
  interval above zero; REFUTED if zero or below; INCONCLUSIVE otherwise.

Reported beside it: the same split on SPX500, US30 and US2000, the predictions (SPX500's
low-gamma mean R above zero; US2000's difference below NAS100's), the split by rank in
thirds, and the share of days with negative gex. Each index's low-gamma trades are a look
(a daily Sharpe of their R, summed by exit day over every calendar day), saved as a study
in the index pool: 4 trials.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from kestrel.backtest.intraday import NEW_YORK
from kestrel.backtest.ix_runs import IxRunStore
from kestrel.data import gex as gex_data
from kestrel.data import nyse
from kestrel.research import ResearchStore
from kestrel.validation.log import Look, Study, ValidationLog

NOTE = "dealer-gamma-and-the-nasdaq-intraday-rule"
KEY = "study:dealer-gamma"
FIRST = date(2011, 5, 3)
LAST = date(2019, 12, 31)
RUNS = {
    "NAS100_USD": "20261207-004119-a51380",
    "SPX500_USD": "20261207-004230-78607c",
    "US30_USD": "20261207-004233-d994fc",
    "US2000_USD": "20261207-004236-c6228a",
}
MIN_LOW = 30
RANK_DAYS = 252
RESAMPLES = 10_000


def previous_trading_day(d: date) -> date:
    d -= timedelta(days=1)
    while not nyse.is_open(d):
        d -= timedelta(days=1)
    return d


def ranks(gex: pl.DataFrame) -> dict[date, float]:
    """Each day's gex as a share of its previous ``RANK_DAYS`` values below it (None until
    there are that many)."""
    values = gex["gex"].to_list()
    out: dict[date, float] = {}
    for i, d in enumerate(gex["date"].to_list()):
        if i < RANK_DAYS:
            continue
        window = values[i - RANK_DAYS : i]
        out[d] = sum(1 for v in window if v < values[i]) / RANK_DAYS
    return out


@dataclass
class Labelled:
    trades: pl.DataFrame
    """Each trade's entry day, exit day, month, R, the previous day's gex and rank."""
    left_out: int


def label(trades: pl.DataFrame, gex: pl.DataFrame, first: date = FIRST,
          last: date = LAST) -> Labelled:  # fmt: skip
    by_day = dict(zip(gex["date"].to_list(), gex["gex"].to_list(), strict=True))
    rank = ranks(gex)
    rows, left_out = [], 0
    for entry, exit_, r in zip(trades["entry_time"].to_list(), trades["exit_time"].to_list(),
                               trades["r"].to_list(), strict=True):  # fmt: skip
        d = entry.astimezone(NEW_YORK).date()
        if not first <= d <= last:
            continue
        before = previous_trading_day(d)
        if before not in by_day:
            left_out += 1
            continue
        rows.append({"day": d, "exit_day": exit_.astimezone(NEW_YORK).date(),
                     "month": f"{d:%Y-%m}", "r": r, "gex": by_day[before],
                     "rank": rank.get(before)})  # fmt: skip
    schema = {"day": pl.Date, "exit_day": pl.Date, "month": pl.Utf8, "r": pl.Float64,
              "gex": pl.Float64, "rank": pl.Float64}  # fmt: skip
    return Labelled(pl.DataFrame(rows, schema=schema), left_out)


def low_mask(t: pl.DataFrame, by_rank: bool) -> pl.Series:
    if by_rank:
        return t["rank"].is_not_null() & (t["rank"] < 1 / 3)
    return t["gex"] < 0


def bootstrap(t: pl.DataFrame, low: pl.Series, resamples: int = RESAMPLES,
              seed: int = 0) -> tuple[float, float]:  # fmt: skip
    """95% interval of the low-minus-high difference, resampling calendar months."""
    months = sorted(set(t["month"].to_list()))
    index = {m: k for k, m in enumerate(months)}
    month = np.array([index[m] for m in t["month"].to_list()])
    r = t["r"].to_numpy()
    is_low = low.to_numpy()
    n = len(months)
    # per month: sums and counts of low and high R
    s_lo = np.bincount(month, weights=r * is_low, minlength=n)
    c_lo = np.bincount(month, weights=is_low.astype(float), minlength=n)
    s_hi = np.bincount(month, weights=r * ~is_low, minlength=n)
    c_hi = np.bincount(month, weights=(~is_low).astype(float), minlength=n)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, n, size=(resamples, n))
    with np.errstate(invalid="ignore", divide="ignore"):
        diffs = s_lo[picks].sum(1) / c_lo[picks].sum(1) - s_hi[picks].sum(1) / c_hi[picks].sum(1)
    diffs = diffs[np.isfinite(diffs)]
    return float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def daily_sharpe(t: pl.DataFrame, first: date = FIRST, last: date = LAST) -> float | None:
    """Annual Sharpe of the trades' R summed by exit day, over every calendar day."""
    by_day: dict[date, float] = {}
    for d, r in zip(t["exit_day"].to_list(), t["r"].to_list(), strict=True):
        by_day[d] = by_day.get(d, 0.0) + r
    days = (last - first).days + 1
    series = np.array([by_day.get(first + timedelta(days=k), 0.0) for k in range(days)])
    sd = series.std(ddof=1)
    return float(series.mean() / sd * math.sqrt(365)) if sd > 0 else None


@dataclass
class Split:
    instrument: str
    low_n: int
    high_n: int
    low_mean: float
    high_mean: float
    diff: float
    ci: tuple[float, float]
    low_total: float
    high_total: float
    low_pf: float
    high_pf: float
    thirds: list[tuple[str, int, float]]
    """(third, trades, mean R) by the 252-day rank: low, middle, high."""
    left_out: int
    unranked: int
    low_sharpe: float | None


def profit_factor(rs: list[float]) -> float:
    wins = sum(x for x in rs if x > 0)
    losses = -sum(x for x in rs if x < 0)
    return wins / losses if losses > 0 else math.inf


def split(instrument: str, lab: Labelled, by_rank: bool, first: date = FIRST,
          last: date = LAST) -> Split:  # fmt: skip
    t = lab.trades
    low = low_mask(t, by_rank)
    if by_rank:  # the rest, among ranked trades only
        t, low = t.filter(t["rank"].is_not_null()), low.filter(t["rank"].is_not_null())
    lo, hi = t.filter(low), t.filter(~low)
    ranked = lab.trades.filter(pl.col("rank").is_not_null())
    thirds = []
    for name, a, b in (("low", 0.0, 1 / 3), ("middle", 1 / 3, 2 / 3), ("high", 2 / 3, 1.01)):
        part = ranked.filter((pl.col("rank") >= a) & (pl.col("rank") < b))
        thirds.append((name, part.height, part["r"].mean() if part.height else math.nan))
    lo_mean = lo["r"].mean() if lo.height else math.nan
    hi_mean = hi["r"].mean() if hi.height else math.nan
    return Split(
        instrument=instrument,
        low_n=lo.height,
        high_n=hi.height,
        low_mean=float(lo_mean),  # type: ignore[arg-type]
        high_mean=float(hi_mean),  # type: ignore[arg-type]
        diff=float(lo_mean) - float(hi_mean),  # type: ignore[arg-type]
        ci=bootstrap(t, low) if lo.height and hi.height else (math.nan, math.nan),
        low_total=float(lo["r"].sum()),
        high_total=float(hi["r"].sum()),
        low_pf=profit_factor(lo["r"].to_list()),
        high_pf=profit_factor(hi["r"].to_list()),
        thirds=[(n, c, float(m)) for n, c, m in thirds],  # type: ignore[arg-type]
        left_out=lab.left_out,
        unranked=lab.trades.height - ranked.height,
        low_sharpe=daily_sharpe(lo, first, last) if lo.height else None,
    )


def verdict(s: Split) -> str:
    if not s.diff > 0:
        return "REFUTED"
    return "SUPPORTED" if s.ci[0] > 0 else "INCONCLUSIVE"


def _trades(data_dir: Path | str, run_id: str) -> pl.DataFrame:
    return pl.read_parquet(IxRunStore(data_dir).root / run_id / "trades.parquet")


def _gate(store: ResearchStore) -> int:
    _, note = store.require_testable(NOTE)
    if note.implementation != KEY:
        raise ValueError(f"{NOTE} names {note.implementation}, not {KEY}")
    return note.version


def already_run(data_dir: Path | str, version: int) -> bool:
    return any(s["strategy"] == KEY and (s.get("detail") or {}).get("version") == version
               for s in ValidationLog(data_dir).studies())  # fmt: skip


def run_study(store: ResearchStore, data_dir: Path | str) -> tuple[list[Split], str]:
    version = _gate(store)
    if already_run(data_dir, version):
        raise ValueError(f"{NOTE} v{version} has run: the same trials")
    gex, meta = gex_data.load(data_dir)
    gex = gex.filter(pl.col("date") <= LAST)
    nas = label(_trades(data_dir, RUNS["NAS100_USD"]), gex, FIRST, LAST)
    by_rank = int((nas.trades["gex"] < 0).sum()) < MIN_LOW
    splits = [split(i, label(_trades(data_dir, run_id), gex, FIRST, LAST), by_rank, FIRST, LAST)
              for i, run_id in RUNS.items()]  # fmt: skip
    days = gex.filter(pl.col("date") >= previous_trading_day(FIRST))
    negative_share = int((days["gex"] < 0).sum()) / max(days.height, 1)
    word = verdict(splits[0])
    log = ValidationLog(data_dir)
    for s in splits:
        log.save(Study(
            kind="dealer-gamma", strategy=KEY, symbol=s.instrument, interval="5m",
            start=str(FIRST), end=str(LAST),
            looks=[Look({"low_gamma": 1}, s.low_sharpe)],
            verdict=word if s.instrument == "NAS100_USD" else "reported",
            detail={"note": NOTE, "version": version, "by_rank": by_rank,
                    "run": RUNS[s.instrument], "gex_sha256": meta["sha256"],
                    "low_n": s.low_n, "high_n": s.high_n, "low_mean": s.low_mean,
                    "high_mean": s.high_mean, "diff": s.diff, "ci": list(s.ci)},
            market="indices",
        ))  # fmt: skip
    store.mark_backtested(NOTE, version)
    return splits, report(splits, by_rank, negative_share, meta, word)


def _f(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:+.3f}R"


def report(splits: list[Split], by_rank: bool, negative_share: float, meta: dict[str, Any],
           word: str) -> str:  # fmt: skip
    rule = ("bottom third of the 252-day rank (fewer than 30 NAS100 trades on negative days)"
            if by_rank else "gex below 0 (dealers short gamma)")  # fmt: skip
    lines = [
        f"Dealer gamma and the Nasdaq intraday rule ({FIRST} to {LAST}); GEX file "
        f"{meta['first']} to {meta['last']}, sha256 {meta['sha256'][:12]}, downloaded "
        f"{meta['downloaded_at'][:10]}",
        f"Low gamma: {rule}. Days with negative gex: {negative_share:.1%}.",
        "",
    ]
    for s in splits:
        lines += [
            f"{s.instrument}: low {s.low_n} trades, mean {_f(s.low_mean)}, total "
            f"{s.low_total:+.1f}R, PF {s.low_pf:.2f} | high {s.high_n} trades, mean "
            f"{_f(s.high_mean)}, total {s.high_total:+.1f}R, PF {s.high_pf:.2f}",
            f"  Difference {_f(s.diff)} [95%: {_f(s.ci[0])}, {_f(s.ci[1])}]; low-gamma "
            f"Sharpe {'n/a' if s.low_sharpe is None else f'{s.low_sharpe:.2f}'}",
            "  By rank: "
            + ", ".join(f"{n} {c} trades {_f(m)}" for n, c, m in s.thirds)
            + f"; left out {s.left_out}, unranked {s.unranked}",
        ]
    nas, spx, us2000 = splits[0], splits[1], splits[3]
    lines += [
        "",
        f"Verdict (NAS100): {word}",
        f"Prediction 2 (SPX500 low-gamma mean R above zero): "
        f"{'holds' if spx.low_mean > 0 else 'fails'} ({_f(spx.low_mean)})",
        f"Prediction 3 (US2000's difference below NAS100's): "
        f"{'holds' if us2000.diff < nas.diff else 'fails'} ({_f(us2000.diff)} vs {_f(nas.diff)})",
        f"Saved: 4 looks in the index pool, at {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
    ]
    return "\n".join(lines)
