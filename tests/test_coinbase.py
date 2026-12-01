"""Coinbase's pre-Binance daily candles (kestrel.data.coinbase) and runs on that venue: the
candle conversion, paging, the end date, the venue guard, and the CLI's gate."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.backtest.runs import RunRequest, execute, same_setup_earlier
from kestrel.cli import app
from kestrel.config import load_config
from kestrel.data import coinbase
from kestrel.data.binance_vision import Month
from kestrel.data.schema import KLINE_SCHEMA, Interval
from kestrel.data.store import ParquetStore

REPO_CONFIG = Path(__file__).resolve().parents[1] / "kestrel.toml"


def ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def test_candles_become_kline_bars_in_order() -> None:
    d0 = date(2015, 7, 20)
    rows = [  # newest first, as Coinbase sends them; one outside the range
        [ts(d0 + timedelta(days=1)), 270.0, 290.0, 280.0, 285.0, 10.0],
        [ts(d0), 260.0, 282.0, 275.0, 280.0, 20.0],
        [ts(d0 - timedelta(days=1)), 1.0, 1.0, 1.0, 1.0, 1.0],
    ]
    got = coinbase.candles(rows, d0, d0 + timedelta(days=5))
    assert list(got.schema) == list(KLINE_SCHEMA)
    assert got["open_time"].to_list() == [
        datetime(2015, 7, 20, tzinfo=UTC), datetime(2015, 7, 21, tzinfo=UTC),
    ]  # fmt: skip
    assert got.row(0, named=True) | {"open_time": None} == {
        "open_time": None, "open": 275.0, "high": 282.0, "low": 260.0, "close": 280.0,
        "volume": 20.0, "quote_volume": 20.0 * 280.0, "trade_count": 0,
        "taker_buy_base_volume": 0.0, "taker_buy_quote_volume": 0.0,
    }  # fmt: skip


def test_fetch_pages_300_days_and_stops_before_binance() -> None:
    asked: list[tuple[str, str]] = []

    def reply(request: httpx.Request) -> httpx.Response:
        start, end = request.url.params["start"], request.url.params["end"]
        asked.append((start, end))
        first = date.fromisoformat(start[:10])
        last = date.fromisoformat(end[:10])
        days = (last - first).days + 1
        rows = [[ts(first + timedelta(days=k)), 1.0, 2.0, 1.5, 1.5, 1.0] for k in range(days)]
        return httpx.Response(200, json=rows[::-1])

    http = httpx.Client(transport=httpx.MockTransport(reply))
    got = coinbase.fetch(
        "BTC-USD", http, date(2016, 1, 1), date(2016, 12, 31), sleep=lambda _: None
    )
    assert got.height == 366
    assert len(asked) == 2
    assert asked[0] == ("2016-01-01T00:00:00Z", "2016-10-26T00:00:00Z")
    with pytest.raises(ValueError, match="before Binance"):
        coinbase.fetch("BTC-USD", http, date(2017, 8, 1), date(2017, 8, 17))
    assert date(2017, 8, 16) == coinbase.LAST
    assert coinbase.PRODUCTS["BTCUSDT"] == ("BTC-USD", date(2015, 7, 20))


def test_a_run_and_its_store_must_be_the_same_venue(tmp_path: Path) -> None:
    request = RunRequest(
        "trend-vol-target", "BTCUSDT", Interval.D1, Month(2016, 1), Month(2016, 6),
        Decimal("330"), venue="coinbase",
    )  # fmt: skip
    with pytest.raises(ValueError, match="needs a coinbase store"):
        execute(request, ParquetStore(tmp_path), load_config(REPO_CONFIG))


def test_a_repeat_check_tells_venues_apart() -> None:
    request = RunRequest(
        "trend-vol-target", "BTCUSDT", Interval.D1, Month(2015, 7), Month(2017, 8),
        Decimal("330"), research=("a-note", 2), venue="coinbase",
    )  # fmt: skip
    run = {
        "research": {"slug": "a-note", "version": 1}, "strategy": "trend-vol-target",
        "params": {"fast_days": 20, "mid_days": 60, "slow_days": 120, "vol_days": 30,
                   "target_vol_pct": 50},
        "symbol": "BTCUSDT", "interval": "1d", "start": "2015-07", "end": "2017-08",
        "initial_cash": "330",
    }  # fmt: skip
    assert same_setup_earlier([run], request) is None  # the earlier run was Binance's
    assert same_setup_earlier([run | {"venue": "coinbase"}], request) is not None


def test_a_coinbase_backtest_needs_a_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["backtest", "BTCUSDT", "--start", "2016-01", "--end", "2016-06",
              "--strategy", "trend-vol-target", "--venue", "coinbase",
              "--data-dir", str(tmp_path), "--config", str(REPO_CONFIG)],
    )  # fmt: skip
    assert got.exit_code == 2
    assert "needs the frozen note" in got.output
    bad = CliRunner().invoke(app, ["backtest", "BTCUSDT", "--start", "2016-01", "--end",
                                   "2016-06", "--venue", "kraken"])  # fmt: skip
    assert bad.exit_code == 2
