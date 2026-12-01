"""The crowded-shorts study (note do-crowded-shorts-predict-squeezes): funding per 8 hours,
the crowded-short condition and its runs, the trade window and squeeze, the same-day
controls, the verdicts on synthetic markets, no lookahead, and the note gate."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kestrel.cli import app
from kestrel.studies import crowded_shorts as cs

HOLDOUT = datetime(2025, 11, 1, tzinfo=UTC)
START = date(2022, 1, 1)


def at(d: date, hour: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hour, tzinfo=UTC)


def test_funding_is_put_per_8_hours_and_averaged_per_day() -> None:
    d = date(2023, 5, 1)
    rows = [(at(d, 0), 8, -0.001), (at(d, 8), 4, -0.001), (at(d, 12), 4, 0.0)]
    assert cs.daily_funding(rows)[d] == pytest.approx((-0.001 - 0.002 + 0.0) / 3)


def flat(days: int, value: float) -> dict[date, float]:
    return {START + timedelta(days=k): value for k in range(days)}


def test_the_condition_needs_three_days_of_funding_and_open_interest_up_10_percent() -> None:
    funding = flat(40, -0.0006)
    oi = {START + timedelta(days=k): 100.0 * (1.02**k) for k in range(40)}  # +14.9% a week
    got = cs.conditions(funding, oi)
    assert START + timedelta(days=6) not in got  # no OI a week before
    assert got[START + timedelta(days=7)]
    funding[START + timedelta(days=19)] = 0.0  # 3-day mean -0.0004: off for 3 days
    got = cs.conditions(funding, oi)
    assert not got[START + timedelta(days=19)]
    assert not got[START + timedelta(days=21)]
    assert got[START + timedelta(days=22)]
    del funding[START + timedelta(days=30)]
    assert START + timedelta(days=31) not in cs.conditions(funding, oi)  # skipped, not filled


def test_a_run_counts_once_and_a_new_event_needs_more_than_7_quiet_days() -> None:
    on = {START + timedelta(days=k): True for k in (0, 1, 2, 9, 10, 18)}
    on |= {START + timedelta(days=k): False for k in (3, 4, 5, 6, 7, 8, 11)}
    assert cs.event_days(on) == {START, START + timedelta(days=18)}  # day 9 is 7 days on


def test_the_condition_on_a_day_ignores_everything_after_it() -> None:
    rnd = random.Random(1)
    funding = {START + timedelta(days=k): rnd.gauss(-0.0004, 0.0004) for k in range(200)}
    oi = {START + timedelta(days=k): 100 + rnd.gauss(0, 15) for k in range(200)}
    full = cs.conditions(funding, oi)
    for cut in (50, 120, 199):
        end = START + timedelta(days=cut)
        part = cs.conditions(
            {d: v for d, v in funding.items() if d <= end},
            {d: v for d, v in oi.items() if d <= end},
        )
        assert part == {d: v for d, v in full.items() if d <= end}


def bars(opens: list[float], highs: dict[int, float] | None = None,
         volume: float = 2e6, start: date = START) -> list[cs.Bar]:  # fmt: skip
    """Daily bars: each opens at the price and closes at the next."""
    out = []
    for k, p in enumerate(opens[:-1]):
        nxt = opens[k + 1]
        high = (highs or {}).get(k, max(p, nxt))
        out.append(cs.Bar(at(start + timedelta(days=k)), p, high, nxt, volume, 0.001))
    return out


def crowded(on: set[int], days: int) -> tuple[dict[date, float], dict[date, float]]:
    """Funding and open interest that flag exactly the days in ``on`` (k >= 10)."""
    funding, oi = {}, {}
    for k in range(days):
        d = START + timedelta(days=k)
        funding[d] = -0.001 if any(0 <= j - k <= 2 for j in on) else 0.0001
        oi[d] = 100.0
    for k in on:
        oi[START + timedelta(days=k)] = 120.0
    return funding, oi


def test_the_trade_runs_next_open_to_the_open_7_days_later_and_a_squeeze_reads_the_highs() -> None:
    n = 80
    opens = [100.0] * 42 + [110.0] * 6 + [120.0] * (n - 48)  # buy day 41, sell day 48
    b = bars(opens, highs={45: 131.0})
    funding, oi = crowded({40}, n)
    got, missed = cs.coin_days("XUSDT", b, funding, oi, 0.00075, HOLDOUT)
    event = next(d for d in got if d.event)
    assert event.day == START + timedelta(days=40)
    assert event.net == pytest.approx(120 / 100 * (1 - 2 * (0.00075 + 0.001)) - 1)
    assert event.squeeze  # 131 >= 1.3 x 100 on day 45 (t+5)
    assert not event.big_squeeze
    assert missed == 0
    assert all(not d.flagged for d in got if d.day != event.day)


def test_thin_coins_gaps_and_the_holdout_are_not_scored() -> None:
    n = 80
    funding, oi = crowded({40}, n)
    thin = bars([100.0] * n, volume=5e5)
    got, missed = cs.coin_days("XUSDT", thin, funding, oi, 0.0, HOLDOUT)
    assert got == []
    assert missed == 1
    gap = [b for b in bars([100.0] * n) if b.open_time.date() != START + timedelta(days=44)]
    got, missed = cs.coin_days("XUSDT", gap, funding, oi, 0.0, HOLDOUT)
    assert not any(d.event for d in got)
    assert missed == 1
    soon = at(START + timedelta(days=45))
    got, _ = cs.coin_days("XUSDT", bars([100.0] * n), funding, oi, 0.0, soon)
    assert not any(d.event for d in got)


def day(coin: str, r7: float, net: float, *, event: bool = False, squeeze: bool = False,
        d: date = START) -> cs.CoinDay:  # fmt: skip
    return cs.CoinDay(coin, d, event, event, r7, net, squeeze, False, 1e6)


def test_controls_are_the_same_days_unflagged_coins_nearest_in_7_day_return() -> None:
    e = day("E", -0.20, 0.05, event=True)
    flagged = cs.CoinDay("F", START, True, False, -0.20, 0.0, False, False, 1e6)
    others = [
        day(f"C{k}", r, 0.01) for k, r in enumerate((-0.5, -0.25, -0.18, -0.1, 0.0, 0.3, -0.21))
    ]
    other_day = day("D", -0.20, 0.0, d=START + timedelta(days=1))
    events, unmatched = cs.match([e, flagged, other_day, *others])
    assert unmatched == 0
    names = [c.coin for c in events[0].controls]
    assert names == ["C6", "C2", "C1", "C3", "C4"]
    assert events[0].excess == pytest.approx(0.04)


def market(edge: float, dates: int, seed: int = 3) -> dict[str, list[cs.CoinDay]]:
    """Coin-days on ``dates`` dates: 2 events and 20 unflagged coins each. Events squeeze
    and earn more by ``edge`` (0 means the same as everyone)."""
    rnd = random.Random(seed)
    out: dict[str, list[cs.CoinDay]] = {}
    for k in range(dates):
        d = START + timedelta(days=10 * k)
        for j in range(22):
            event = j < 2
            r7 = rnd.uniform(-0.3, 0.1)
            p = 0.05 + (0.25 if event and edge else 0.0)
            net = rnd.gauss(-0.005 + (edge if event else 0.0), 0.08)
            row = cs.CoinDay(f"C{j}", d, event, event, r7, net, rnd.random() < p, False, 1e6)
            out.setdefault(f"C{j}", []).append(row)
    return out


def test_a_real_edge_proceeds_none_is_killed_and_few_dates_are_insufficient() -> None:
    strong = cs.run(market(0.08, 60))
    assert (strong.test1, strong.test2, strong.test3, strong.test4) == (True, True, True, True)
    assert strong.verdict == "PROCEED"
    assert "Verdict: PROCEED" in cs.format_result(strong)
    none = cs.run(market(0.0, 60))
    assert none.verdict == "KILL"
    assert "squeeze no more often" in cs.format_result(none)
    assert cs.run(market(0.08, 20)).verdict == "INSUFFICIENT"


def test_squeezing_more_without_paying_is_still_a_kill() -> None:
    rows = market(0.0, 60)
    rnd = random.Random(9)
    for coin in ("C0", "C1"):
        rows[coin] = [
            cs.CoinDay(
                r.coin, r.day, True, True, r.r7, r.net - 0.03, rnd.random() < 0.4, False, 1e6
            )
            for r in rows[coin]
        ]
    got = cs.run(rows)
    assert got.test2
    assert not got.test3
    assert got.verdict == "KILL"
    assert "predicts squeezes but doesn't pay" in cs.format_result(got)


def test_the_study_needs_its_frozen_note(tmp_path: Path) -> None:
    got = CliRunner().invoke(
        app, ["event-study", "crowded-shorts", "--research-dir", str(tmp_path / "r"),
              "--data-dir", str(tmp_path)],
    )  # fmt: skip
    assert got.exit_code == 1
    assert "do-crowded-shorts-predict-squeezes" in got.output
