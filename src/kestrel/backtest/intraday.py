"""The intraday engine for index CFDs (P7, docs/rules.md, 2026-12-07).

Its own engine, like the forex one: the crypto engine the paper accounts use is never
touched. A strategy decides and this engine executes.

The strategy gives, at each 5-minute candle's close (closed candles only), a direction
(+1 long, -1 short, 0 nothing), a stop distance in price, and optionally a trailing
distance. The engine owns the clock and the fills:

- **Session (New York time, daylight saving followed).** A signal counts only at a close
  from ``entry_from`` to ``entry_to`` (09:40 to 15:00). It fills at the next candle's open,
  which must follow directly (same New York day, 5 minutes later) and open before
  ``flat_at``; otherwise the entry is skipped and counted. Every position is closed at the
  open of the first candle at or after ``flat_at`` (15:55), or at the close of the day's
  last candle if the day ends earlier (a half day), counted. One position at a time.
- **Fills at the bid and ask in the data.** A buy pays the ask and a sell receives the bid,
  so the spread is paid in full; it is recorded per trade.
- **Stops.** The initial stop is the entry fill minus (long) or plus (short) the signal's
  stop distance. Checked inside each candle on the side the position would exit at (a
  long's stop against the bid low, a short's against the ask high), from the entry candle
  on. A candle that opens beyond the stop fills at its open. The forced exit is checked
  before the stop, at the candle's open. After each close, a trailing distance moves the
  stop to the best mid price since entry minus (long) or plus (short) that distance, never
  backwards.
- **Sizing.** Units = ``risk`` x equity / stop distance, so a stop-out loses about
  ``risk`` of equity before the spread; notional (units x entry price) is capped at
  ``max_leverage`` x equity (ASIC's retail cap on major indices is 20:1), counted when it
  binds. A trade's R is its profit over its initial risk (units x stop distance).
- **No financing.** Positions are flat by 15:55 New York, before the 17:00 cut-off.
- **Other markets (crypto intraday, kestrel.ci_backtest).** ``step`` sets the bar length
  (5 minutes by default; hourly bars too); ``fee`` is a commission charged on each fill's
  notional, added to the trade's costs (``spread``) and taken from its P&L; ``flat_by`` moves
  a day's forced exit earlier (an exchange's early close, where the data keeps trading); and
  ``Sizing.min_notional`` skips an entry below the exchange's minimum order, counted.

Accounting is in the instrument's currency (USD). Results in R don't depend on it; the
equity curve is marked at each New York day's end, flat between trades.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from typing import Literal
from zoneinfo import ZoneInfo

import polars as pl

NEW_YORK = ZoneInfo("America/New_York")
STEP = timedelta(minutes=5)

Reason = Literal["stop", "close", "half-day"]


@dataclass(frozen=True)
class Session:
    entry_from: time = time(9, 40)
    entry_to: time = time(15, 0)
    flat_at: time = time(15, 55)


@dataclass(frozen=True)
class Sizing:
    initial_equity: float = 10_000.0
    risk: float = 0.01
    """Share of equity risked per trade (to the initial stop)."""
    max_leverage: float = 20.0
    min_notional: float = 0.0
    """An entry whose notional is below this is skipped and counted (Binance: 5 USDT)."""


@dataclass(frozen=True)
class Trade:
    side: int
    entry_time: datetime
    entry_price: float
    exit_time: datetime
    exit_price: float
    reason: Reason
    units: float
    stop_distance: float
    pnl: float
    """In the instrument's currency, after the spread (and any fee)."""
    spread: float
    """The costs paid: half the spread at each fill, plus any fee, in the instrument's
    currency."""

    @property
    def r(self) -> float:
        return self.pnl / (self.units * self.stop_distance)


@dataclass
class IntradayResult:
    instrument: str
    initial_equity: float
    trades: list[Trade]
    equity: pl.DataFrame
    """One row per New York day with candles: ``day`` and ``equity`` at its end."""
    counts: Counter[str] = field(default_factory=Counter)
    """Skipped entries, half-day exits and capped sizes: reported, never hidden."""

    @property
    def total_r(self) -> float:
        return sum(t.r for t in self.trades)


@dataclass
class _Position:
    side: int
    entry_time: datetime
    entry_price: float
    units: float
    stop_distance: float
    stop: float
    best: float
    day: date
    spread: float


