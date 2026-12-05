"""The month-end fix flow as an account (note trading-the-month-end-hedge-flow-into-the-4pm;
``kestrel fx-study month-end-fix-account``; a counted trial in the forex pool).

The study's rule exactly (``kestrel.studies.month_end_fix``, findings 67): on each month's
last weekday, where a currency's stock market beat (or lagged) the S&P 500 by more than the
threshold through the day before, sell (or buy) the currency against USD over the OANDA
hourly bar ending at 16:00 London, paying the ask to buy and receiving the bid to sell.

The account: A$500 at 2007-04. Each trade's notional is 3/7 of equity at the fix hour's
open (the 7 together never pass the 3x gross cap); all of a month's trades open and close
together. A trade's P&L is earned in USD on a USD notional (equity in AUD times the AUDUSD
mid at the open) and brought back to AUD at the AUDUSD mid at the close. No position
crosses 17:00 New York, so no financing. Equity is flat between trades.

The forex engine trades daily bars, so this simulator builds the same ``FxResult`` it would:
one equity row per month-end (closing at the fix hour's end), two fills per trade (in and
out), the spread paid. Metrics, the 2-year windows, the break-even spread, saving, and the
deflated Sharpe are then the forex runs' own (``kestrel.backtest.fx_runs``).

The control (the note's benchmark, not a trial): the same months, currencies, hours and
sizes, always selling USD (buying the currency): the month-end dollar drift.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import polars as pl

from kestrel.backtest.fx_engine import FxFill, FxResult
from kestrel.backtest.fx_runs import FxMetrics
from kestrel.studies import month_end_fix as mef

THRESHOLD = 0.02
NEIGHBOURS = (0.01, 0.03)
SIZE = 3 / 7
CASH = 500.0
ACCOUNT = "AUD"
MIN_TRADES = 30
DRAWDOWN_LIMIT = -0.5
BREADTH = 5
WIDER_BREADTH = 9
"""The revival's breadth: 9 of 13 (the earlier 5 of 7, scaled)."""
WIDER_SIZE = 3 / 13
BREAK_EVEN = 2.0
DSR_BAR = 0.95


@dataclass(frozen=True)
class Trade:
    at: datetime
    currency: str
    buy: bool
    """Bought the currency (sold USD)."""
    notional: float
    """In AUD."""
    pnl: float
    """Net, in AUD."""
    spread: float
    """The spread paid, in AUD."""


@dataclass
class Account:
    result: FxResult
    trades: list[Trade]
    left_out: Counter[str] = field(default_factory=Counter)
    currencies: tuple[str, ...] = mef.CURRENCIES

    def by_currency(self) -> dict[str, float]:
        out = dict.fromkeys(self.currencies, 0.0)
        for t in self.trades:
            out[t.currency] += t.pnl
        return out


