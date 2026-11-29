"""The active-addresses study (note do-coins-heavily-used-for-their-price-earn-more) and its
Coin Metrics data: month-ends, ranks, Newey-West, no lookahead, costs, the verdict on a
market with and without the effect, the paged download, and the note gate."""

from __future__ import annotations

import math
import random
import statistics
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import coinmetrics
from kestrel.studies import active_addresses as aa

FEE = 0.00075


def test_month_ends_run_from_2019_01_to_2025_09() -> None:
    ends = aa.month_ends()
    assert ends[0] == date(2019, 1, 31)
    assert ends[-1] == date(2025, 9, 30)
    assert len(ends) == 81
    assert date(2020, 2, 29) in ends  # a leap year
    assert all((e + timedelta(days=1)).day == 1 for e in ends)


def test_ranks_share_ties_and_spearman_reads_order() -> None:
    assert aa.ranks([10, 20, 20, 5]) == [2, 3.5, 3.5, 1]
    assert aa.spearman([1, 2, 3], [10, 30, 20]) == pytest.approx(0.5)
    assert aa.spearman([1, 1, 1], [1, 2, 3]) is None


def test_newey_west_with_no_lags_is_the_plain_t() -> None:
    xs = [0.1, -0.2, 0.3, 0.05, 0.15, -0.05]
    n, m = len(xs), statistics.fmean(xs)
    plain = m / math.sqrt(statistics.pvariance(xs) / n)
    assert aa.newey_west_t(xs, lags=0) == pytest.approx(plain)
    # Positive autocorrelation widens the error: a smaller t.
    trend = [0.1, 0.12, 0.11, 0.13, -0.02, -0.01, 0.0, -0.03] * 3
    assert aa.newey_west_t(trend, 3) < aa.newey_west_t(trend, 0)  # type: ignore[operator]


def coin(
    days: list[date], addresses: dict[date, float], opens: list[float], cap: float = 1e9
) -> aa.Coin:
    closes = [*opens[1:], opens[-1]]
    return aa.Coin(
        addresses=addresses,
        market_cap=dict.fromkeys(days, cap),
        opens=dict(zip(days, opens, strict=True)),
        closes=dict(zip(days, closes, strict=True)),
        half_spread=dict.fromkeys(days, 0.001),
    )


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def test_value_reads_only_the_30_days_to_the_month_end() -> None:
    days = days_between(date(2019, 1, 1), date(2019, 3, 31))
    addresses = {d: 100.0 for d in days}
    c = coin(days, addresses, [1.0] * len(days))
    end = date(2019, 1, 31)
    before = aa.value_at(c, end)
    later = {d: (1e9 if d > end else v) for d, v in addresses.items()}
    assert aa.value_at(coin(days, later, [1.0] * len(days)), end) == before  # the future unread
    assert before == pytest.approx(100 / 1e9)
    gone = {d: v for d, v in addresses.items() if d != date(2019, 1, 10)}
    assert aa.value_at(coin(days, gone, [1.0] * len(days)), end) is None
    assert aa.value_at(coin(days, gone, [1.0] * len(days)), date(2019, 2, 28)) is not None
    lagged = {**addresses, end: 1e6}
    assert aa.value_at(coin(days, lagged, [1.0] * len(days)), end, lag=1) == before


def test_a_month_with_a_missing_bar_has_no_return() -> None:
    days = days_between(date(2019, 1, 1), date(2019, 3, 31))
    c = coin(days, {}, [1.0 + i / 100 for i in range(len(days))])
    assert aa.next_return(c, date(2019, 1, 31)) == pytest.approx(
        c.closes[date(2019, 2, 28)] / c.opens[date(2019, 2, 1)] - 1
    )
    holed = aa.Coin(c.addresses, c.market_cap,
                    {d: v for d, v in c.opens.items() if d != date(2019, 2, 14)},
                    c.closes, c.half_spread)  # fmt: skip
    assert aa.next_return(holed, date(2019, 1, 31)) is None


