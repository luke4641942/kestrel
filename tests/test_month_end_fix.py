"""The month-end fix study (note do-month-end-hedge-flows-move-currencies-into) and its data."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.data import fx_hourly, indices
from kestrel.studies import month_end_fix as mef
from kestrel.studies.economic_momentum import PAIRS

# ---------- dates ----------


def test_month_end_is_the_last_weekday() -> None:
    assert mef.last_weekday(date(2022, 4, 1)) == date(2022, 4, 29)  # the 30th is a Saturday
    assert mef.last_weekday(date(2022, 12, 1)) == date(2022, 12, 30)
    assert mef.previous_weekday(date(2022, 5, 2)) == date(2022, 4, 29)


def test_the_fix_hour_follows_london_time() -> None:
    assert mef.fix_hour(date(2022, 1, 31)) == datetime(2022, 1, 31, 15, tzinfo=UTC)
    assert mef.fix_hour(date(2022, 6, 30)) == datetime(2022, 6, 30, 14, tzinfo=UTC)  # BST


def test_the_months_stop_before_the_forex_holdout() -> None:
    got = mef.months()
    assert got[0] == date(2007, 4, 1)
    assert got[-1] == date(2022, 12, 1)
    assert mef.fix_hour(mef.last_weekday(got[-1])) < datetime(2023, 1, 1, tzinfo=UTC)


# ---------- prices and signals ----------


BAR = mef.Bar(open_mid=1.0, close_mid=1.01, bid_open=0.999, ask_open=1.001, bid_close=1.009,
              ask_close=1.011)  # fmt: skip


def test_a_trade_pays_the_ask_to_buy_and_gets_the_bid_to_sell() -> None:
    # EUR (EURUSD, direct): buying the euro buys the pair
    assert mef.trade_net(BAR, 1, True) == pytest.approx(math.log(1.009 / 1.001))
    assert mef.trade_net(BAR, 1, False) == pytest.approx(math.log(0.999 / 1.011))
    # JPY (USDJPY, inverted): buying the yen sells the pair
    assert mef.trade_net(BAR, -1, True) == pytest.approx(math.log(0.999 / 1.011))
    assert mef.trade_net(BAR, -1, False) == pytest.approx(math.log(1.009 / 1.001))


def test_the_equity_gap_reads_closes_through_the_day_before() -> None:
    closes = {
        "USD": {date(2022, 3, 31): 100.0, date(2022, 4, 28): 110.0, date(2022, 4, 29): 500.0},
        "JPY": {date(2022, 3, 31): 100.0, date(2022, 4, 27): 99.0, date(2022, 4, 29): 1.0},
    }
    ix = mef.IndexCloses(closes)
    gap = mef.equity_gap(ix, "JPY", date(2022, 4, 1), date(2022, 4, 28))
    assert gap == pytest.approx(math.log(0.99) - math.log(1.1))  # Tokyo's last close was the 27th
    gone = mef.IndexCloses({"USD": closes["USD"], "JPY": {date(2022, 2, 28): 100.0}})
    assert mef.equity_gap(gone, "JPY", date(2022, 4, 1), date(2022, 4, 28)) is None


def test_clustered_slope_finds_a_negative_slope() -> None:
    rnd = random.Random(2)
    obs = []
    for k in range(120):
        m = date(2010 + k // 12, k % 12 + 1, 1)
        common = rnd.gauss(0, 0.001)
        for c in mef.CURRENCIES:
            g = rnd.gauss(0, 0.03)
            obs.append(mef.Obs(m, c, g, -0.02 * g + common + rnd.gauss(0, 0.0005), None, None,
                               None, None))  # fmt: skip
    slope, t, n = mef.clustered_slope(obs)
    assert n == 840
    assert slope == pytest.approx(-0.02, abs=0.003)
    assert t < -5


def test_the_interval_resamples_whole_months() -> None:
    obs = [mef.Obs(date(2010, 1 + k % 12, 1), "EUR", 0.03, 0.0, None, 0.001 + 0.0001 * (k % 3),
                   0.0, None) for k in range(12)]  # fmt: skip
    lo, hi = mef.month_interval(obs, resamples=500)
    assert 0.001 <= lo <= hi <= 0.0012


# ---------- a synthetic market ----------


def synthetic(effect: float, seed: int = 9) -> mef.Data:
    """Index closes on T-1 and T each month; the fix hour moves each currency by
    -``effect`` times its equity gap plus noise, with a 0.2 bp half-spread."""
    rnd = random.Random(seed)
    closes: dict[str, dict[date, float]] = {c: {} for c in indices.INDICES}
    hours: dict[str, dict[datetime, mef.Bar]] = {p: {} for p, _ in PAIRS.values()}
    level = dict.fromkeys(indices.INDICES, 100.0)
    start = date(2007, 3, 1)
    for c in level:
        closes[c][mef.last_weekday(start)] = level[c]
    for m in mef.months():
        day = mef.last_weekday(m)
        before = mef.previous_weekday(day)
        for c in level:
            level[c] *= math.exp(rnd.gauss(0, 0.04))
            closes[c][before] = level[c]
            level[c] *= math.exp(rnd.gauss(0, 0.005))
            closes[c][day] = level[c]
        hour = mef.fix_hour(day)
        for c in mef.CURRENCIES:
            pair, sign = PAIRS[c]
            gap = math.log(closes[c][before] / _last_before(closes[c], m)) - math.log(
                closes["USD"][before] / _last_before(closes["USD"], m))  # fmt: skip
            move = -effect * gap + rnd.gauss(0, 0.0005)
            close = math.exp(sign * move)
            half = 0.00002
            hours[pair][hour] = mef.Bar(1.0, close, 1 - half, 1 + half, close - half,
                                        close + half)  # fmt: skip
            hours[pair][hour + timedelta(hours=1)] = mef.Bar(1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
    return mef.Data(hours, mef.IndexCloses(closes))


def _last_before(closes: dict[date, float], month: date) -> float:
    return closes[max(d for d in closes if d < month)]


def test_a_real_flow_proceeds_and_none_is_killed() -> None:
    strong = mef.study(synthetic(0.05))
    assert strong.tests == [True] * 6
    assert strong.verdict == "PROCEED"
    assert len(strong.trades) > 500
    report = mef.format_result(strong)
    assert "Verdict: PROCEED" in report
    assert "second-last weekday" in report
    none = mef.study(synthetic(0.0))
    assert none.verdict == "KILL"


def test_a_missing_bar_or_close_leaves_the_currency_out() -> None:
    data = synthetic(0.05)
    hour = mef.fix_hour(mef.last_weekday(date(2010, 6, 1)))
    del data.hours["EURUSD"][hour]
    data.index.days["NZD"] = []
    obs, left = mef.observe(data)
    assert left["EUR: no fix-hour bar"] == 1
    assert left["NZD: an index close missing"] == len(mef.months())
    assert not any(o.currency == "NZD" for o in obs)


# ---------- the data ----------


def candle(t: datetime) -> dict[str, object]:
    q = {"o": "1.1", "h": "1.2", "l": "1.0", "c": "1.15"}
    return {"time": t.strftime("%Y-%m-%dT%H:%M:%S.000000000Z"), "complete": True, "volume": 5,
            "mid": q, "bid": q, "ask": q}  # fmt: skip


def test_hourly_fetch_pages_and_stops_before_the_holdout(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    end = datetime(2022, 12, 31, 22, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        since = datetime.fromisoformat(request.url.params["from"].replace("Z", "+00:00"))
        times = [since + timedelta(hours=k) for k in range(3)]
        return httpx.Response(200, json={"candles": [candle(t) for t in times]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    frame = fx_hourly.fetch_hourly("EURUSD", http, "token", start=end)
    assert calls[0].url.params["granularity"] == "H1"
    assert "token" not in str(calls[0].url)
    assert frame["open_time"].max() == datetime(2022, 12, 31, 23, tzinfo=UTC)
    assert fx_hourly.problems(frame) == []
    fx_hourly.save(frame, tmp_path, "EURUSD")
    assert fx_hourly.load(tmp_path, "EURUSD").height == 2


def test_index_closes_are_dated_by_the_exchange_day_and_gaps_are_counted() -> None:
    tokyo_open = datetime(2022, 4, 27, 0, 0, tzinfo=UTC)  # 09:00 in Tokyo
    body = {"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "Asia/Tokyo"},
        "timestamp": [int(tokyo_open.timestamp()), int(tokyo_open.timestamp()) + 86_400],
        "indicators": {"quote": [{"close": [26_000.0, None]}]},
    }], "error": None}}  # fmt: skip
    frame, empty = indices.parse(body)
    assert frame["date"].to_list() == [date(2022, 4, 27)]
    assert empty == 1
    with pytest.raises(indices.IndicesError):
        indices.parse({"chart": {"result": None}})


# ---------- the note gate ----------


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["fx-study", "month-end-fix", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-month-end-hedge-flows-move-currencies-into" in got.output


def test_paging_reads_past_pages_one_short() -> None:
    """OANDA leaves out a later page's first candle, so a full page is 4,999 long: the fetch
    must keep going (the first ingest stopped at 9,999 hours)."""
    start = datetime(2007, 3, 1, tzinfo=UTC)
    hours = [start + timedelta(hours=k) for k in range(12_000)]

    def handler(request: httpx.Request) -> httpx.Response:
        since = datetime.fromisoformat(request.url.params["from"].replace("Z", "+00:00"))
        count = int(request.url.params["count"])
        page = [t for t in hours if t >= since][:count]
        if request.url.params["includeFirst"] == "false":
            page = page[1:]
        return httpx.Response(200, json={"candles": [candle(t) for t in page]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    frame = fx_hourly.fetch_hourly("EURUSD", http, "token", start=start)
    assert frame.height == 12_000
    assert fx_hourly.problems(frame) == []
