"""The Monitoring Tag short study (note shorting-coins-given-binance-s-monitoring-tag): the
frozen events, tags in force, the short's window, funding and liquidation, the volume-
matched control, the verdicts on synthetic markets, and the note gate."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import tag_short as ts

HOLDOUT = date(2025, 11, 1)
TIERS = [(500e6, 0.0001), (100e6, 0.0003), (20e6, 0.0008), (0.0, 0.0015)]


def test_the_events_are_the_frozen_notes_and_stop_before_the_holdout() -> None:
    assert len(ts.EVENTS) == 13
    assert sum(len(c) for _, c in ts.EVENTS) == 97
    assert all(d + timedelta(days=ts.HOLD_DAYS + 1) < HOLDOUT for d, _ in ts.EVENTS)
    assert "WAN" not in {c for _, cs in ts.EVENTS for c in cs}


def test_tags_in_force_drop_removed_ones() -> None:
    assert "ZEN" in ts.tagged_before(date(2024, 4, 3))
    assert "ZEN" not in ts.tagged_before(date(2024, 10, 3))  # removed 2024-07-01
    assert "BETA" in ts.tagged_before(date(2024, 1, 4))
    assert "BETA" not in ts.tagged_before(date(2023, 10, 4))  # not before its own day


def test_band_by_volume() -> None:
    assert ts.band(600e6, TIERS) == 0.0001
    assert ts.band(25e6, TIERS) == 0.0008
    assert ts.band(1e6, TIERS) == 0.0015
    assert ts.band(None, TIERS) == 0.0015


def bars(start: date, prices: list[float], volume: float = 1e6,
         highs: dict[int, float] | None = None) -> ts.Bars:  # fmt: skip
    """Daily bars from ``start``: each day opens at the price and closes at the next."""
    out: ts.Bars = {}
    for k, p in enumerate(prices[:-1]):
        nxt = prices[k + 1]
        out[start + timedelta(days=k)] = {
            "open": p, "close": nxt, "high": (highs or {}).get(k, max(p, nxt)),
            "quote_volume": volume,
        }  # fmt: skip
    return out


DAY0 = date(2024, 7, 1)


def test_the_short_runs_day_1_open_to_day_31_open_with_funding_in_between() -> None:
    prices = [100.0] * 2 + [100 - k for k in range(1, 40)]
    perp = bars(DAY0, prices)
    entry, exit_ = perp[DAY0 + timedelta(days=1)]["open"], perp[DAY0 + timedelta(days=31)]["open"]
    rates = pl.DataFrame({
        "time": [datetime(2024, 7, 2, 0, tzinfo=UTC), datetime(2024, 7, 2, 8, tzinfo=UTC),
                 datetime(2024, 8, 1, 0, tzinfo=UTC), datetime(2024, 8, 1, 8, tzinfo=UTC)],
        "rate": [0.5, 0.01, 0.02, 0.5],
    })  # fmt: skip
    got = ts.short_window("X", DAY0, "XUSDT", perp, rates, 0.0015)
    assert isinstance(got, ts.TagShort)
    assert got.short_return == pytest.approx((entry - exit_) / entry)
    assert got.funding == pytest.approx(0.03)  # after entry, up to the exit's open
    assert got.round_trip == pytest.approx(2 * (0.0005 + 0.0015))
    assert got.nights == 30
    assert got.flag is None


def test_a_squeeze_liquidates_at_2x_and_a_stopped_perp_is_flagged() -> None:
    prices = [100.0] * 45
    perp = bars(DAY0, prices, highs={10: 150.0})
    got = ts.short_window("X", DAY0, "XUSDT", perp, None, 0.0)
    assert isinstance(got, ts.TagShort)
    assert got.liquidated(2)
    assert not got.liquidated(1)
    assert got.net(2) == pytest.approx(-0.45)
    assert "no funding" in (got.flag or "")
    short = {d: b for d, b in perp.items() if d < DAY0 + timedelta(days=12)}
    stopped = ts.short_window("X", DAY0, "XUSDT", short, None, 0.0)
    assert isinstance(stopped, ts.TagShort)
    assert "perp stopped" in (stopped.flag or "")
    late = {d: b for d, b in perp.items() if d > DAY0 + timedelta(days=1)}
    assert isinstance(ts.short_window("X", DAY0, "XUSDT", late, None, 0.0), str)


def test_the_control_is_the_nearest_volume_among_eligible_coins() -> None:
    start = DAY0 - timedelta(days=40)
    flat = [1.0] * 80
    cands = {f"C{v}": bars(start, flat, volume=float(v)) for v in (1, 5, 9, 11, 50, 1000)}
    cands["TAGGED"] = bars(start, flat, volume=10.0)
    cands["NEW"] = bars(DAY0 - timedelta(days=5), [1.0] * 50, volume=10.0)  # no 30-day volume
    got = ts.control(DAY0, 10.0, cands, {"TAGGED"}, n=3)
    assert [c for c, _ in got] == ["C11", "C9", "C5"]


def market(fall: float, events: int = 13, seed: int = 2) -> tuple[dict, dict]:  # type: ignore[type-arg]
    """Perps and spot for the tagged coins (falling ``fall`` over each window) and 60
    untagged coins (flat with noise), 2023-06 to 2025-10."""
    rnd = random.Random(seed)
    start = date(2023, 6, 1)
    n = (date(2025, 10, 31) - start).days
    perps: dict[str, tuple[str, ts.Bars, None]] = {}
    spot: dict[str, ts.Bars] = {}
    for k in range(60):
        path = [100.0]
        for _ in range(n):
            path.append(path[-1] * (1 + rnd.gauss(0, 0.01)))
        spot[f"U{k}"] = bars(start, path, volume=1e6 * (1 + k / 10))
    for day0, coins in ts.EVENTS[:events]:
        for coin in coins:
            path, p = [], 100.0
            for i in range(n + 1):
                d = start + timedelta(days=i)
                if day0 + timedelta(days=1) <= d < day0 + timedelta(days=31):
                    p *= (1 - fall) ** (1 / 30)
                path.append(p * (1 + rnd.gauss(0, 0.002)))
            spot[coin] = bars(start, path, volume=2e6)
            perps[coin] = (f"{coin}USDT", bars(start, path, volume=2e6), None)
    return perps, spot


def test_a_real_fall_proceeds_none_is_killed_and_few_events_are_insufficient() -> None:
    perps, spot = market(0.2)
    strong = ts.run(perps, spot, {}, TIERS, HOLDOUT)
    assert len(strong.counted) == 13
    assert strong.test2
    assert strong.test3
    assert strong.verdict == "PROCEED"
    assert "Verdict: PROCEED" in ts.format_result(strong)
    perps, spot = market(0.0)
    assert ts.run(perps, spot, {}, TIERS, HOLDOUT).verdict == "KILL"
    perps, spot = market(0.2, events=5)
    assert ts.run(perps, spot, {}, TIERS, HOLDOUT).verdict == "INSUFFICIENT"


def test_a_coin_already_delisted_is_kept_out_of_the_control() -> None:
    perps, spot = market(0.2)
    delisted = {"U0": [date(2023, 7, 1)], "U1": [date(2025, 1, 1)]}
    r = ts.run(perps, spot, delisted, TIERS, HOLDOUT)
    first = r.events[0]  # 2023-07-26: U0 announced before, U1 not yet
    names = {c for c, _ in first.control}
    assert "U0" not in names
    assert len(first.control) == ts.CONTROL_N


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["short-study", "monitoring-tag", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "shorting-coins-given-binance-s-monitoring-tag" in got.output


def test_pairs_the_universe_excludes_are_never_controls(tmp_path: Path) -> None:
    import json

    from kestrel.data.schema import Interval
    from kestrel.data.store import ParquetStore

    store = ParquetStore(tmp_path)
    frame = pl.DataFrame({
        "open_time": [datetime(2026, 7, 1, tzinfo=UTC)], "open": [1.0], "high": [1.0],
        "low": [1.0], "close": [1.0], "volume": [1.0], "quote_volume": [1.0],
        "trade_count": [1], "taker_buy_base_volume": [0.0], "taker_buy_quote_volume": [0.0],
    })  # fmt: skip
    for symbol in ("ABCUSDT", "AAPLBUSDT"):
        store.write(symbol, Interval.D1, frame)
    (tmp_path / "universe").mkdir()
    (tmp_path / "universe" / "1d.json").write_text(
        json.dumps({"excluded": [{"symbol": "AAPLBUSDT", "reason": "tokenized stock or ETF"}]})
    )
    got = ts.load_spot(tmp_path, datetime(2026, 12, 1, tzinfo=UTC))
    assert set(got) == {"ABC"}
