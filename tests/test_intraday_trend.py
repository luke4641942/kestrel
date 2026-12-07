"""The intraday trend rule's signals (kestrel.strategies.intraday_trend)."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import polars as pl
import pytest

from kestrel.backtest.intraday import NEW_YORK
from kestrel.data import nyse
from kestrel.strategies import intraday_trend as it


def candles(days: list[date], path: dict[tuple[date, time], float] | None = None,
            seed: int = 0, start: time = time(4, 0), end: time = time(16, 55),
            drift: float = 0.0) -> pl.DataFrame:  # fmt: skip
    """5-minute mid candles each given day (New York times), a random walk unless ``path``
    fixes a candle's close; open = the previous close, high/low around them."""
    rnd = random.Random(seed)
    price, rows = 100.0, []
    for d in days:
        t = datetime.combine(d, start, NEW_YORK)
        while t.time() <= end:
            o = price
            price = (path or {}).get((d, t.time()), price * math.exp(drift + rnd.gauss(0, 0.001)))
            rows.append({"open_time": t.astimezone(UTC), "open": o, "high": max(o, price) + 0.01,
                         "low": min(o, price) - 0.01, "close": price})  # fmt: skip
            t += timedelta(minutes=5)
    return pl.DataFrame(rows).with_columns(pl.col("open_time").dt.cast_time_unit("us"))


def weekdays(first: date, n: int) -> list[date]:
    out: list[date] = []
    d = first
    while len(out) < n:
        if nyse.is_open(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def test_wilder_atr_by_hand() -> None:
    h = np.array([10, 11, 12, 13, 12.0])
    lo = np.array([9, 10, 10, 11, 9.0])
    c = np.array([9.5, 10.5, 11.5, 12.5, 10.0])
    atr = it.wilder_atr(h, lo, c, 2)
    # true ranges from candle 1: 1.5, 2.0, 2.0, 3.5
    assert math.isnan(atr[0])
    assert math.isnan(atr[1])
    assert atr[2] == pytest.approx((1.5 + 2.0) / 2)
    assert atr[3] == pytest.approx((1.75 * 1 + 2.0) / 2)
    assert atr[4] == pytest.approx((1.875 + 3.5) / 2)


def test_the_noise_band_by_hand() -> None:
    days = weekdays(date(2010, 3, 1), 16)
    at = time(10, 0)  # the candle opening 10:00 closes at tau 10:05
    path = {}
    for k, d in enumerate(days):
        path[(d, time(9, 25))] = 100.0  # so the 09:30 candle opens at 100
        path[(d, time(9, 30))] = 100.0
        path[(d, at)] = 100.0 * (1 + 0.001 * (k + 1))  # move at 10:05: 0.1%, 0.2%, ...
        path[(d, time(15, 55))] = 100.0
    bars = candles(days, path, start=time(9, 0))
    times = bars["open_time"].to_list()
    upper, lower, counts = it.noise_band(times, bars["open"].to_numpy(), bars["close"].to_numpy())

    def at_day(d: date) -> int:
        local = [t.astimezone(NEW_YORK) for t in times]
        return next(k for k, lt in enumerate(local) if lt.date() == d and lt.time() == at)

    i = at_day(days[15])
    sigma = sum(0.001 * (k + 1) for k in range(1, 15)) / 14  # the 14 sessions before day 16
    assert upper[i] == pytest.approx(100.0 * (1 + sigma))
    assert lower[i] == pytest.approx(100.0 * (1 - sigma))
    j = next(k for k, t in enumerate(times) if t.astimezone(NEW_YORK).date() == days[13]
             and t.astimezone(NEW_YORK).time() == at)  # fmt: skip
    assert math.isnan(upper[j])  # 13 earlier sessions: no band yet
    k15 = next(k for k, t in enumerate(times) if t.astimezone(NEW_YORK).date() == days[14]
               and t.astimezone(NEW_YORK).time() == at)  # fmt: skip
    # The first session gives no signal (no previous close) but its move still counts.
    assert upper[k15] == pytest.approx(100.0 * (1 + sum(0.001 * (k + 1) for k in range(14)) / 14))
    assert counts["days without the previous session's 15:55 close (no signal)"] == 1


def test_a_holiday_session_gives_no_signal_and_adds_nothing() -> None:
    holiday = date(2010, 1, 18)  # Martin Luther King Jr. Day
    assert not nyse.is_open(holiday)
    bars = candles([date(2010, 1, 15), holiday, date(2010, 1, 19)])
    _, _, counts = it.noise_band(bars["open_time"].to_list(), bars["open"].to_numpy(),
                                 bars["close"].to_numpy())  # fmt: skip
    assert counts["NYSE holiday sessions left out"] == 1


def test_signals_never_read_ahead() -> None:
    days = weekdays(date(2010, 3, 1), 30)
    bars = candles(days, seed=3, drift=0.0002)
    full = it.signals(bars).frame
    for cut in (bars.height // 2, bars.height - 37, bars.height - 400):
        part = it.signals(bars.head(cut)).frame
        assert part.equals(full.head(cut)), cut


def test_a_clean_run_up_signals_long_and_its_mirror_short() -> None:
    days = weekdays(date(2010, 3, 1), 20)
    up = candles(days, seed=1)
    last = days[-1]
    # On the last day, from 10:30, a clean straight climb of 0.1% a candle.
    rows = up.to_dicts()
    price = None
    for r in rows:
        lt = r["open_time"].astimezone(NEW_YORK)
        if lt.date() == last and lt.time() >= time(10, 30):
            price = price * 1.001 if price else r["open"]
            r.update(open=price / 1.001, close=price, high=price + 0.001, low=price / 1.001 - 0.001)
    up = pl.DataFrame(rows).with_columns(pl.col("open_time").dt.cast_time_unit("us"))
    s = it.signals(up).frame
    lt = [t.astimezone(NEW_YORK) for t in up["open_time"]]
    late = [d for d, t in zip(s["direction"], lt, strict=True)
            if t.date() == last and time(11, 0) <= t.time() <= time(14, 0)]  # fmt: skip
    assert 1 in late
    assert -1 not in late
    mirror = up.with_columns(
        (200 - pl.col("open")).alias("open"), (200 - pl.col("close")).alias("close"),
        (200 - pl.col("low")).alias("high"), (200 - pl.col("high")).alias("low"),
    )  # fmt: skip
    m = it.signals(mirror).frame
    assert [-x for x in m["direction"]] == s["direction"].to_list()
    assert min(s["stop"].drop_nulls().to_list()) > 0
    assert s["trail"].drop_nulls().to_list() == pytest.approx(
        [x * it.TRAIL_ATR / it.STOP_ATR for x in s["stop"].drop_nulls()]
    )