def simulate(
    data: mef.Data,
    threshold: float = THRESHOLD,
    control: bool = False,
    cash: float = CASH,
    name: str = "month-end-fix",
    currencies: tuple[str, ...] = mef.CURRENCIES,
    size: float = SIZE,
) -> Account:
    """``size`` is each trade's share of equity: the 3x gross cap split across ``currencies``
    (3/7 on the 7, 3/13 on the revival's 13)."""
    equity = cash
    rows: dict[str, list[object]] = {"close_time": [], "equity": [], "gross": [], "net": []}
    fills: list[FxFill] = []
    trades: list[Trade] = []
    left: Counter[str] = Counter()
    spread_total = 0.0
    aud_pair = data.hours.get("AUDUSD", {})
    for m in mef.months():
        day = mef.last_weekday(m)
        through = mef.previous_weekday(day)
        hour = mef.fix_hour(day)
        aud = aud_pair.get(hour)
        if aud is None:
            left["no AUDUSD bar (month not traded)"] += 1
            continue
        notional = size * equity
        month_pnl = gross = net = 0.0
        for c in currencies:
            pair, sign = mef.ALL_PAIRS[c]
            bar = data.hours.get(pair, {}).get(hour)
            if bar is None:
                left[f"{c}: no fix-hour bar"] += 1
                continue
            gap = mef.equity_gap(data.index, c, m, through)
            if gap is None:
                left[f"{c}: an index close missing"] += 1
                continue
            if abs(gap) <= threshold:
                continue
            buy = True if control else gap < 0
            r_net = mef.trade_net(bar, sign, buy)
            r_mid = (1 if buy else -1) * sign * math.log(bar.close_mid / bar.open_mid)
            usd = notional * aud.open_mid
            pnl = usd * math.expm1(r_net) / aud.close_mid
            spread = usd * (math.expm1(r_mid) - math.expm1(r_net)) / aud.close_mid
            month_pnl += pnl
            spread_total += spread
            gross += size
            net += size if buy else -size
            trades.append(Trade(hour, c, buy, notional, pnl, spread))
            units = 1.0 if buy == (sign > 0) else -1.0
            fills.append(FxFill(hour, pair, units, bar.ask_open if units > 0 else bar.bid_open,
                                spread / 2, notional))  # fmt: skip
            fills.append(FxFill(hour + timedelta(hours=1), pair, -units,
                                bar.bid_close if units > 0 else bar.ask_close, spread / 2,
                                notional))  # fmt: skip
        equity += month_pnl
        rows["close_time"].append(hour + timedelta(hours=1))
        rows["equity"].append(equity)
        rows["gross"].append(gross)
        rows["net"].append(net)
        if equity <= 0:
            break
    frame = pl.DataFrame(
        rows,
        schema={"close_time": pl.Datetime("us", "UTC"), "equity": pl.Float64,
                "gross": pl.Float64, "net": pl.Float64},
    )  # fmt: skip
    result = FxResult(
        strategy=name if not control else f"{name} control (sell USD)",
        pairs=tuple(mef.ALL_PAIRS[c][0] for c in currencies),
        initial_equity=cash,
        account_currency=ACCOUNT,
        equity=frame,
        fills=fills,
        spread_cost=spread_total,
        wiped_out=frame["close_time"][-1] if frame.height and equity <= 0 else None,
    )
    return Account(result, trades, left, tuple(currencies))


# ---------- the scorecard ----------


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


def scorecard(m: FxMetrics, control: FxMetrics, dsr: float | None,
              by_currency: dict[str, float], trades: int,
              breadth: int = BREADTH) -> list[Check]:  # fmt: skip
    """Tests (1a)-(6) of the note, in order."""
    positive = [c for c, v in by_currency.items() if v > 0]
    profit = m.final_equity > CASH
    return [
        Check("1a. Sharpe above zero after the spread", m.sharpe > 0, f"{m.sharpe:.2f}"),
        Check(
            "1b. Sharpe above the control's (sell USD every month-end)",
            m.sharpe > control.sharpe,
            f"{m.sharpe:.2f} vs {control.sharpe:.2f}",
        ),
        Check(
            "2. Deflated Sharpe at least 95% (forex pool)",
            dsr is not None and dsr >= DSR_BAR,
            "n/a" if dsr is None else f"{dsr:.0%}",
        ),
        Check(
            "3. Sharpe above zero in half the 2-year windows",
            m.windows > 0 and 2 * m.windows_positive >= m.windows,
            f"{m.windows_positive} of {m.windows}",
        ),
        Check(
            "4. Break-even spread at least 2x",
            profit and m.spread_break_even >= BREAK_EVEN,
            f"{m.spread_break_even:.1f}x" if profit else "no profit",
        ),
        Check(
            "5. 30+ trades, drawdown within -50%, never wiped out",
            trades >= MIN_TRADES and m.max_drawdown >= DRAWDOWN_LIMIT and not m.wiped_out,
            f"{trades} trades, drawdown {m.max_drawdown:.1%}",
        ),
        Check(
            f"6. Net P&L positive on {breadth} of the {len(by_currency)} currencies",
            len(positive) >= breadth,
            f"{len(positive)} of {len(by_currency)}: "
            + ", ".join(f"{c} {v:+.2f}" for c, v in by_currency.items()),
        ),
    ]


def neighbour_passes(m: FxMetrics, control: FxMetrics) -> bool:
    """Test (7) for one neighbour: Sharpe above zero and above its own control's."""
    return m.sharpe > 0 and m.sharpe > control.sharpe