def test_the_portfolio_pays_fee_and_spread_on_each_weight_it_changes() -> None:
    rows = tuple(aa.Row(f"C{i}", float(i), 0.10, None) for i in range(6))
    m = aa.Month(date(2019, 1, 31), rows)
    days = days_between(date(2019, 1, 1), date(2019, 3, 31))
    coins = {f"C{i}": coin(days, {}, [1.0] * len(days)) for i in range(6)}
    (_, net), = aa.portfolio([m], aa.top, coins, FEE)  # fmt: skip
    assert net == pytest.approx((1 - (FEE + 0.001)) * 1.10 - 1)  # from cash: all of it
    m2 = aa.Month(date(2019, 2, 28), rows)
    (_, _a), (_, b) = aa.portfolio([m, m2], aa.top, coins, FEE)
    assert b == pytest.approx(0.10)  # same coins, same growth: nothing to trade


def market(bump: float, seed: int = 3) -> dict[str, aa.Coin]:
    """Ten coins, 2018-01 to 2025-10. Each month a coin gets a random usage level; next
    month it drifts by ``bump`` times that level."""
    rnd = random.Random(seed)
    days = days_between(date(2018, 1, 1), date(2025, 10, 31))
    months = sorted({(d.year, d.month) for d in days})
    level = {(n, ym): rnd.gauss(0, 1) for n in aa.COINS for ym in months}
    out = {}
    for n in aa.COINS:
        price, opens, addresses = 1.0, [], {}
        for d in days:
            ym = (d.year, d.month)
            prev = months[months.index(ym) - 1] if months.index(ym) else ym
            addresses[d] = 1000 * math.exp(level[(n, ym)])
            opens.append(price)
            price *= math.exp(bump * level[(n, prev)] / 30 + rnd.gauss(0, 0.02))
        out[n] = coin(days, addresses, opens)
    return out


def test_a_real_usage_premium_proceeds_and_none_is_killed() -> None:
    strong = aa.run(market(0.08), FEE)
    assert len(strong.months) == 81
    assert strong.test1
    assert strong.test2
    assert strong.test3
    assert strong.test4
    assert strong.verdict == "PROCEED"
    none = aa.run(market(0.0), FEE)
    assert not none.test1
    assert none.verdict == "KILL"
    report = aa.format_result(strong, market(0.08), FEE, aa.run(market(0.08), FEE, lag=1))
    assert "Verdict: PROCEED" in report
    assert "Without BNB and NEO" in report
    assert "a day older" in report


def test_too_few_coins_leaves_a_month_out() -> None:
    few = dict(list(market(0.0).items())[:5])
    assert aa.run(few, FEE).months == []


def test_the_download_follows_pages_and_stops_at_the_end() -> None:
    pages = [
        {"data": [{"asset": "btc", "time": "2019-01-01T00:00:00.000000000Z",
                   "AdrActCnt": "100", "CapMrktCurUSD": "5e9"}],
         "next_page_url": "https://community-api.coinmetrics.io/v4/next"},
        {"data": [{"asset": "btc", "time": "2019-01-03T00:00:00.000000000Z",
                   "AdrActCnt": "120"}]},
    ]  # fmt: skip
    seen: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=pages[len(seen) - 1])

    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        frame = coinmetrics.fetch(http, ["BTC"], date(2019, 1, 1), date(2019, 1, 3), lambda _: None)
    assert frame.height == 2
    assert seen[0].url.params["metrics"] == "AdrActCnt,CapMrktCurUSD"
    assert seen[0].headers["User-Agent"] == "kestrel-research/0.1"
    assert seen[1].url.path == "/v4/next"
    assert coinmetrics.gaps(frame) == {"btc": 2}  # 01-02 absent, 01-03 lacks a market cap

    late = [{"data": [{"asset": "btc", "time": "2025-11-01T00:00:00.000000000Z",
                       "AdrActCnt": "1", "CapMrktCurUSD": "1"}]}]  # fmt: skip
    with (
        httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=late[0]))
        ) as http,
        pytest.raises(coinmetrics.CoinMetricsError, match="after the requested end"),
    ):
        coinmetrics.fetch(http, ["BTC"], date(2025, 10, 1), date(2025, 10, 31), lambda _: None)


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app,
        ["cross-study", "active-addresses", "--research", "nothing-here",
         "--research-dir", str(tmp_path / "r"), "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