def run_intraday(
    bars: pl.DataFrame,
    signals: pl.DataFrame,
    instrument: str = "",
    session: Session | None = None,
    sizing: Sizing | None = None,
    *,
    step: timedelta = STEP,
    fee: float = 0.0,
    flat_by: dict[date, time] | None = None,
) -> IntradayResult:
    """``bars``: ``open_time`` (UTC) with mid ``open/high/low/close`` and ``bid_*``/``ask_*``.
    ``signals``: one row per bar, in the same order: ``direction`` (+1, -1, 0), ``stop``
    (a price distance, read when a signal is taken) and ``trail`` (a price distance at each
    close, or null for no trailing on that close). ``fee``: a share of notional charged at
    each fill. ``flat_by``: days whose forced exit is earlier than ``session.flat_at``."""
    session = session or Session()
    sizing = sizing or Sizing()
    if signals.height != bars.height:
        raise ValueError("one signal row per bar")
    times: list[datetime] = bars["open_time"].to_list()
    if any(b <= a for a, b in pairwise(times)):
        raise ValueError("bars must be in time order, without duplicates")
    local = [t.astimezone(NEW_YORK) for t in times]
    mid_high, mid_low = bars["high"].to_list(), bars["low"].to_list()
    col = {c: bars[c].to_list() for c in ("bid_open", "bid_low", "bid_close",
                                          "ask_open", "ask_high", "ask_close")}  # fmt: skip
    bid_o, bid_l, bid_c = col["bid_open"], col["bid_low"], col["bid_close"]
    ask_o, ask_h, ask_c = col["ask_open"], col["ask_high"], col["ask_close"]
    direction = signals["direction"].to_list()
    stop_dist = signals["stop"].to_list()
    trail = signals["trail"].to_list()

    equity = sizing.initial_equity
    trades: list[Trade] = []
    counts: Counter[str] = Counter()
    days: dict[date, float] = {}
    pos: _Position | None = None
    pending: tuple[int, float] | None = None  # side, stop distance

    flat_by = flat_by or {}

    def flat_time(d: date) -> time:
        return min(session.flat_at, flat_by.get(d, session.flat_at))

    def close(price: float, at: datetime, reason: Reason, half_spread: float) -> None:
        nonlocal pos, equity
        assert pos is not None
        fees = fee * pos.units * (pos.entry_price + price)
        pnl = pos.side * pos.units * (price - pos.entry_price) - fees
        equity += pnl
        trades.append(Trade(pos.side, pos.entry_time, pos.entry_price, at, price, reason,
                            pos.units, pos.stop_distance, pnl,
                            pos.spread + pos.units * half_spread + fees))  # fmt: skip
        pos = None

    for i, t in enumerate(times):
        lt = local[i]
        # 1. A pending entry fills at this candle's open.
        if pending is not None:
            side, dist = pending
            pending = None
            price = ask_o[i] if side > 0 else bid_o[i]
            units = sizing.risk * equity / dist
            if units * price > sizing.max_leverage * equity:
                units = sizing.max_leverage * equity / price
                counts["size capped by leverage"] += 1
            half = (ask_o[i] - bid_o[i]) / 2
            if units * price < sizing.min_notional:
                counts["entry skipped: below the minimum order"] += 1
            else:
                pos = _Position(side, t, price, units, dist, price - side * dist, price,
                                lt.date(), units * half)  # fmt: skip
        # 2. The forced exit, at the open.
        if pos is not None and (lt.date() != pos.day or lt.time() >= flat_time(lt.date())):
            if lt.date() != pos.day:
                counts["exit on a later day (a gap in the candles)"] += 1
            price = bid_o[i] if pos.side > 0 else ask_o[i]
            close(price, t, "close", (ask_o[i] - bid_o[i]) / 2)
        # 3. The stop, inside the candle (a candle opening beyond it fills at its open).
        if pos is not None:
            if pos.side > 0 and bid_l[i] <= pos.stop:
                price = min(bid_o[i], pos.stop)
                close(price, t, "stop", (ask_o[i] - bid_o[i]) / 2)
            elif pos.side < 0 and ask_h[i] >= pos.stop:
                price = max(ask_o[i], pos.stop)
                close(price, t, "stop", (ask_o[i] - bid_o[i]) / 2)
        # 4. After the close: trail the stop, then end the day if this is its last candle.
        last_of_day = i + 1 == len(times) or local[i + 1].date() != lt.date()
        if pos is not None:
            tr = trail[i]
            if pos.side > 0:
                pos.best = max(pos.best, mid_high[i])
                if tr is not None:
                    pos.stop = max(pos.stop, pos.best - tr)
            else:
                pos.best = min(pos.best, mid_low[i])
                if tr is not None:
                    pos.stop = min(pos.stop, pos.best + tr)
            if last_of_day and (lt + step).time() <= flat_time(lt.date()):
                counts["half-day exit at the last candle's close"] += 1
                price = bid_c[i] if pos.side > 0 else ask_c[i]
                close(price, t + step, "half-day", (ask_c[i] - bid_c[i]) / 2)
        # 5. A signal at this close (only when flat, and only inside the entry window).
        close_time = (lt + step).time()
        d = direction[i]
        if pos is None and d and session.entry_from <= close_time <= session.entry_to:
            dist = stop_dist[i]
            ok_next = (
                i + 1 < len(times)
                and times[i + 1] == t + step
                and local[i + 1].date() == lt.date()
                and local[i + 1].time() < flat_time(lt.date())
            )
            if dist is None or not math.isfinite(dist) or dist <= 0:
                counts["signal without a usable stop distance"] += 1
            elif not ok_next:
                counts["entry skipped: the next candle is missing"] += 1
            else:
                pending = (1 if d > 0 else -1, float(dist))
        if last_of_day:
            days[lt.date()] = equity
    frame = pl.DataFrame(
        {"day": list(days), "equity": list(days.values())},
        schema={"day": pl.Date, "equity": pl.Float64},
    )
    return IntradayResult(instrument, sizing.initial_equity, trades, frame, counts)


