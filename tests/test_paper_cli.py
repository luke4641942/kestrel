"""kestrel paper open / run / status, offline: a fake Binance endpoint and a frozen clock."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

import kestrel.cli as cli
from kestrel.data import live
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.execution import safety
from kestrel.execution.paper import PaperAccount
from tests.backtest.helpers import T0, bars
from tests.data.test_live import FakeBinance

DAY = timedelta(days=1)
REPO_CONFIG = str(Path(__file__).resolve().parents[1] / "kestrel.toml")
NOW = T0 + 102 * DAY + timedelta(hours=1)  # day 101 just closed; day 102 is forming


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[no-untyped-def,override]
        return NOW


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeBinance:
    store = ParquetStore(tmp_path)
    store.write("BTCUSDT", Interval.D1, bars([100.0 + i for i in range(100)], step=DAY))
    fake = FakeBinance(days=103)
    clients = iter([fake.client() for _ in range(10)])  # made before httpx.Client is patched
    monkeypatch.setattr(cli.httpx, "Client", lambda **_: next(clients))
    monkeypatch.setattr(cli, "datetime", Frozen)
    monkeypatch.setattr(live, "datetime", Frozen)
    return fake


def invoke(tmp_path: Path, *args: str):  # type: ignore[no-untyped-def]
    common = ["--data-dir", str(tmp_path)]
    return CliRunner().invoke(cli.app, ["paper", *args, *common])


def test_open_run_and_status(tmp_path: Path, setup: FakeBinance) -> None:
    opened = invoke(
        tmp_path, "open", "btc", "--symbol", "btcusdt", "--strategy", "ma-trend", "--cash", "330"
    )
    assert opened.exit_code == 0, opened.output
    assert "first decision on the 2024-04-11 00:00 UTC bar" in opened.output  # day 101
    ran = invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    assert ran.exit_code == 0, ran.output
    assert ran.output.startswith("2024-04-11: equity 330.00, target 100%: buy")
    account = PaperAccount(tmp_path, "btc")
    decision = next(e for e in account.ledger.events() if e["type"] == "decision")
    assert decision["price"] == "100.0"  # the forming bar's open, from the live API
    assert ParquetStore(tmp_path).read("BTCUSDT", Interval.D1).height == 102  # updated first
    again = invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    assert "nothing new" in again.output
    status = invoke(tmp_path, "status", "btc")
    assert "btc: ma-trend on BTCUSDT 1d" in status.output
    assert "1 fills; 1 days handled" in status.output


def test_research_strategies_need_their_note(tmp_path: Path, setup: FakeBinance) -> None:
    refused = invoke(tmp_path, "open", "t", "--symbol", "BTCUSDT", "--strategy", "trend-vol-target")
    assert refused.exit_code == 1
    assert "research note" in refused.output
    assert invoke(tmp_path, "status", "t").exit_code == 1  # nothing was opened


def test_it_refuses_to_trade_on_bad_data(tmp_path: Path, setup: FakeBinance) -> None:
    setup.rows[101][2] = "50.0"  # day 101's high below its close: an OHLC violation
    invoke(tmp_path, "open", "btc", "--symbol", "BTCUSDT", "--strategy", "ma-trend")
    ran = invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    assert ran.exit_code == 1
    assert "data has problems; not trading" in ran.output
    assert not [e for e in PaperAccount(tmp_path, "btc").ledger.events() if e["type"] == "decision"]


def test_kill_halts_and_resume_lifts_it(tmp_path: Path, setup: FakeBinance) -> None:
    invoke(tmp_path, "open", "btc", "--symbol", "BTCUSDT", "--strategy", "ma-trend")
    invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    killed = CliRunner().invoke(
        cli.app,
        ["kill", "btc", "--reason", "drill", "--data-dir", str(tmp_path), "--config", REPO_CONFIG],
    )
    assert killed.exit_code == 0, killed.output
    assert "KILLED btc: sold" in killed.output
    account = PaperAccount(tmp_path, "btc")
    (kill,) = [e for e in account.ledger.events() if e["type"] == "kill"]
    assert kill["price"] == "150.25"  # the live ticker price
    assert Decimal("149") < Decimal(kill["fill_price"]) < Decimal("150.25")  # less sale costs
    assert account.state().position == 0
    status = invoke(tmp_path, "status", "btc")
    assert "HALTED: killed: drill" in status.output
    assert "2 fills" in status.output  # the buy, and the kill's sale
    refused = invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    assert refused.exit_code == 1
    assert "is halted (killed: drill)" in refused.output
    resumed = invoke(tmp_path, "resume", "btc", "--reason", "drill over")
    assert "btc resumed (was halted: killed: drill)" in resumed.output
    assert invoke(tmp_path, "resume", "btc", "--reason", "again").exit_code == 1  # not halted


def test_reconciliation_halts_an_exchange_account_holding_less(tmp_path: Path) -> None:
    from kestrel.config import load_config
    from tests.test_binance_venue import FakeBinance as FakeExchange
    from tests.test_binance_venue import venue

    account = PaperAccount.open(tmp_path, paper_terms("t"))
    account.ledger.append({"type": "state", "bar": T0.isoformat(), "cash": "300",
                           "position": "5", "target": "1"})  # fmt: skip
    exchange = venue(FakeExchange())  # the fake testnet account holds 1 BTC
    cli._reconcile(account, exchange, load_config(REPO_CONFIG))
    assert "reconciliation failed: BTC: ledger 5, exchange holds 1" in (
        safety.halted(account) or ""
    )
    events = len(account.ledger.events())
    cli._reconcile(account, None, load_config(REPO_CONFIG))  # the sim venue has nothing to check
    cli._reconcile(account, exchange, load_config(REPO_CONFIG))  # already halted: no second halt
    assert len(account.ledger.events()) == events


def test_reconciliation_adds_up_every_testnet_account(tmp_path: Path) -> None:
    from kestrel.config import load_config
    from tests.test_binance_venue import FakeBinance as FakeExchange
    from tests.test_binance_venue import venue

    for name in ("a", "b"):  # 0.6 BTC each: fine alone, but the exchange holds 1
        account = PaperAccount.open(tmp_path, paper_terms(name))
        account.ledger.append({"type": "state", "bar": T0.isoformat(), "cash": "100",
                               "position": "0.6", "target": "1"})  # fmt: skip
    sim = PaperAccount.open(
        tmp_path,
        paper_terms("s").__class__("s", "ma-trend", "BTCUSDT", Interval.D1, {}, Decimal(330), T0),
    )  # a simulated account isn't on the exchange
    sim.ledger.append({"type": "state", "bar": T0.isoformat(), "cash": "100",
                       "position": "5", "target": "1"})  # fmt: skip
    cli._reconcile(PaperAccount(tmp_path, "a"), venue(FakeExchange()), load_config(REPO_CONFIG))
    assert "BTC: ledger 1.2, exchange holds 1" in (safety.halted(PaperAccount(tmp_path, "a")) or "")


def paper_terms(name: str):  # type: ignore[no-untyped-def]
    from kestrel.execution.paper import Terms

    return Terms(name, "ma-trend", "BTCUSDT", Interval.D1, {}, Decimal(330), T0, venue="testnet")


def test_track_after_runs(tmp_path: Path, setup: FakeBinance) -> None:
    invoke(tmp_path, "open", "btc", "--symbol", "BTCUSDT", "--strategy", "ma-trend")
    invoke(tmp_path, "run", "btc", "--config", REPO_CONFIG)
    tracked = invoke(tmp_path, "track", "btc", "--config", REPO_CONFIG)
    assert tracked.exit_code == 0, tracked.output
    assert "1 of 1 match the model" in tracked.output
    assert invoke(tmp_path, "track", "nobody", "--config", REPO_CONFIG).exit_code == 1


def test_schedule_writes_a_job_without_secrets_and_removes_it(
    tmp_path: Path, setup: FakeBinance
) -> None:
    import plistlib

    invoke(tmp_path, "open", "btc", "--symbol", "BTCUSDT", "--strategy", "ma-trend")
    agents = tmp_path / "agents"
    written = invoke(tmp_path, "schedule", "btc", "--agents-dir", str(agents))
    assert written.exit_code == 0, written.output
    path = agents / "com.kestrel.paper.btc.plist"
    job = plistlib.loads(path.read_bytes())
    assert job["Label"] == "com.kestrel.paper.btc"
    assert job["StartCalendarInterval"] == [{"Minute": 10}]
    command = job["ProgramArguments"][2]
    assert "source ~/.zshrc" in command
    assert "paper run btc --data-dir" in command
    assert "KESTREL_TESTNET" not in path.read_text(errors="ignore")  # keys never in the file
    assert job["StandardOutPath"].endswith("paper/btc/schedule.log")
    assert "launchctl bootstrap gui/$(id -u)" in written.output  # loading is left to Luke
    removed = invoke(tmp_path, "schedule", "btc", "--remove", "--agents-dir", str(agents))
    assert "launchctl bootout" in removed.output
    assert not path.exists()
    assert invoke(tmp_path, "schedule", "nobody", "--agents-dir", str(agents)).exit_code == 1


def test_a_run_brings_every_input_market_up_to_date(
    tmp_path: Path, setup: FakeBinance, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kestrel.execution.paper import Terms

    store = ParquetStore(tmp_path)
    store.write("ETHUSDT", Interval.D1, bars([50.0 + i for i in range(100)], step=DAY))
    terms = Terms(
        "eth", "btc-regime-trend", "ETHUSDT", Interval.D1, {}, Decimal(330), T0 + 99 * DAY
    )
    PaperAccount.open(tmp_path, terms)
    updated: list[str] = []
    real = live.update

    def recording(store_, symbol, interval, http, now=None):  # type: ignore[no-untyped-def]
        updated.append(symbol)
        return real(store_, symbol, interval, http, now)

    monkeypatch.setattr(live, "update", recording)
    invoke(tmp_path, "run", "eth", "--config", REPO_CONFIG)
    assert updated == ["ETHUSDT", "BTCUSDT"]  # the coin, then the market btc_close is read from


def test_a_basket_account_opens_runs_and_reports(tmp_path: Path, setup: FakeBinance) -> None:
    from kestrel.research import SECTIONS, ResearchStore

    store = ParquetStore(tmp_path)
    for coin in ("ETHUSDT", "SOLUSDT", "BNBUSDT"):
        store.write(coin, Interval.D1, bars([50.0 + i for i in range(100)], step=DAY))
    notes = ResearchStore(tmp_path / "r")
    slug = notes.create("Paper basket").slug
    notes.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), "btc-rotation-4")
    notes.freeze(slug, 1)
    common = [
        "--strategy",
        "btc-rotation-4",
        "--research",
        slug,
        "--research-dir",
        str(tmp_path / "r"),
    ]
    one_coin = invoke(tmp_path, "open", "b", "--symbol", "ETHUSDT", *common)
    assert one_coin.exit_code == 1
    assert "--symbol UNIVERSE" in one_coin.output
    testnet = invoke(tmp_path, "open", "t", "--symbol", "UNIVERSE", "--venue", "testnet", *common)
    assert testnet.exit_code == 0, testnet.output  # a basket can trade on the testnet
    opened = invoke(tmp_path, "open", "b", "--symbol", "UNIVERSE", *common)
    assert opened.exit_code == 0, opened.output
    ran = invoke(tmp_path, "run", "b", "--config", REPO_CONFIG)
    assert ran.exit_code == 0, ran.output
    assert ran.output.startswith("2024-04-11: equity 330.00")
    for coin in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):  # every coin brought up to date
        assert store.read(coin, Interval.D1).height == 102
    status = invoke(tmp_path, "status", "b")
    assert "btc-rotation-4 on UNIVERSE" in status.output
    assert "holding nothing, cash 330.00" in status.output


def test_a_stablecoin_account_refreshes_the_supply_it_decides_on(
    tmp_path: Path, setup: FakeBinance, monkeypatch: pytest.MonkeyPatch
) -> None:
    import polars as pl

    from kestrel.data import stablecoins
    from kestrel.execution.paper import Terms

    def supply(days: int) -> pl.DataFrame:
        start = (T0 - 40 * DAY).date()
        return pl.DataFrame(
            {
                "date": [start + i * DAY for i in range(days)],
                "supply": [1.0 + i for i in range(days)],
            },
            schema=stablecoins.SCHEMA,
        )

    stablecoins.save(supply(100), tmp_path)  # stops well before day 101
    fetched: list[int] = []

    def fetch(_http):  # type: ignore[no-untyped-def]
        fetched.append(1)
        return supply(200)

    monkeypatch.setattr(stablecoins, "fetch", fetch)
    terms = Terms(
        "s", "stablecoin-vol-hold", "BTCUSDT", Interval.D1, {}, Decimal(330), T0 + 101 * DAY
    )
    PaperAccount.open(tmp_path, terms)
    ran = invoke(tmp_path, "run", "s", "--config", REPO_CONFIG)
    assert ran.exit_code == 0, ran.output
    assert fetched == [1]
    assert (
        stablecoins.load(tmp_path)["date"].max() >= (T0 + 100 * DAY).date()
    )  # day 101 needs day 100
    decision = next(
        e for e in PaperAccount(tmp_path, "s").ledger.events() if e["type"] == "decision"
    )
    assert decision["bar"].startswith("2024-04-11")


def test_a_stablecoin_account_refuses_when_the_supply_is_behind(
    tmp_path: Path, setup: FakeBinance, monkeypatch: pytest.MonkeyPatch
) -> None:
    import polars as pl

    from kestrel.data import stablecoins
    from kestrel.execution.paper import Terms

    start = (T0 - 40 * DAY).date()
    stale = pl.DataFrame(
        {"date": [start + i * DAY for i in range(100)], "supply": [1.0] * 100},
        schema=stablecoins.SCHEMA,
    )
    stablecoins.save(stale, tmp_path)
    monkeypatch.setattr(stablecoins, "fetch", lambda _http: stale)  # DefiLlama hasn't caught up
    terms = Terms(
        "s", "stablecoin-vol-hold", "BTCUSDT", Interval.D1, {}, Decimal(330), T0 + 101 * DAY
    )
    PaperAccount.open(tmp_path, terms)
    ran = invoke(tmp_path, "run", "s", "--config", REPO_CONFIG)
    assert ran.exit_code == 1
    assert "not trading on missing inputs: stablecoins_up" in ran.output


def test_a_setting_needs_a_note_and_is_recorded_in_the_terms(
    tmp_path: Path, setup: FakeBinance
) -> None:
    from kestrel.research import SECTIONS, ResearchStore

    plain = invoke(tmp_path, "open", "m", "--symbol", "BTCUSDT", "--strategy", "ma-trend",
                   "--param", "fast=7")  # fmt: skip
    assert plain.exit_code == 1
    assert "--param needs --research" in plain.output
    notes = ResearchStore(tmp_path / "r")
    slug = notes.create("Fully in").slug
    notes.edit(slug, 1, dict.fromkeys(SECTIONS, "x"), "btc-regime-ablation")
    notes.freeze(slug, 1)
    common = ["--symbol", "BTCUSDT", "--strategy", "btc-regime-ablation", "--research", slug,
              "--research-dir", str(tmp_path / "r")]  # fmt: skip
    bad = invoke(tmp_path, "open", "x", *common, "--param", "no_such=1")
    assert bad.exit_code == 1
    assert "no parameter" in bad.output
    opened = invoke(tmp_path, "open", "f", *common, "--param", "vol_sizing=0")
    assert opened.exit_code == 0, opened.output
    terms = PaperAccount(tmp_path, "f").terms()
    assert terms.params["vol_sizing"] == 0
    assert terms.params["btc_filter"] == 1  # the rest at their defaults
    assert terms.research == slug
