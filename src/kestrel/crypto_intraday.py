"""Crypto intraday strategies: the registry of ``ci:`` keys.

A crypto intraday strategy trades Binance spot inside the New York session, on 5-minute
candles or hourly bars built from them, through the intraday engine
(kestrel.backtest.intraday) rather than the daily crypto engine, so it has its own command.
Its runs are crypto trials, in the main pool: the ``ci:`` prefix names the engine, not a
market (kestrel.markets reads it as crypto).

A key is registered when its note is drafted, before its code exists, so the note can be
frozen first (as kestrel.ix_strategy does for index CFDs); the value says what will run it.
"""

from __future__ import annotations

CI_STRATEGIES: dict[str, str] = {
    # The Nasdaq intraday trend rule (findings 71) carried to BTC and ETH, at its own 5
    # minutes and on hourly bars (Luke, 2026-12-07): drafted before its code exists.
    "ci:intraday-trend": "kestrel ci-backtest intraday-trend",
}