# ---------- metrics ----------


@dataclass(frozen=True)
class IntradayMetrics:
    trades: int
    total_r: float
    win_rate: float
    median_r: float
    profit_factor: float
    """Gross profit over gross loss, after the spread (inf with no losses)."""
    r_without_best_5pct: float
    """Total R with the best 5% of trades (rounded up) taken out."""
    longest_losing_streak: int
    longest_without_high_days: int
    """Calendar days of the longest stretch without a new equity high."""
    max_drawdown: float
    sharpe: float
    """Daily returns on calendar days (equity carried over weekends), annualised by 365."""
    final_equity: float


def metrics(result: IntradayResult) -> IntradayMetrics:
    rs = [t.r for t in result.trades]
    n = len(rs)
    wins = sum(t.pnl for t in result.trades if t.pnl > 0)
    losses = -sum(t.pnl for t in result.trades if t.pnl < 0)
    best = sorted(rs, reverse=True)[: math.ceil(0.05 * n)] if n else []
    streak = longest = 0
    for r in rs:
        streak = streak + 1 if r < 0 else 0
        longest = max(longest, streak)
    daily = calendar_equity(result)
    peak, peak_day, worst, under = -math.inf, None, 0.0, 0
    for day, eq in daily:
        if eq > peak:
            peak, peak_day = eq, day
        else:
            assert peak_day is not None
            under = max(under, (day - peak_day).days)
            worst = min(worst, eq / peak - 1)
    returns = [b / a - 1 for (_, a), (_, b) in pairwise(daily)]
    sharpe = math.nan
    if len(returns) > 1:
        mean = sum(returns) / len(returns)
        sd = math.sqrt(sum((x - mean) ** 2 for x in returns) / (len(returns) - 1))
        sharpe = mean / sd * math.sqrt(365) if sd > 0 else math.nan
    ordered = sorted(rs)
    median = (
        math.nan
        if not n
        else ordered[n // 2]
        if n % 2
        else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    )
    return IntradayMetrics(
        trades=n,
        total_r=sum(rs),
        win_rate=sum(1 for r in rs if r > 0) / n if n else math.nan,
        median_r=median,
        profit_factor=wins / losses if losses > 0 else math.inf,
        r_without_best_5pct=sum(rs) - sum(best),
        longest_losing_streak=longest,
        longest_without_high_days=under,
        max_drawdown=worst,
        sharpe=sharpe,
        final_equity=daily[-1][1] if daily else result.initial_equity,
    )


def calendar_equity(result: IntradayResult) -> list[tuple[date, float]]:
    """Equity on every calendar day from the first to the last, carried forward."""
    rows = dict(zip(result.equity["day"].to_list(), result.equity["equity"].to_list(),
                    strict=True))  # fmt: skip
    if not rows:
        return []
    day, last = min(rows), max(rows)
    out, eq = [], result.initial_equity
    while day <= last:
        eq = rows.get(day, eq)
        out.append((day, eq))
        day += timedelta(days=1)
    return out


def random_directions(signals: pl.DataFrame, seed: int) -> pl.DataFrame:
    """The same signal bars with each direction replaced by a coin flip (the random-direction
    control): stops and trailing distances unchanged."""
    import random

    rnd = random.Random(seed)
    flipped = [(rnd.choice((1, -1)) if d else 0) for d in signals["direction"].to_list()]
    return signals.with_columns(pl.Series("direction", flipped, dtype=pl.Int8))
