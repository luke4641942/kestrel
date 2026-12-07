"""Markets (kestrel.markets): every decision, note and run says which market it belongs to,
and the API serves each market's trial pool and the forex runs."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from kestrel.api.app import create_app
from kestrel.backtest.fx_runs import FxRunStore, compute_fx_metrics
from kestrel.decisions import load_decisions
from kestrel.markets import asset_class
from kestrel.research import SECTIONS, ResearchStore
from tests.test_decisions import entry, write

REPO_CONFIG = str(Path(__file__).resolve().parents[1] / "kestrel.toml")


def test_the_market_is_read_from_the_implementation() -> None:
    assert asset_class("fx:trend") == "forex"
    assert asset_class("trend-vol-target") == "crypto"
    assert asset_class("study:delistings") == "crypto"
    assert asset_class(None) == "crypto"


def test_index_cfds_are_their_own_market_and_pool() -> None:
    from kestrel.validation.deflated import POOLS, pool_of

    assert asset_class("ix:intraday-trend") == "indices"
    assert asset_class("study:dealer-gamma") == "indices"  # by its command, kestrel ix-study
    assert asset_class("study:gamma-rank") == "indices"
    assert pool_of({"market": "indices"}) == "indices"
    assert pool_of({"market": "forex"}) == "forex"
    assert "indices" in POOLS


def test_an_index_note_is_refused_by_the_crypto_backtest(tmp_path: Path) -> None:
    import pytest

    from kestrel.research import ResearchError, run_target

    store = ResearchStore(tmp_path)
    slug = store.create("An index note").slug
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), "ix:intraday-trend")
    store.freeze(slug, 1)
    with pytest.raises(ResearchError, match="index CFDs"):
        run_target(store, "ix:intraday-trend", slug)
    assert asset_class("ix:intraday-trend") == "indices"


def test_the_index_holdout_and_universe_are_fixed() -> None:
    """Pre-registered 2026-12-07 before any index data was ingested: never moved."""
    from datetime import UTC, datetime

    from kestrel.config import load_config

    ix = load_config(REPO_CONFIG).indices
    assert ix is not None
    assert ix.holdout_start == datetime(2025, 1, 1, tzinfo=UTC)
    assert ix.instruments == ("NAS100_USD", "SPX500_USD", "US30_USD", "US2000_USD")
    assert ix.account_currency == "AUD"


def test_a_bad_index_section_is_refused() -> None:
    import pytest

    from kestrel.config import ConfigError, _indices

    with pytest.raises(ConfigError):
        _indices(
            {"holdout_start": "2025", "instruments": ["NAS100_USD"], "account_currency": "AUD"}
        )
    with pytest.raises(ConfigError):
        _indices({"holdout_start": __import__("datetime").date(2025, 1, 1),
                  "instruments": ["nasdaq"], "account_currency": "AUD"})  # fmt: skip


def test_a_forex_study_is_forex() -> None:
    """Studies run by kestrel fx-study are forex, read from their registered command."""
    for key in ("study:fx-value", "study:month-end-fix", "study:month-end-fix-account",
                "study:month-end-fix-wider"):  # fmt: skip
        assert asset_class(key) == "forex", key
    assert asset_class("study:cash-and-carry") == "crypto"


def test_a_forex_strategy_can_be_decided(tmp_path: Path) -> None:
    (d,) = load_decisions(write(tmp_path, entry(strategy="fx:trend", decision="watch")))
    assert (d.strategy, d.decision) == ("fx:trend", "watch")


def test_the_api_labels_markets_and_serves_forex_runs(tmp_path: Path) -> None:
    research = tmp_path / "research"
    research.mkdir()
    (research / "decisions.toml").write_text(entry() + entry(strategy="fx:trend", decision="watch"))
    store = ResearchStore(research)
    for name, key in (("A crypto note", "trend-vol-target"), ("A forex note", "fx:trend")):
        slug = store.create(name).slug
        store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), key)

    from kestrel.backtest.fx_engine import run_fx
    from kestrel.data import fx
    from kestrel.data.rates import Rates
    from tests.test_fx_backtest import Following, fx_config, write_data

    data = tmp_path
    write_data(data)
    cfg = fx_config()
    bars = {"EURAUD": fx.load(data, "EURAUD")}
    weights = Following().target_weights(bars, Rates({}))
    result = run_fx("follows", bars, weights, cfg.fx, 0.02, Rates.load(data), 500)
    FxRunStore(data).save(
        result, compute_fx_metrics(result), params={}, start="2010-01", end="2010-06",
        research={"slug": "a-forex-note", "version": 1},
    )  # fmt: skip

    client = TestClient(
        create_app(data, static_dir=None, research_dir=research, config_path=REPO_CONFIG)
    )
    classes = {d["strategy"]: d["asset_class"] for d in client.get("/api/decisions").json()}
    assert classes == {"trend-vol-target": "crypto", "fx:trend": "forex"}
    notes = {n["name"]: n["asset_class"] for n in client.get("/api/research").json()}
    assert notes == {"A crypto note": "crypto", "A forex note": "forex"}
    v = client.get("/api/validation").json()
    assert v["pools"]["forex"] == 1
    assert set(v["pool_bars"]) == {"main", "confirmation", "forex", "indices"}
    (run,) = client.get("/api/fx-runs").json()
    assert run["asset_class"] == "forex"
    assert run["deflated_trials"] == 1
    assert run["research"] == {"slug": "a-forex-note", "version": 1}
    assert "sharpe" in run["metrics"]


def test_a_crypto_intraday_note_is_crypto_but_runs_through_its_own_command(tmp_path: Path) -> None:
    import pytest

    from kestrel.research import ResearchError, run_target

    store = ResearchStore(tmp_path)
    slug = store.create("A crypto intraday note").slug
    store.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), "ci:intraday-trend")
    store.freeze(slug, 1)
    with pytest.raises(ResearchError, match="kestrel ci-backtest"):
        run_target(store, "ci:intraday-trend", slug)
    assert asset_class("ci:intraday-trend") == "crypto"
