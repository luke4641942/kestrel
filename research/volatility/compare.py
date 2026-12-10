"""Does GARCH(1,1) forecast crypto volatility better than trend-vol-target's 30-day window?

Scored as forecasts only (QLIKE against realised variance), never by trading results, so
nothing here is a trial (the HMM variants were chosen the same way: findings 23). Luke asked
for it on 2026-12-10, from a video's list of trading maths.

Written before any run, and not changed after one:

- Coins: BTCUSDT, ETHUSDT, SOLUSDT, daily closes, log returns; data before the holdout only,
  and every scored window ends before 2025-11-01.
- Forecasters, each made at day t's close from returns up to t:
  1. rolling: the sample variance of the last 30 returns (trend-vol-target's estimator),
     assumed flat over the horizon;
  2. ewma: RiskMetrics, lambda 0.94, flat over the horizon;
  3. garch: GARCH(1,1) refitted at the start of each month on every return before it
     (expanding, demeaned; variance targeting), its multi-day forecast reverting to the
     long run.
- Scoring starts once 730 returns exist (the first GARCH fit), on the same days for all three.
- Target: the mean squared return over days t+1 to t+30 (the primary horizon; t+7 reported
  beside it). Loss: QLIKE. Test: Diebold-Mariano, Newey-West with horizon - 1 lags.
- What it decides. GARCH earns a frozen note (trend-vol-target sized by GARCH, judged on the
  full scorecard with its trials counted) only if, at the 30-day horizon, its mean QLIKE is
  below rolling's on all three coins with a Diebold-Mariano t below -2 on each. If ewma
  also beats rolling that way and GARCH does not beat ewma (t below -2) on at least two
  coins, the note would use ewma instead: the simpler one wins a tie. Anything less: the
  30-day window stays, and the result is a finding.

Run: .venv/bin/python research/volatility/compare.py   (a few minutes: GARCH refits monthly)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl

from kestrel import volatility as vol
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore

HOLDOUT = datetime(2025, 11, 1, tzinfo=UTC)
COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
HORIZONS = [30, 7]  # primary first
WINDOW = 30
MIN_TRAIN = 730


@dataclass
class Forecasts:
    days: list[datetime]
    returns: np.ndarray
    rolling: np.ndarray
    ewma: np.ndarray
    garch_next: np.ndarray  # tomorrow's variance from the model in force at t
    models: list[vol.Garch | None]


def daily_returns(store: ParquetStore, symbol: str) -> tuple[list[datetime], np.ndarray]:
    bars = store.read(symbol, Interval.D1, None, HOLDOUT).sort("open_time")
    gaps = bars.filter(pl.col("open_time").diff() > timedelta(days=1))
    if gaps.height:
        print(f"  {symbol}: {gaps.height} gap(s) of a day or more, first {gaps['open_time'][0]}")
    close = bars["close"].to_numpy()
    days = bars["open_time"].to_list()[1:]
    return days, np.diff(np.log(close))


def forecast(days: list[datetime], r: np.ndarray) -> Forecasts:
    n = len(r)
    garch_next = np.full(n, np.nan)
    models: list[vol.Garch | None] = [None] * n
    model: vol.Garch | None = None
    month: tuple[int, int] | None = None
    s2 = np.nan
    mean = 0.0
    for t in range(n):
        key = (days[t].year, days[t].month)
        if t >= MIN_TRAIN and key != month:
            # Refit on every return before day t (day t itself is not yet closed at the
            # start of its month), then run the filter forward to t.
            month = key
            train = r[:t]
            mean = float(train.mean())
            model = vol.fit_garch(train - mean, start=model)
            s2 = vol.garch_variances(model, train - mean, float(np.var(train)))[-1]
        if model is not None:
            # s2 is the variance for day t given r[:t]; step it forward with r[t].
            x = r[t] - mean
            s2 = model.omega + model.alpha * x * x + model.beta * s2
            garch_next[t] = s2
            models[t] = model
    return Forecasts(
        days, r, vol.rolling_variance(r, WINDOW), vol.ewma_variance(r), garch_next, models
    )


def garch_horizon(f: Forecasts, h: int) -> np.ndarray:
    out = np.full(len(f.returns), np.nan)
    for t, m in enumerate(f.models):
        if m is not None:
            out[t] = vol.garch_mean_variance(m, float(f.garch_next[t]), h)
    return out


def main() -> None:
    store = ParquetStore("data")
    print(__doc__.split("\n\n")[0], "\n")
    for symbol in COINS:
        days, r = daily_returns(store, symbol)
        f = forecast(days, r)
        last = f.models[-1]
        print(f"{symbol}: {days[0]:%Y-%m-%d} to {days[-1]:%Y-%m-%d}, {len(r)} returns")
        if last is not None:
            print(
                f"  latest GARCH: alpha {last.alpha:.3f}, beta {last.beta:.3f},"
                f" persistence {last.persistence:.3f},"
                f" long-run vol {np.sqrt(last.long_run_variance * 365):.0%} a year"
            )
        for h in HORIZONS:
            target = vol.realised_variance(r, h)
            cand = {"rolling": f.rolling, "ewma": f.ewma, "garch": garch_horizon(f, h)}
            ok = ~np.isnan(target) & (target > 0)
            for v in cand.values():
                ok &= ~np.isnan(v)
            loss = {k: vol.qlike(target[ok], v[ok]) for k, v in cand.items()}
            scored = [d for d, keep in zip(days, ok, strict=True) if keep]
            print(
                f"  {h}-day horizon, {ok.sum()} forecasts"
                f" ({scored[0]:%Y-%m-%d} to {scored[-1]:%Y-%m-%d}):"
            )
            for k, v in cand.items():
                bias = float(np.mean(np.log(v[ok] / target[ok])))
                print(
                    f"    {k:8s} QLIKE {loss[k].mean():.4f}"
                    f"   mean log(forecast/realised) {bias:+.3f}"
                )
            for a, b in [("garch", "rolling"), ("ewma", "rolling"), ("garch", "ewma")]:
                t_stat = vol.newey_west_t(loss[a] - loss[b], h - 1)
                diff = float(np.mean(loss[a] - loss[b]))
                print(f"    {a} vs {b}: difference {diff:+.4f}, DM t {t_stat:+.2f}")
        print()


if __name__ == "__main__":
    main()
