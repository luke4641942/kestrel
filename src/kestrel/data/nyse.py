"""The New York Stock Exchange's full-day closures, for index CFD research (P7).

Index CFDs follow the futures market, which trades a short session on most exchange
holidays; on those days there is no stock-market price discovery, so an index note may
leave them out. Written from the exchange's rules, not a library:

- New Year's Day (1 January; on a Sunday, the Monday after; on a Saturday, no closure),
  Martin Luther King Jr. Day (third Monday of January), Washington's Birthday (third Monday
  of February), Good Friday, Memorial Day (last Monday of May), Juneteenth (19 June, from
  2022), Independence Day (4 July), Labor Day (first Monday of September), Thanksgiving
  (fourth Thursday of November) and Christmas (25 December). A fixed date on a Saturday is
  closed the Friday before, on a Sunday the Monday after (New Year's Day excepted, above).
- One-off closures: the national days of mourning for Presidents Ford (2007-01-02), Bush
  (2018-12-05) and Carter (2025-01-09), and Hurricane Sandy (2012-10-29 and 30). Earlier
  one-offs are before the data.

Early closes (13:00) are trading days (``early_close``): the day before Independence Day,
the day after Thanksgiving and Christmas Eve, each when the exchange is open that day. The
index CFD data ends its session there by itself; crypto keeps trading, so the crypto
intraday runs read the time from here.
"""

from __future__ import annotations

from datetime import date, timedelta

ONE_OFF = frozenset(
    {
        date(2007, 1, 2),
        date(2012, 10, 29),
        date(2012, 10, 30),
        date(2018, 12, 5),
        date(2025, 1, 9),
    }
)


def easter(year: int) -> date:
    """Western Easter Sunday (the anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month = (h + m - 7 * n + 114) // 31
    day = (h + m - 7 * n + 114) % 31 + 1
    return date(year, month, day)


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday (Monday 0) of a month; n = -1 for the last."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def holidays(year: int) -> set[date]:
    out = {
        _nth(year, 1, 0, 3),
        _nth(year, 2, 0, 3),
        easter(year) - timedelta(days=2),
        _nth(year, 5, 0, -1),
        _observed(date(year, 7, 4)),
        _nth(year, 9, 0, 1),
        _nth(year, 11, 3, 4),
        _observed(date(year, 12, 25)),
    }
    new_year = date(year, 1, 1)
    if new_year.weekday() != 5:
        out.add(_observed(new_year))
    if year >= 2022:
        out.add(_observed(date(year, 6, 19)))
    out |= {d for d in ONE_OFF if d.year == year}
    return out


def is_open(d: date) -> bool:
    """A weekday that isn't a full-day closure."""
    return d.weekday() < 5 and d not in holidays(d.year)


def early_close(d: date) -> bool:
    """A 13:00 close: 3 July, the Friday after Thanksgiving, or 24 December, when open."""
    if not is_open(d):
        return False
    thanksgiving = _nth(d.year, 11, 3, 4)
    return d in {date(d.year, 7, 3), thanksgiving + timedelta(days=1), date(d.year, 12, 24)}
