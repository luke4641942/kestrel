"""Saved index CFD runs (P7): ``<data>/indices/runs/<id>/`` with ``run.json``,
``equity.parquet`` (one row per New York day) and ``trades.parquet``.

Each is a trial in the index pool: ``market`` is ``"indices"``
(kestrel.validation.deflated.pool_of), and its metrics carry the daily Sharpe, days, skew
and kurtosis the deflated Sharpe needs. Saved runs are never edited.

Crypto intraday runs (kestrel.ci_backtest) use the same store with ``market="crypto"``,
under ``<data>/crypto-intraday/runs/``: trials in the main crypto pool.
``intraday_summaries`` reads both, for every count of the pools.
"""

from __future__ import annotations

import json
import math
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

from kestrel.atomic import write_atomically
from kestrel.backtest.intraday import IntradayMetrics, IntradayResult, calendar_equity

MARKET = "indices"
ROOTS = {"indices": Path("indices") / "runs", "crypto": Path("crypto-intraday") / "runs"}


def daily_moments(result: IntradayResult) -> tuple[int, float, float]:
    """Days of calendar returns, their skew and (raw, not excess) kurtosis."""
    eq = pl.Series([e for _, e in calendar_equity(result)])
    rets = eq.pct_change().drop_nulls()
    if rets.len() < 3:
        return rets.len(), 0.0, 3.0
    skew = rets.skew()
    kurt = rets.kurtosis(fisher=False)
    return (
        rets.len(),
        float(skew) if skew is not None and math.isfinite(skew) else 0.0,
        float(kurt) if kurt is not None and math.isfinite(kurt) else 3.0,
    )


class IxRunStore:
    def __init__(self, data_dir: Path | str, market: str = MARKET) -> None:
        self.market = market
        self.root = Path(data_dir) / ROOTS[market]

    def save(
        self,
        result: IntradayResult,
        metrics: IntradayMetrics,
        *,
        strategy: str,
        params: dict[str, float],
        start: str,
        end: str,
        research: dict[str, Any] | None,
        code: dict[str, Any] | None,
        detail: dict[str, Any] | None = None,
        interval: str = "5m",
    ) -> str:
        created = datetime.now(UTC)
        run_id = f"{created:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        target = self.root / run_id
        target.mkdir(parents=True)
        days, skew, kurt = daily_moments(result)
        m = asdict(metrics)
        m.update(days=days, skew=skew, kurtosis=kurt)
        if not math.isfinite(m["sharpe"]):
            m["sharpe"] = None
        meta = {
            "id": run_id,
            "created_at": created.isoformat(),
            "market": self.market,
            "strategy": strategy,
            "params": params,
            "symbol": result.instrument,
            "interval": interval,
            "start": start,
            "end": end,
            "initial_cash": result.initial_equity,
            "research": research,
            "used_holdout": False,
            "code": code,
            "metrics": m,
            "counts": dict(result.counts),
            "detail": detail or {},
        }
        result.equity.write_parquet(target / "equity.parquet")
        trades = pl.DataFrame(
            [{**asdict(t), "r": t.r} for t in result.trades]
            if result.trades
            else {"side": [], "r": []}
        )
        trades.write_parquet(target / "trades.parquet")
        text = json.dumps(meta, indent=2, default=str)
        write_atomically(target / "run.json", lambda tmp: tmp.write_text(text))
        return run_id

    def summaries(self) -> list[dict[str, Any]]:
        """Every saved index run's metadata, newest first."""
        found = [json.loads(p.read_text()) for p in self.root.glob("*/run.json")]
        return sorted(found, key=lambda r: r["created_at"], reverse=True)


def crypto_intraday(data_dir: Path | str) -> list[dict[str, Any]]:
    """The crypto intraday runs: trials in the main crypto pool."""
    return IxRunStore(data_dir, "crypto").summaries()


def intraday_summaries(data_dir: Path | str) -> list[dict[str, Any]]:
    """Every saved intraday run, index CFDs and crypto alike (each counts in its own pool)."""
    return [*IxRunStore(data_dir).summaries(), *crypto_intraday(data_dir)]
