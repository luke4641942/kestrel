"""The gamma-rank study (kestrel.studies.gamma_rank): findings 74's thirds, checked on 2020-24."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from kestrel.data import gex as gex_data
from kestrel.research import SECTIONS, ResearchStore
from kestrel.studies import dealer_gamma as dg
from kestrel.studies import gamma_rank as gr
from kestrel.validation.deflated import every_pool
from kestrel.validation.log import ValidationLog
from tests.test_dealer_gamma import csv, trades, trading_days


def falling_then_rising() -> list[tuple[date, float]]:
    """Gex falling through 2019 (so early 2020 ranks low), then alternating high and low."""
    days = trading_days(date(2018, 6, 1), date(2025, 3, 31))
    return [(d, 1000.0 - k if d.year < 2020 else (5000.0 if k % 2 else -5000.0))
            for k, d in enumerate(days)]  # fmt: skip


def test_low_rank_days_split_by_hand() -> None:
    gex = gex_data.parse(csv(falling_then_rising()))
    days = trading_days(date(2020, 1, 2), date(2024, 12, 31))
    rank = dg.ranks(gex)
    # +1R when the previous day's rank is low, -1R otherwise; 2019 and 2025 trades ignored
    rows = [(d, 1.0 if rank[dg.previous_trading_day(d)] < 1 / 3 else -1.0) for d in days]
    rows += [(date(2019, 12, 31), 9.0), (date(2025, 1, 2), 9.0)]
    result = gr.analyse(trades(rows), gex)
    s = result.split
    assert s.low_n + s.high_n == len(days)
    assert (s.low_mean, s.high_mean, s.diff) == (1.0, -1.0, 2.0)
    assert result.verdict == "SUPPORTED"
    assert result.low_negative_n > 0
    assert result.low_negative_mean == 1.0
    assert 0.4 < result.negative_share < 0.6
    assert sum(c for _, c, _, _ in result.thirds) == len(days)
    flipped = gr.analyse(trades([(d, -r) for d, r in rows[: len(days)]]), gex)
    assert flipped.verdict == "REFUTED"


def test_gamma_after_the_period_is_never_used() -> None:
    gex_rows = falling_then_rising()
    days = trading_days(date(2020, 1, 2), date(2024, 12, 31))
    t = trades([(d, float(k % 3 - 1)) for k, d in enumerate(days)])
    a = gr.analyse(t, gex_data.parse(csv(gex_rows)))
    later = [(d, g if d <= gr.LAST else -1e12) for d, g in gex_rows]
    b = gr.analyse(t, gex_data.parse(csv(later)))
    assert a.split == b.split
    assert a.negative_share == b.negative_share


def test_the_study_saves_one_look_in_the_index_pool_once(tmp_path: Path) -> None:
    store = ResearchStore(tmp_path / "research")
    slug = store.create("Low dealer gamma and the Nasdaq rule, 2020-2024").slug
    assert slug == gr.NOTE
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), gr.KEY)
    store.freeze(slug, 1)
    data = tmp_path / "data"
    gex_data.save(csv(falling_then_rising()).encode(), data)
    run = data / "indices" / "runs" / gr.RUN
    run.mkdir(parents=True)
    days = trading_days(date(2020, 1, 2), date(2024, 12, 31))
    trades([(d, float(k % 4 - 1)) for k, d in enumerate(days)]).write_parquet(
        run / "trades.parquet"
    )
    _, report = gr.run_study(store, data)
    assert "Verdict:" in report
    assert "By rank:" in report
    studies = ValidationLog(data).studies()
    assert [(s["kind"], s["market"], s["strategy"]) for s in studies] == [
        ("gamma-rank", "indices", gr.KEY)
    ]
    pools = every_pool([], studies)
    assert (pools["indices"].count, pools["main"].count) == (1, 0)
    with pytest.raises(ValueError, match="same trials"):
        gr.run_study(store, data)
