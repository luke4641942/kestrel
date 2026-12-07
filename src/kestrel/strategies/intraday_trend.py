"""The intraday trend rule (``ix:intraday-trend``; note
an-intraday-trend-rule-on-the-nasdaq-before-2020, frozen 2026-12-07).

Signals only: at each 5-minute candle's close, a direction, a stop distance and a trailing
distance. The intraday engine (kestrel.backtest.intraday) owns the clock and the fills.
Every definition is the frozen note's:

- every indicator reads mid prices of closed candles on the continuous series (overnight
  included): SMA16 (rising: above its previous value), the breakout over the previous 8
  candles' high (low for shorts), the efficiency ratio over 20 candles, and Wilder's ATR14;
- the noise band (Zarattini, Aziz and Barbon 2024), per NYSE trading day only: the open O is
  the 09:30 candle's mid open; the previous close C the previous trading session's 15:55
  candle's mid close; at each close time tau, sigma is the mean of |close / open - 1| at tau
  over the previous 14 trading sessions that have it; upper = max(O, C) x (1 + sigma),
  lower = min(O, C) x (1 - sigma). A day without its 09:30 candle, or without the previous
  session's 15:55 candle, or a tau without 14 earlier values, gives no signal;
- NYSE holiday sessions (kestrel.data.nyse) give no signal and add nothing to the band;
- stop 2 x ATR14, trail 3.5 x ATR14, at the signal's close and at each close.
"""

from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np
import polars as pl

from kestrel.backtest.intraday import NEW_YORK
from kestrel.data import nyse

SMA = 16
BREAKOUT = 8
ER_LENGTH = 20
ER_THRESHOLD = 0.40
BAND_SESSIONS = 14
ATR_LENGTH = 14
STOP_ATR = 2.0
TRAIL_ATR = 3.5
OPEN = time(9, 30)
LAST = time(15, 55)
STEP = timedelta(minutes=5)


@dataclass
class Signals:
    frame: pl.DataFrame
    """``direction``, ``stop`` and ``trail``, one row per candle (the engine's input)."""
    counts: Counter[str] = field(default_factory=Counter)
    """Days and candles without a signal for a data reason: reported, never hidden."""


def wilder_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int) -> np.ndarray:
    """Wilder's ATR: true range from the second candle; the first value a mean of n, then
    (previous x (n - 1) + true range) / n. NaN until it exists."""
    out = np.full(len(close), np.nan)
    if len(close) <= n:
        return out
    prev = close[:-1]
    tr = np.maximum(high[1:], prev) - np.minimum(low[1:], prev)  # tr[k] is candle k+1's
    atr = float(tr[:n].mean())
    out[n] = atr
    for k in range(n, len(tr)):
        atr = (atr * (n - 1) + tr[k]) / n
        out[k + 1] = atr
    return out


def signals(
    bars: pl.DataFrame,
    breakout: int = BREAKOUT,
    er: float = ER_THRESHOLD,
    *,
    step: timedelta = STEP,
    last: time = LAST,
) -> Signals:
    """The note's signals on one instrument's candles (in time order). ``step`` and
    ``last`` (the session's last bar's open, whose close is the previous close C) default
    to the Nasdaq note's 5-minute candles; the crypto note also runs hourly bars (15:30)."""
    c = bars["close"].to_numpy()
    h = bars["high"].to_numpy()
    lo = bars["low"].to_numpy()
    o = bars["open"].to_numpy()
    cs = pl.Series(c)
    sma = cs.rolling_mean(SMA).to_numpy()
    sma_prev = np.concatenate([[np.nan], sma[:-1]])
    high_n = pl.Series(h).shift(1).rolling_max(breakout).to_numpy()
    low_n = pl.Series(lo).shift(1).rolling_min(breakout).to_numpy()
    move = (cs - cs.shift(ER_LENGTH)).abs().to_numpy()
    path = cs.diff().abs().rolling_sum(ER_LENGTH).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(path > 0, move / path, np.nan)
    atr = wilder_atr(h, lo, c, ATR_LENGTH)
    upper, lower, counts = noise_band(bars["open_time"].to_list(), o, c, step=step, last=last)

    ok = ~np.isnan(sma_prev) & ~np.isnan(high_n) & ~np.isnan(ratio) & ~np.isnan(upper)
    clean = ok & (ratio > er)
    long_ = clean & (c > sma) & (sma > sma_prev) & (c > high_n) & (c > upper)
    short = clean & (c < sma) & (sma < sma_prev) & (c < low_n) & (c < lower)
    direction = np.where(long_, 1, np.where(short, -1, 0)).astype(np.int8)
    frame = pl.DataFrame(
        {"direction": direction, "stop": STOP_ATR * atr, "trail": TRAIL_ATR * atr},
        schema={"direction": pl.Int8, "stop": pl.Float64, "trail": pl.Float64},
    ).with_columns(pl.col("stop").fill_nan(None), pl.col("trail").fill_nan(None))
    return Signals(frame, counts)


def noise_band(
    times: list[datetime],
    opens: np.ndarray,
    closes: np.ndarray,
    *,
    step: timedelta = STEP,
    last: time = LAST,
) -> tuple[np.ndarray, np.ndarray, Counter[str]]:
    """Upper and lower band at each candle's close (NaN outside an eligible session)."""
    n = len(times)
    upper = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    counts: Counter[str] = Counter()
    by_day: dict[date, list[int]] = {}
    for i, t in enumerate(times):
        lt = t.astimezone(NEW_YORK)
        if OPEN <= lt.time() <= last:
            by_day.setdefault(lt.date(), []).append(i)
    history: dict[time, deque[float]] = {}
    prev_close: float | None = None
    for day in sorted(by_day):
        if not nyse.is_open(day):
            counts["NYSE holiday sessions left out"] += 1
            continue
        idx = by_day[day]
        local = {times[i].astimezone(NEW_YORK).time(): i for i in idx}
        first = local.get(OPEN)
        final = local.get(last)
        if first is None:
            counts["days without their 09:30 candle (no signal)"] += 1
        elif prev_close is None:
            counts["days without the previous session's 15:55 close (no signal)"] += 1
        session_open = opens[first] if first is not None else math.nan
        moves: dict[time, float] = {}
        for at, i in local.items():
            tau = (datetime.combine(day, at) + step).time()
            if first is not None:
                moves[tau] = abs(closes[i] / session_open - 1)
            past = history.get(tau)
            if (
                first is not None
                and prev_close is not None
                and past is not None
                and len(past) == BAND_SESSIONS
            ):
                sigma = sum(past) / BAND_SESSIONS
                base_up = max(float(session_open), prev_close)
                base_down = min(float(session_open), prev_close)
                upper[i] = base_up * (1 + sigma)
                lower[i] = base_down * (1 - sigma)
        for tau, m in moves.items():
            history.setdefault(tau, deque(maxlen=BAND_SESSIONS)).append(m)
        prev_close = float(closes[final]) if final is not None else None
    return upper, lower, counts
