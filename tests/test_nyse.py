"""The NYSE closure calendar (kestrel.data.nyse), against the exchange's published lists."""

from __future__ import annotations

from datetime import date, timedelta

from kestrel.data import nyse


def test_2019_matches_the_published_list() -> None:
    assert nyse.holidays(2019) == {
        date(2019, 1, 1), date(2019, 1, 21), date(2019, 2, 18), date(2019, 4, 19),
        date(2019, 5, 27), date(2019, 7, 4), date(2019, 9, 2), date(2019, 11, 28),
        date(2019, 12, 25),
    }  # fmt: skip


def test_weekend_dates_move_and_new_years_on_a_saturday_is_not_observed() -> None:
    h = nyse.holidays(2022)
    assert date(2022, 6, 20) in h  # Juneteenth on a Sunday
    assert date(2022, 12, 26) in h  # Christmas on a Sunday
    assert not any(d.month == 1 and d.day < 3 for d in h)  # 1 January a Saturday
    assert date(2021, 12, 31) not in nyse.holidays(2021)
    assert date(2021, 7, 5) in nyse.holidays(2021)  # 4 July on a Sunday
    assert date(2020, 7, 3) in nyse.holidays(2020)  # 4 July on a Saturday
    assert date(2021, 6, 18) not in nyse.holidays(2021)  # no Juneteenth before 2022


def test_good_friday_and_the_one_off_closures() -> None:
    assert nyse.easter(2008) == date(2008, 3, 23)
    assert nyse.easter(2019) == date(2019, 4, 21)
    assert date(2008, 3, 21) in nyse.holidays(2008)
    assert {date(2012, 10, 29), date(2012, 10, 30)} <= nyse.holidays(2012)
    assert date(2018, 12, 5) in nyse.holidays(2018)
    assert date(2007, 1, 2) in nyse.holidays(2007)


def test_open_days() -> None:
    assert nyse.is_open(date(2019, 7, 3))  # an early close is a trading day
    assert not nyse.is_open(date(2019, 7, 4))
    assert not nyse.is_open(date(2019, 7, 6))  # a Saturday
    assert sum(nyse.is_open(date(2019, 1, 1) + __import__("datetime").timedelta(days=k))
               for k in range(365)) == 252  # fmt: skip


def test_early_closes_2020_to_2025_match_the_exchange() -> None:
    from kestrel.data.nyse import early_close

    found = sorted(
        d
        for y in range(2020, 2026)
        for d in (date(y, 1, 1) + timedelta(days=k) for k in range(366))
        if d.year == y and early_close(d)
    )
    assert found == [
        date(2020, 11, 27), date(2020, 12, 24),
        date(2021, 11, 26),
        date(2022, 11, 25),
        date(2023, 7, 3), date(2023, 11, 24),
        date(2024, 7, 3), date(2024, 11, 29), date(2024, 12, 24),
        date(2025, 7, 3), date(2025, 11, 28), date(2025, 12, 24),
    ]  # fmt: skip
