"""Index CFD strategies (P7): the registry of ``ix:`` keys.

An index strategy reads one instrument's 5-minute candles (kestrel.data.index_cfd) and gives,
at each candle's close, a direction, a stop distance and a trailing distance; the intraday
engine (kestrel.backtest.intraday) owns the clock and the fills. Keys start with ``ix:`` so
a note's implementation says which market it trades (kestrel.markets).

A key is registered when its note is drafted, before its code exists, so the note can be
frozen first (the way studies are, kestrel.research.STUDIES); the value says what will run
it.
"""

from __future__ import annotations

IX_STRATEGIES: dict[str, str] = {
    # The intraday trend rule from a viewer's published backtest (Luke, 2026-12-07; note
    # an-intraday-trend-rule-on-the-nasdaq-before-2020): drafted before its code exists.
    "ix:intraday-trend": "kestrel ix-backtest intraday-trend",
    # A value-area rule from a published livestream test (Luke, 2026-12-16; note
    # a-value-area-pullback-rule-on-the-nasdaq-before-2020): drafted before its code exists.
    "ix:value-area": "kestrel ix-backtest value-area",
}
