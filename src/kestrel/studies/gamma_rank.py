"""Low dealer gamma and the Nasdaq rule, 2020-2024: ``kestrel ix-study gamma-rank``.

The frozen note low-dealer-gamma-and-the-nasdaq-rule-2020-2024 checks a pattern findings 74
saw (the rule's best trades fell on days whose gamma ranked low against its own year) on
trades it has not touched: the Nasdaq rule's 2020-2024 trades (findings 71's reproduction
run, read from ``<data>/indices/runs``, never re-run).

- A trade on New York day d uses the gex of the NYSE trading day before d, ranked against
  its previous 252 trading days (kestrel.studies.dealer_gamma's code; the history may reach
  into 2019, gex values only). A trade whose previous day has no gex, or no rank, is left
  out, counted.
- Low: a rank below 1/3; the rest: 1/3 or above.
- The statistic: low mean R a trade less the rest's, with a 95% interval from 10,000
  resamples of calendar months (seed 0). SUPPORTED if above zero with the interval above
  zero; REFUTED if zero or below; INCONCLUSIVE otherwise.

One look (the low-day trades' daily Sharpe), saved as a study in the index pool.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import polars as pl

from kestrel.data import gex as gex_data
from kestrel.research import ResearchStore
from kestrel.studies import dealer_gamma as dg
from kestrel.validation.log import Look, Study, ValidationLog

NOTE = "low-dealer-gamma-and-the-nasdaq-rule-2020-2024"
KEY = "study:gamma-rank"
FIRST = date(2020, 1, 1)
LAST = date(2024, 12, 31)
INSTRUMENT = "NAS100_USD"
RUN = "20261207-002113-af3a3a"


@dataclass
class Result:
    split: dg.Split
    thirds: list[tuple[str, int, float, float]]
    """(third, trades, mean R, total R) by the 252-day rank."""
    negative_share: float
    low_negative_n: int
    low_negative_mean: float
    verdict: str


def _gate(store: ResearchStore) -> int:
    _, note = store.require_testable(NOTE)
    if note.implementation != KEY:
        raise ValueError(f"{NOTE} names {note.implementation}, not {KEY}")
    return note.version


def already_run(data_dir: Path | str, version: int) -> bool:
    return any(s["strategy"] == KEY and (s.get("detail") or {}).get("version") == version
               for s in ValidationLog(data_dir).studies())  # fmt: skip


def analyse(trades: pl.DataFrame, gex: pl.DataFrame) -> Result:
    """The note's split of ``trades`` by the previous day's gex rank (gex after LAST unused)."""
    gex = gex.filter(pl.col("date") <= LAST)
    lab = dg.label(trades, gex, FIRST, LAST)
    s = dg.split(INSTRUMENT, lab, True, FIRST, LAST)
    thirds = [(n, c, m, c * m if c else 0.0) for n, c, m in s.thirds]
    low = lab.trades.filter(pl.col("rank").is_not_null() & (pl.col("rank") < 1 / 3))
    neg = low.filter(pl.col("gex") < 0)
    days = gex.filter(pl.col("date") >= dg.previous_trading_day(FIRST))
    return Result(
        split=s,
        thirds=thirds,
        negative_share=int((days["gex"] < 0).sum()) / max(days.height, 1),
        low_negative_n=neg.height,
        low_negative_mean=float(neg["r"].mean()) if neg.height else float("nan"),  # type: ignore[arg-type]
        verdict=dg.verdict(s),
    )


def run_study(store: ResearchStore, data_dir: Path | str) -> tuple[Result, str]:
    version = _gate(store)
    if already_run(data_dir, version):
        raise ValueError(f"{NOTE} v{version} has run: the same trials")
    gex, meta = gex_data.load(data_dir)
    result = analyse(dg._trades(data_dir, RUN), gex)
    s = result.split
    ValidationLog(data_dir).save(Study(
        kind="gamma-rank", strategy=KEY, symbol=INSTRUMENT, interval="5m",
        start=str(FIRST), end=str(LAST),
        looks=[Look({"low_rank": 1}, s.low_sharpe)],
        verdict=result.verdict,
        detail={"note": NOTE, "version": version, "run": RUN, "gex_sha256": meta["sha256"],
                "low_n": s.low_n, "high_n": s.high_n, "low_mean": s.low_mean,
                "high_mean": s.high_mean, "diff": s.diff, "ci": list(s.ci)},
        market="indices",
    ))  # fmt: skip
    store.mark_backtested(NOTE, version)
    return result, report(result, meta)


def report(result: Result, meta: dict[str, Any]) -> str:
    s, f = result.split, dg._f
    lines = [
        f"Low dealer gamma and the Nasdaq rule ({FIRST} to {LAST}, run {RUN}); GEX file "
        f"sha256 {meta['sha256'][:12]}",
        f"Low: the previous trading day's gex in the bottom third of its previous "
        f"{dg.RANK_DAYS} days. Days with negative gex: {result.negative_share:.1%}.",
        "",
        f"{INSTRUMENT}: low {s.low_n} trades, mean {f(s.low_mean)}, total {s.low_total:+.1f}R, "
        f"PF {s.low_pf:.2f} | rest {s.high_n} trades, mean {f(s.high_mean)}, total "
        f"{s.high_total:+.1f}R, PF {s.high_pf:.2f}",
        f"  Difference {f(s.diff)} [95%: {f(s.ci[0])}, {f(s.ci[1])}]; low-day Sharpe "
        f"{'n/a' if s.low_sharpe is None else f'{s.low_sharpe:.2f}'}",
        "  By rank: "
        + ", ".join(f"{n} {c} trades {f(m)} ({t:+.1f}R)" for n, c, m, t in result.thirds)
        + f"; left out {s.left_out}, unranked {s.unranked}",
        f"  Low-day trades on negative-gex days: {result.low_negative_n}, mean "
        f"{f(result.low_negative_mean)}",
        "",
        f"Verdict: {result.verdict}",
        f"Saved: 1 look in the index pool, at {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
    ]
    return "\n".join(lines)
