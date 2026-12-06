"""The intraday engine for index CFDs (kestrel.backtest.intraday): every fill by hand."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import polars as pl
import pytest

from kestrel.backtest.intraday import NEW_YORK, Session, Sizing, run_intraday

SPREAD = 1.0
Q = tuple[float, float, float, float]


def day_bars(day: date, prices: dict[time, Q] | None = None, last: time = time(16, 55),
             skip: tuple[time, ...] = ()) -> list[dict[str, object]]:  # fmt: skip
    """5-minute candles from 09:00 to ``last`` New York, mid flat at 100 unless given."""
    prices = prices or {}
    out = []
    t = datetime.combine(day, time(9, 0), NEW_YORK)
    while t.time() <= last:
        if t.time() not in skip:
            o, h, lo, c = prices.get(t.time(), (100.0, 100.0, 100.0, 100.0))
            row: dict[str, object] = {"open_time": t.astimezone(UTC), "open": o, "high": h,
                                      "low": lo, "close": c}  # fmt: skip
            for side, k in (("bid", -SPREAD / 2), ("ask", SPREAD / 2)):
                for name, v in (("open", o), ("high", h), ("low", lo), ("close", c)):
                    row[f"{side}_{name}"] = v + k
            out.append(row)
        t += timedelta(minutes=5)
    return out


def frame(rows: list[dict[str, object]]) -> pl.DataFrame:
    return pl.DataFrame(rows).with_columns(pl.col("open_time").dt.cast_time_unit("us"))


def signals(bars: pl.DataFrame, at: dict[time, int], stop: float = 10.0,
            trail: float | None = None) -> pl.DataFrame:  # fmt: skip
    """A direction on the candle *closing* at each given time."""
    closes = [(t.astimezone(NEW_YORK) + timedelta(minutes=5)).time() for t in bars["open_time"]]
    return pl.DataFrame(
        {
            "direction": [at.get(c, 0) for c in closes],
            "stop": [stop] * bars.height,
            "trail": [trail] * bars.height,
        },
        schema={"direction": pl.Int8, "stop": pl.Float64, "trail": pl.Float64},
    )


DAY = date(2010, 1, 15)  # a winter Friday: New York is UTC-5
SIZE = Sizing(initial_equity=10_000, risk=0.01, max_leverage=1_000)


def test_a_long_held_to_the_forced_exit() -> None:
    bars = frame(day_bars(DAY, {time(15, 55): (110.0, 110.0, 110.0, 110.0)}))
    r = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE)
    (t,) = r.trades
    assert t.entry_time == datetime(2010, 1, 15, 14, 40, tzinfo=UTC)  # 09:40 New York
    assert t.entry_price == 100.5  # the ask
    assert t.exit_time == datetime(2010, 1, 15, 20, 55, tzinfo=UTC)  # 15:55 New York
    assert (t.exit_price, t.reason) == (109.5, "close")  # the bid at 15:55's open
    assert t.units == pytest.approx(0.01 * 10_000 / 10.0)
    assert t.pnl == pytest.approx(10.0 * 9.0)
    assert t.r == pytest.approx(0.9)
    assert t.spread == pytest.approx(10.0 * 0.5 * 2)
    assert r.equity["equity"].to_list() == [pytest.approx(10_090.0)]


def test_a_stop_inside_the_candle_and_a_gap_through_it() -> None:
    bars = frame(day_bars(DAY, {time(10, 0): (100.0, 100.0, 85.0, 95.0)}))
    (t,) = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE).trades
    assert (t.reason, t.exit_price) == ("stop", 90.5)  # entry 100.5 less the 10 stop
    assert t.r == pytest.approx(-1.0)
    gap = frame(day_bars(DAY, {time(10, 0): (80.0, 80.0, 79.0, 80.0)}))
    (g,) = run_intraday(gap, signals(gap, {time(9, 40): 1}), sizing=SIZE).trades
    assert (g.reason, g.exit_price) == ("stop", 79.5)  # opened through it: the bid open
    assert g.r == pytest.approx(-2.1)


def test_a_short_stops_on_the_ask() -> None:
    bars = frame(day_bars(DAY, {time(10, 0): (100.0, 110.0, 100.0, 105.0)}))
    (t,) = run_intraday(bars, signals(bars, {time(9, 40): -1}), sizing=SIZE).trades
    assert t.entry_price == 99.5  # the bid
    assert (t.reason, t.exit_price) == ("stop", 109.5)
    assert t.r == pytest.approx(-1.0)


def test_the_trailing_stop_follows_the_best_price_and_never_backs_off() -> None:
    prices = {
        time(10, 0): (100.0, 120.0, 100.0, 120.0),  # best 120: trail to 120 - 5 = 115
        time(10, 5): (120.0, 120.0, 116.0, 117.0),  # the bid low 115.5 doesn't reach it
        time(10, 10): (117.0, 117.0, 110.0, 110.0),  # the bid low 109.5 does
    }
    bars = frame(day_bars(DAY, prices))
    (t,) = run_intraday(bars, signals(bars, {time(9, 40): 1}, trail=5.0), sizing=SIZE).trades
    assert (t.reason, t.exit_price) == ("stop", 115.0)
    assert t.exit_time == datetime(2010, 1, 15, 15, 10, tzinfo=UTC)


def test_signals_count_only_inside_the_window_and_one_position_at_a_time() -> None:
    bars = frame(day_bars(DAY))
    r = run_intraday(
        bars, signals(bars, {time(9, 35): 1, time(15, 5): 1, time(9, 45): 1, time(9, 50): -1}),
        sizing=SIZE,
    )  # fmt: skip
    assert [(t.side, t.entry_time) for t in r.trades] == [
        (1, datetime(2010, 1, 15, 14, 45, tzinfo=UTC))
    ]
    assert r.trades[0].reason == "close"
    edge = run_intraday(bars, signals(bars, {time(15, 0): 1}), sizing=SIZE)
    assert len(edge.trades) == 1  # 15:00 is inside the window


def test_a_missing_next_candle_skips_the_entry_and_counts_it() -> None:
    bars = frame(day_bars(DAY, skip=(time(9, 40),)))
    r = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE)
    assert r.trades == []
    assert r.counts["entry skipped: the next candle is missing"] == 1


def test_a_half_day_exits_at_its_last_close() -> None:
    bars = frame(day_bars(DAY, last=time(12, 55)))
    r = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE)
    (t,) = r.trades
    assert t.reason == "half-day"
    assert t.exit_time == datetime(2010, 1, 15, 18, 0, tzinfo=UTC)  # 13:00 New York
    assert r.counts["half-day exit at the last candle's close"] == 1


def test_daylight_saving_moves_the_session_in_utc() -> None:
    summer = date(2010, 7, 15)  # New York is UTC-4
    bars = frame(day_bars(summer))
    (t,) = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE).trades
    assert t.entry_time == datetime(2010, 7, 15, 13, 40, tzinfo=UTC)
    assert t.exit_time == datetime(2010, 7, 15, 19, 55, tzinfo=UTC)


def test_sizing_risks_a_share_of_equity_and_leverage_caps_it() -> None:
    days = day_bars(DAY, {time(15, 55): (110.0, 110.0, 110.0, 110.0)})
    days += day_bars(date(2010, 1, 19), {time(15, 55): (110.0, 110.0, 110.0, 110.0)})
    bars = frame(days)
    r = run_intraday(bars, signals(bars, {time(9, 40): 1}), sizing=SIZE)
    first, second = r.trades
    assert second.units == pytest.approx(0.01 * (10_000 + first.pnl) / 10.0)
    capped = run_intraday(bars, signals(bars, {time(9, 40): 1}, stop=0.01),
                          sizing=Sizing(10_000, 0.01, 20.0))  # fmt: skip
    assert capped.trades[0].units == pytest.approx(20 * 10_000 / 100.5)
    assert capped.counts["size capped by leverage"] == 2
    assert r.equity.height == 2


def test_bad_inputs_are_refused() -> None:
    bars = frame(day_bars(DAY))
    with pytest.raises(ValueError, match="one signal row"):
        run_intraday(bars, signals(bars, {}).head(3))
    with pytest.raises(ValueError, match="time order"):
        run_intraday(bars.reverse(), signals(bars, {}))
    zero = run_intraday(bars, signals(bars, {time(9, 40): 1}, stop=0.0), sizing=SIZE)
    assert zero.trades == []
    assert zero.counts["signal without a usable stop distance"] == 1


def test_the_session_defaults_are_the_notes() -> None:
    s = Session()
    assert (s.entry_from, s.entry_to, s.flat_at) == (time(9, 40), time(15, 0), time(15, 55))
