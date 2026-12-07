"""Command-line entry point.

kestrel ingest BTCUSDT --interval 1h --start 2020-01
kestrel ingest-universe --interval 1d --start 2020-01
kestrel ingest-sentiment
kestrel ingest-funding BTCUSDT ETHUSDT
kestrel check BTCUSDT --interval 1h
kestrel list BTCUSDT --interval 1h
kestrel backtest BTCUSDT --interval 4h --start 2022-01 --end 2025-10
kestrel anchor-study BTCUSDT --start 2020-01 --end 2025-10
kestrel walk-forward BTCUSDT --strategy ma-trend --grid fast=10,20 --grid slow=50,100 ...
kestrel robustness BTCUSDT --strategy channel-breakout --interval 4h --start ... --end ...
kestrel random-entry BTCUSDT --strategy structure-pullback --interval 4h --start ... --end ...
kestrel cost-gate BTCUSDT ETHUSDT SOLUSDT --interval 1m
"""

from __future__ import annotations

import itertools
import json
import math
import os
import plistlib
import shlex
import shutil
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, cast

import httpx
import numpy as np
import polars as pl
import typer

from kestrel.backtest.costs import CostModel
from kestrel.backtest.engine import BacktestResult, HoldoutError, run_backtest
from kestrel.backtest.ix_runs import intraday_summaries
from kestrel.backtest.metrics import Metrics, compute_metrics, daily_equity, format_report
from kestrel.backtest.portfolio import run_portfolio
from kestrel.backtest.runs import (
    UNIVERSE_BENCHMARK,
    RunRequest,
    RunStore,
    coin_bars,
    execute,
    repeat_message,
    same_setup_earlier,
    scored_start,
    strategy_panel,
    universe_bars,
    visible,
    warm_split,
)
from kestrel.backtest.warmup import warmed, warmed_portfolio
from kestrel.config import Config, ConfigError, load_config
from kestrel.data import (
    attention,
    delistings,
    external,
    funding,
    fx,
    live,
    news,
    rates,
    sentiment,
    stablecoins,
)
from kestrel.data.binance_vision import BinanceVisionClient, Month, last_complete_month
from kestrel.data.features import attach_features, markets_for
from kestrel.data.quality import check_klines
from kestrel.data.schema import Interval
from kestrel.data.store import ParquetStore
from kestrel.data.universe import (
    TOKENIZED,
    ArchiveListing,
    CoinIngest,
    ProductTags,
    ingest_universe,
    manifest_path,
)
from kestrel.execution import alerts as alerting
from kestrel.execution import paper as paper_trading
from kestrel.execution import safety, tracking
from kestrel.execution import status as status_export
from kestrel.execution.alerts import Send as AlertSend
from kestrel.execution.alerts import from_env as alerts_from_env
from kestrel.execution.alerts import review as alert_review
from kestrel.execution.binance import (
    TESTNET_URL,
    BinanceClient,
    BinanceError,
    BinanceVenue,
    Credentials,
)
from kestrel.execution.venue import SimVenue
from kestrel.exploration import (
    CONFIRMATION_PREFIX,
    MIN_MONTHS,
    SEARCHED,
    SEED,
    ConfirmationLockedError,
    Split,
    make_split,
    write_split,
)
from kestrel.regimes import FAST_PRESET, RegimeStore, format_regimes
from kestrel.regimes import PRESET as REGIME_PRESET
from kestrel.regimes import walk_forward as walk_regimes
from kestrel.research import ResearchStore, run_target
from kestrel.strategy import (
    STRATEGIES,
    UNIVERSE,
    BracketStrategy,
    BuyAndHold,
    make_portfolio_strategy,
    make_strategy,
    resolve_params,
    spec_for,
)
from kestrel.studies import cost_gate
from kestrel.studies.anchor_day import format_study, run_study
from kestrel.studies.cross_section import (
    MIN_VOLUME,
    build_panel,
    format_cross_study,
    run_cross_study,
)
from kestrel.studies.delisting import (
    format_delisting_study,
    measure_all,
    run_delisting_study,
)
from kestrel.studies.delisting_short import (
    ShortPath,
    format_short_study,
    ingest_perps,
    load_perp,
    perp_symbols,
    run_short_study,
    short_path,
)
from kestrel.studies.volatile_direction import format_study as format_volatile_study
from kestrel.studies.volatile_direction import run_study as run_volatile_study
from kestrel.studies.weekly_signal import (
    SIGNALS,
    above_normal,
    attention_flags,
    coinbase_premium,
    fear_flags,
    format_news_example,
    format_signal_study,
    liquidity_flags,
    net_liquidity,
    news_examples,
    news_flags,
    run_signal_study,
    stablecoin_flags,
    variance_premium,
)
from kestrel.studies.weekly_signal import save as save_signal_study
from kestrel.validation import decay
from kestrel.validation.confirmation import confirm, format_confirmation
from kestrel.validation.control import PATHS, format_control, run_control
from kestrel.validation.holdout import HoldoutLog, HoldoutResult, format_holdout, holdout_test
from kestrel.validation.holdout import score as score_holdout
from kestrel.validation.log import Look, Study, ValidationLog
from kestrel.validation.robustness import check_robustness, format_robustness, neighbourhood
from kestrel.validation.timing import PATHS as TIMING_PATHS
from kestrel.validation.timing import format_timing, run_timing_control
from kestrel.validation.walkforward import format_walk_forward, walk_forward

app = typer.Typer(help="Kestrel trading platform.", no_args_is_help=True)

DataDir = Annotated[Path, typer.Option("--data-dir", envvar="KESTREL_DATA", help="Data root.")]
IntervalOpt = Annotated[Interval, typer.Option("--interval", "-i")]
ResearchDir = Annotated[
    Path, typer.Option("--research-dir", envvar="KESTREL_RESEARCH", help="Research notes root.")
]


@app.command()
def ingest(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[
        str | None, typer.Option(help="Last month, YYYY-MM. Default: last complete.")
    ] = None,
    interval: IntervalOpt = Interval.H1,
    data_dir: DataDir = Path("data"),
) -> None:
    """Download, verify and store monthly klines from data.binance.vision."""
    first = Month.parse(start)
    last = Month.parse(end) if end else last_complete_month(datetime.now(UTC).date())
    store = ParquetStore(data_dir)

    with BinanceVisionClient() as client:
        result = client.fetch_range(symbol, interval, first, last)

    if not result.fetched:
        typer.echo(
            f"Binance publishes no {symbol.upper()} {interval.value} data for {first}..{last}. "
            "Check the pair code and that it was listed in that period.",
            err=True,
        )
        raise typer.Exit(code=1)
    store.write(symbol, interval, pl.concat(result.frames))
    typer.echo(f"fetched {len(result.fetched)} month(s) of {symbol.upper()} {interval.value}")
    if result.not_found:
        typer.echo(f"not published by Binance: {', '.join(map(str, result.not_found))}")


@app.command("ingest-universe")
def ingest_universe_cmd(
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[
        str | None, typer.Option(help="Last month, YYYY-MM. Default: last complete.")
    ] = None,
    interval: IntervalOpt = Interval.D1,
    workers: Annotated[int, typer.Option(min=1, max=32, help="Coins fetched at once.")] = 8,
    data_dir: DataDir = Path("data"),
) -> None:
    """Download every coin Binance's archive has ever listed against USDT, delisted ones
    included, so cross-sectional tests are free of survivorship bias. Months already
    stored are skipped, so it can be re-run to top up."""
    first = Month.parse(start)
    last = Month.parse(end) if end else last_complete_month(datetime.now(UTC).date())
    store = ParquetStore(data_dir)

    def report(coin: CoinIngest, i: int, total: int) -> None:
        if coin.fetched or i % 50 == 0 or i == total:
            typer.echo(f"[{i}/{total}] {coin.symbol}: {coin.fetched} new of {coin.archived} months")

    with ArchiveListing() as listing, BinanceVisionClient() as client, ProductTags() as tags:
        products = tags.products()
        results, excluded, unclassified = ingest_universe(
            listing, client, store, interval, first, last,
            products=products, workers=workers, on_coin=report,
        )  # fmt: skip
    with_data = [r for r in results if r.archived]
    typer.echo(
        f"{len(with_data)} coins with {interval.value} data in {first}..{last} "
        f"({sum(r.fetched for r in results)} months fetched now); {len(excluded)} pairs "
        f"excluded ({sum(e.reason == TOKENIZED for e in excluded)} tokenized stocks). "
        f"Manifest: {manifest_path(store, interval)}"
    )
    if unclassified:
        typer.echo(
            f"{len(unclassified)} delisted pair(s) ending in BUSDT kept as coins; Binance's "
            f"product list no longer says whether they were tokenized stocks: "
            f"{', '.join(unclassified)}"
        )


@app.command("ingest-sentiment")
def ingest_sentiment(data_dir: DataDir = Path("data")) -> None:
    """Download the full Crypto Fear & Greed Index history (alternative.me). Gaps in the
    published series are reported, never filled."""
    try:
        history = sentiment.fetch()
    except (httpx.HTTPError, ValueError) as e:
        typer.echo(f"couldn't fetch the Fear & Greed history: {e}", err=True)
        raise typer.Exit(code=1) from None
    stored = sentiment.save(history, data_dir)
    f = history.frame
    first_day, last_day = f["date"][0], f["date"][-1]  # oldest first
    typer.echo(f"{f.height} days of Fear & Greed, {first_day} to {last_day}: {stored}")
    for first, last in history.gaps:
        days = (last - first).days + 1
        typer.echo(f"  gap: {first} to {last} ({days} day{'s' if days > 1 else ''} not published)")


@app.command("ingest-funding")
def ingest_funding(
    symbols: list[str],
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")] = "2020-01",
    end: Annotated[
        str | None, typer.Option(help="Last month, YYYY-MM. Default: last complete.")
    ] = None,
    data_dir: DataDir = Path("data"),
) -> None:
    """Download perpetual futures funding rates (Binance's archive, checksums verified)
    for each symbol. Read as information only; Kestrel never trades perpetuals. Gaps
    between settlements are reported, never filled."""
    first = Month.parse(start)
    last = Month.parse(end) if end else last_complete_month(datetime.now(UTC).date())
    failed = False
    for symbol in symbols:
        try:
            history = funding.fetch(symbol, first, last)
        except (httpx.HTTPError, ValueError) as e:
            typer.echo(f"couldn't fetch {symbol.upper()} funding: {e}", err=True)
            failed = True
            continue
        stored = funding.save(history, data_dir)
        f = history.frame
        typer.echo(
            f"{f.height} {history.symbol} settlements, {f['time'][0]:%Y-%m-%d} to "
            f"{f['time'][-1]:%Y-%m-%d}: {stored}"
        )
        for before, after in history.gaps:
            typer.echo(
                f"  gap: no settlement between {before:%Y-%m-%d %H:%M} and {after:%H:%M %Y-%m-%d}"
            )
        if history.not_found:
            typer.echo(f"  not published by Binance: {', '.join(map(str, history.not_found))}")
    if failed:
        raise typer.Exit(code=1)


@app.command()
def check(
    symbol: str, interval: IntervalOpt = Interval.H1, data_dir: DataDir = Path("data")
) -> None:
    """Run data-quality checks on stored klines. Exits non-zero on integrity errors."""
    df = ParquetStore(data_dir).read(symbol, interval)
    report = check_klines(df, interval)
    typer.echo(report.summary())
    if not report.is_clean:
        raise typer.Exit(code=1)


@app.command("list")
def list_months(
    symbol: str, interval: IntervalOpt = Interval.H1, data_dir: DataDir = Path("data")
) -> None:
    """List stored months for a symbol."""
    months = ParquetStore(data_dir).months(symbol, interval)
    typer.echo("\n".join(months) if months else "(no data)")


@app.command()
def backtest(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    strategy: Annotated[
        str, typer.Option(help=f"One of: {', '.join(STRATEGIES)}.")
    ] = "buy-and-hold",
    interval: IntervalOpt = Interval.H4,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    allow_holdout: Annotated[
        bool, typer.Option(help="Allow the reserved holdout period. For one final test only.")
    ] = False,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    save: Annotated[bool, typer.Option(help="Save the run so it appears on the dashboard.")] = True,
    param: Annotated[
        list[str] | None, typer.Option(help="Strategy parameter as name=value; repeatable.")
    ] = None,
    research: Annotated[
        str | None,
        typer.Option(help="Research strategy slug: runs its frozen note's code as a trial."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    engine: Annotated[
        str,
        typer.Option(help="event (reference, exact) or vectorised (fast, weight strategies)."),
    ] = "event",
    explore: Annotated[
        bool,
        typer.Option(
            help="Exploration experiment: any strategy, no note, an exploration-half coin "
            "only; saved under data/exploration, never a trial and never evidence."
        ),
    ] = False,
    confirmation: Annotated[
        bool,
        typer.Option(
            help="Exploration experiment: run a frozen confirmation note (slug starting "
            "'confirmation-') on a confirmation-half coin; counted in its own trial pool."
        ),
    ] = False,
    as_new_trial: Annotated[
        bool,
        typer.Option(
            help="Save even though an older version of the note already ran this exact "
            "setup: only when the new version changed what it does. Counts as a new trial."
        ),
    ] = False,
    venue: Annotated[
        str,
        typer.Option(help="binance, or coinbase (pre-Binance history, kestrel.data.coinbase)."),
    ] = "binance",
) -> None:
    """Backtest a strategy on stored bars and print its metrics."""
    if venue not in ("binance", "coinbase"):
        raise typer.BadParameter("venue must be binance or coinbase")
    if venue != "binance" and not research:
        raise typer.BadParameter("a coinbase run needs the frozen note that names it")
    if engine not in ("event", "vectorised"):
        raise typer.BadParameter("engine must be event or vectorised")
    if explore and (confirmation or research):
        raise typer.BadParameter(
            "--explore runs without a note, and never on the confirmation half"
        )
    notes = ResearchStore(research_dir)
    try:
        cfg = load_config(config)
        if explore or confirmation:
            side = cfg.split.side(symbol) if cfg.split else None
            if cfg.split is None:
                raise ValueError("no exploration split yet; run kestrel exploration-split")
            if explore and side != "exploration":
                raise ValueError(f"{symbol.upper()} isn't in the exploration half")
            if confirmation:
                if not research or not research.startswith(CONFIRMATION_PREFIX):
                    raise ValueError(
                        f"--confirmation needs a frozen note whose slug starts with "
                        f"{CONFIRMATION_PREFIX!r}"
                    )
                if side != "confirmation":
                    raise ValueError(f"{symbol.upper()} isn't in the confirmation half")
                cfg = cfg.unlock_confirmation()
        if explore:
            spec_for(strategy)  # any registered strategy, research ones included
            key, link = strategy, None
        else:
            key, link = run_target(notes, strategy, research)
        params = resolve_params(key, _parse_params(param or []))
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    except ValueError as e:
        raise typer.BadParameter(str(e)) from None
    request = RunRequest(
        strategy=key,
        symbol=symbol,
        interval=interval,
        start=Month.parse(start),
        end=Month.parse(end),
        initial_cash=Decimal(str(cash)),
        allow_holdout=allow_holdout,
        params=params,
        research=link,
        engine="vectorised" if engine == "vectorised" else "event",
        confirmation=confirmation,
        venue=venue,
    )
    if save and not explore and link and not as_new_trial:
        earlier = same_setup_earlier(RunStore(data_dir).summaries(), request)
        if earlier is not None:
            typer.echo(repeat_message(earlier, link[1]), err=True)
            raise typer.Exit(code=1)
    try:
        outcome = execute(request, ParquetStore(data_dir, venue=venue), cfg)
    except (HoldoutError, ConfigError, ValueError, ConfirmationLockedError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        format_report(outcome.result, outcome.metrics, outcome.analysis, outcome.benchmark.asset)
    )
    if save and explore:
        saved = RunStore(Path(data_dir) / "exploration").save(outcome, cfg)
        typer.echo(f"\nSaved apart as exploration run {saved}: not a trial, not evidence")
    elif save:
        typer.echo(f"\nSaved as run {RunStore(data_dir).save(outcome, cfg)}")
        if link:
            notes.mark_backtested(*link)
            typer.echo(f"Logged as a trial of {link[0]} v{link[1]}")


@app.command("exploration-split")
def exploration_split(
    data_dir: DataDir = Path("data"),
    research_dir: ResearchDir = Path("research"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Split the coins for the exploration experiment, once (docs/rules.md). Reads only each
    coin's months of daily bars and its median daily volume before the holdout, never its
    returns; refuses if a split already exists."""
    target = Path(research_dir) / "exploration" / "split.toml"
    try:
        cfg = load_config(config)
        store = ParquetStore(data_dir)
        path = manifest_path(store, Interval.D1)
        if not path.exists():
            raise ValueError("no daily coin universe stored; run kestrel ingest-universe")
        holdout = cfg.backtest.holdout_start
        volumes: dict[str, float] = {}
        for symbol in sorted(json.loads(path.read_text())["coins"]):
            if symbol in SEARCHED:
                continue
            months = [m for m in store.months(symbol, Interval.D1) if m < f"{holdout:%Y-%m}"]
            if len(months) < MIN_MONTHS:
                continue
            bars = store.read(symbol, Interval.D1, None, holdout)
            volumes[symbol] = float(bars["quote_volume"].median() or 0.0)  # type: ignore[arg-type]
        exploration, confirmation = make_split(volumes)
        write_split(
            target,
            Split(datetime.now(UTC).date(), SEED, frozenset(exploration), frozenset(confirmation)),
        )
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"{len(volumes)} eligible coins: {len(exploration)} to exploration, "
        f"{len(confirmation)} to confirmation -> {target} (commit it; it is never rewritten)"
    )


@app.command("confirm")
def confirm_cmd(
    research: Annotated[
        str, typer.Option(help="The frozen confirmation note (slug starting 'confirmation-').")
    ],
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """The exploration experiment's confirmation run: one graduate on every coin in the
    confirmation half, daily bars, before the holdout. Once per note; one look in the
    confirmation trial pool."""
    notes = ResearchStore(research_dir)
    log = ValidationLog(data_dir)
    try:
        if not research.startswith(CONFIRMATION_PREFIX):
            raise ValueError(f"a confirmation note's slug starts with {CONFIRMATION_PREFIX!r}")
        s, note = notes.require_testable(research)
        key = note.implementation
        assert key is not None  # freezing requires one
        if spec_for(key).universe:
            raise ValueError(f"{key} ranks the whole universe; a graduate trades one coin")
        if any(
            st["kind"] == "confirmation" and st.get("detail", {}).get("note") == research
            for st in log.studies()
        ):
            raise ValueError(f"{research} has already had its confirmation run; never rerun")
        cfg = load_config(config)
        if cfg.split is None:
            raise ValueError("no exploration split; run kestrel exploration-split")
        params = resolve_params(key, {})
        result = confirm(
            key,
            params,
            sorted(cfg.split.confirmation),
            ParquetStore(data_dir),
            cfg.unlock_confirmation(),
            Decimal(str(cash)),
        )
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    holdout = cfg.backtest.holdout_start
    study_id = log.save(
        Study(
            kind="confirmation",
            strategy=key,
            symbol="CONFIRMATION",
            interval=Interval.D1.value,
            start="first bar",
            end=f"{holdout:%Y-%m} (exclusive)",
            looks=[Look(params, result.median_sharpe)],
            verdict=result.verdict,
            detail={**result.detail(), "note": research, "version": note.version},
            confirmation=True,
        )
    )
    notes.mark_backtested(s.slug, note.version)
    typer.echo(format_confirmation(result, research))
    typer.echo(f"Saved as study {study_id}")


@app.command("overlap")
def overlap_report(
    runs: Annotated[
        list[str], typer.Argument(help="Saved runs as name=run_id, e.g. tvt-btc=20261115-...")
    ],
    data_dir: DataDir = Path("data"),
) -> None:
    """How much saved strategies overlap: correlation (all days and BTC's bad days), BTC
    beta, returns by BTC's month, and what each adds to an equal mix. Descriptive: reads
    saved runs, so it counts no trials."""
    from kestrel.validation.overlap import daily_returns, overlap

    try:
        pairs = [r.split("=", 1) for r in runs]
        if any(len(p) != 2 for p in pairs):
            raise ValueError("each run is name=run_id")
        saved = RunStore(data_dir)
        for _, run_id in pairs:
            if saved.load(run_id).meta.get("used_holdout"):
                raise ValueError(f"{run_id} used the holdout; overlap reads pre-holdout runs")
        strategies = {n: daily_returns(saved.load(i).equity, n) for n, i in pairs}
        bars = ParquetStore(data_dir).read("BTCUSDT", Interval.D1, None, None).sort("open_time")
        btc = bars.select(
            (pl.col("open_time") + pl.duration(days=1)).alias("close_time"),
            pl.col("close").pct_change().alias("BTC"),
        ).drop_nulls()
        o = overlap(strategies, btc)
    except (ValueError, FileNotFoundError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(f"{o.days} common days, {o.first} to {o.last}")
    with pl.Config(
        tbl_width_chars=200, float_precision=2, tbl_rows=30, tbl_hide_dataframe_shape=True
    ):
        typer.echo("\nDaily-return correlation, all days:")
        typer.echo(str(o.correlation))
        typer.echo(f"\nOn BTC's bad days (down more than 3%; {o.bad_days} days):")
        typer.echo(str(o.bad_correlation))
        typer.echo("\nMean daily return (%) by BTC's month (falling < -5%, rising > +5%):")
        typer.echo(str(o.by_btc_month))
    typer.echo("\nBTC beta and share of daily variance BTC explains:")
    for n, x in o.exposure.items():
        typer.echo(f"  {n:<12} beta {x.beta:.2f}  R2 {x.r2:.0%}")
    typer.echo("\nSharpe over the common days (in-sample; selected strategies, so optimistic):")
    for n, s in o.alone.items():
        typer.echo(f"  {n:<12} {s:.2f}")
    typer.echo(f"  equal mix    {o.mix_sharpe:.2f}")
    for n, s in o.without.items():
        typer.echo(f"  mix without {n:<12} {s:.2f}")


def _commit() -> str | None:
    """This code's git commit, marked -dirty with uncommitted changes."""
    from kestrel.provenance import code_version

    v = code_version()
    return v.commit and v.commit + ("-dirty" if v.dirty else "")


@app.command("fx-study")
def fx_study(
    study: Annotated[
        str, typer.Argument(help="fomc-dollar, economic-momentum, fx-value or month-end-fix.")
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """A forex raw-effect study, run once from its frozen note, before the forex holdout.
    Not a trial: the forex pool is untouched. fomc-dollar needs both day ends stored
    (kestrel ingest-fx, then kestrel ingest-fx --day-end utc)."""
    from kestrel.data.fomc import statement_days
    from kestrel.data.rates import Rates
    from kestrel.studies import fomc_dollar

    notes = {
        "fomc-dollar": ("does-the-dollar-fall-against-other-currencies-on", "study:fomc-dollar"),
        "economic-momentum": ("does-economic-momentum-pick-currencies", "study:economic-momentum"),
        "fx-value": ("does-real-exchange-rate-value-pick-currencies", "study:fx-value"),
        "month-end-fix": ("do-month-end-hedge-flows-move-currencies-into", "study:month-end-fix"),
        "month-end-fix-account": (
            "trading-the-month-end-hedge-flow-into-the-4pm",
            "study:month-end-fix-account",
        ),
        "month-end-fix-wider": (
            "the-month-end-hedge-flow-on-13-currencies",
            "study:month-end-fix-wider",
        ),
    }
    if study not in notes:
        typer.echo(f"no forex study {study!r}; one of {', '.join(notes)}", err=True)
        raise typer.Exit(code=1)
    slug, implementation = notes[study]
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        cfg = load_config(config)
        if cfg.fx is None:
            raise ConfigError("no [fx] table in the config")
        holdout = cfg.fx.holdout_start
        markup = float(cfg.fx.financing_markup_pct) / 100
        rates = Rates.load(data_dir)
        if study in ("month-end-fix-account", "month-end-fix-wider"):
            runner = (_month_end_fix_account if study == "month-end-fix-account"
                      else _month_end_fix_wider)  # fmt: skip
            report = runner(data_dir, slug, note.version, cfg)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            return
        if study in ("economic-momentum", "fx-value", "month-end-fix"):
            run_study = {"economic-momentum": _economic_momentum, "fx-value": _fx_value,
                         "month-end-fix": _month_end_fix}[study]  # fmt: skip
            report, saved = run_study(data_dir, slug, rates, markup, holdout)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            typer.echo(f"Saved: {saved}")
            return
        days = statement_days()
        found = {
            end: fomc_dollar.run_fomc(
                fomc_dollar.load_bars(data_dir, end, holdout), days, rates, markup, end, holdout
            )
            for end in ("ny", "utc")
        }
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(fomc_dollar.format_fomc(found["ny"], found["utc"]))
    typer.echo(f"Saved: {fomc_dollar.save(found['ny'], found['utc'], data_dir)}")


def _economic_momentum(
    data_dir: Path, slug: str, rates: Any, markup: float, holdout: datetime
) -> tuple[str, Path]:
    """The economic-momentum study on both day ends, with the overlap correlations."""
    from kestrel.data import fx
    from kestrel.data import oecd_revisions as oecd
    from kestrel.studies import economic_momentum as em

    frame = oecd.load(data_dir)
    revised_edition = max(frame["edition"].unique().to_list())
    real, revised, notes = em.prepare_signals(frame, revised_edition)
    since = datetime(2004, 12, 1, tzinfo=UTC)
    inputs = {}
    for end in ("ny", "utc"):
        closes = {}
        for pair, _ in em.PAIRS.values():
            bars, _ = fx.trading_days(fx.load(data_dir, pair, end), end)
            bars = bars.filter((pl.col("open_time") >= since) & (pl.col("open_time") < holdout))
            closes[pair] = em.month_end_closes(bars, end)
        market = em.Market(closes, rates, rates.known_rate, markup)
        inputs[end] = em.Inputs(market, real, revised)
    result = em.study(inputs["ny"], inputs["utc"])
    result.notes = notes
    for name, series in _fx_overlap_series(data_dir).items():
        result.overlap[name] = em.correlation(result.ny, series)
    report = em.format_result(result)
    return report, em.save(result, slug, report, data_dir, _commit())


def _fx_overlap_series(data_dir: Path) -> dict[str, dict[date, float]]:
    """Monthly returns of the saved forex trend and carry runs and of trend-vol-target on BTC
    (2020-01 start, the latest run), for a forex study's overlap correlations."""
    from kestrel.studies import economic_momentum as em

    out: dict[str, dict[date, float]] = {}
    for run_dir in sorted((data_dir / "fx" / "runs").glob("*/run.json")):
        meta = json.loads(run_dir.read_text())
        name = {"forex-trend-across-the-10-pairs": "forex trend",
                "forex-carry-across-the-10-pairs": "forex carry"}.get(
            (meta.get("research") or {}).get("slug", ""))  # fmt: skip
        if name:
            eq = pl.read_parquet(run_dir.parent / "equity.parquet")
            out[name] = em.monthly_returns(eq["close_time"].to_list(), eq["equity"].to_list())
    crypto = []
    for run_json in (data_dir / "runs").glob("*/run.json"):
        meta = json.loads(run_json.read_text())
        if (meta.get("strategy") == "trend-vol-target" and meta.get("symbol") == "BTCUSDT"
                and meta.get("start") == "2020-01"):  # fmt: skip
            crypto.append((meta["created_at"], run_json.parent))
    if crypto:
        eq = pl.read_parquet(max(crypto)[1] / "equity.parquet")
        out["trend-vol-target BTC (2020-22)"] = em.monthly_returns(
            eq["close_time"].to_list(), eq["equity"].to_list()
        )
    return out


def _month_end_fix(
    data_dir: Path, slug: str, rates: Any, markup: float, holdout: datetime
) -> tuple[str, Path]:
    """The month-end fix study (hourly bars, index closes), with the overlap correlations.
    Pays no financing, so ``rates`` and ``markup`` go unused."""
    from kestrel.data import fx_hourly, indices
    from kestrel.studies import month_end_fix as mef
    from kestrel.studies.economic_momentum import PAIRS

    hours = {}
    for pair, _ in PAIRS.values():
        frame = fx_hourly.load(data_dir, pair).filter(pl.col("open_time") < holdout)
        hours[pair] = mef.bars_by_hour(frame)
    closes = {c: indices.load(data_dir, c) for c in indices.INDICES}
    result = mef.study(mef.Data(hours, mef.IndexCloses(closes)))
    pnl = result.monthly_pnl()
    for name, series in _fx_overlap_series(data_dir).items():
        result.overlap[name] = mef.correlation(pnl, series)
    report = mef.format_result(result)
    return report, mef.save(result, slug, report, data_dir, _commit())


def _month_end_fix_account(data_dir: Path, slug: str, version: int, cfg: Any) -> str:
    """The month-end fix flow as an A$500 account: saved as a forex run (a trial), its
    control beside it, the note's scorecard, and the neighbours only if (1)-(6) pass."""
    from kestrel.backtest.fx_runs import FxRunStore, compute_fx_metrics, format_fx_report
    from kestrel.backtest.runs import RunStore
    from kestrel.data import fx_hourly, indices
    from kestrel.provenance import code_version
    from kestrel.studies import economic_momentum as em
    from kestrel.studies import month_end_account as mea
    from kestrel.studies import month_end_fix as mef
    from kestrel.validation.deflated import deflated_sharpe, every_pool, format_pools
    from kestrel.validation.log import ValidationLog

    holdout = cfg.fx.holdout_start
    hours = {}
    for pair, _ in em.PAIRS.values():
        frame = fx_hourly.load(data_dir, pair).filter(pl.col("open_time") < holdout)
        hours[pair] = mef.bars_by_hour(frame)
    data = mef.Data(hours, mef.IndexCloses({c: indices.load(data_dir, c) for c in indices.INDICES}))
    runs = FxRunStore(data_dir)

    def one(threshold: float) -> tuple[Any, Any, Any, Any, str]:
        acct = mea.simulate(data, threshold)
        ctrl = mea.simulate(data, threshold, control=True)
        for a in (acct, ctrl):
            a.result.config_fingerprint = cfg.fingerprint()
            a.result.code = code_version()
        m, cm = compute_fx_metrics(acct.result), compute_fx_metrics(ctrl.result)
        run_id = runs.save(
            acct.result, m, params={"threshold_bps": round(threshold * 1e4)},
            start="2007-04", end="2022-12", research={"slug": slug, "version": version},
            detail={"control": cm.to_dict(), "round_trips": len(acct.trades),
                    "left_out": dict(acct.left_out), "by_currency": acct.by_currency(),
                    "sizing": "3/7 of equity a trade", "financing": "none (one hour)"},
        )  # fmt: skip
        return acct, ctrl, m, cm, run_id

    acct, _control, m, cm, run_id = one(mea.THRESHOLD)
    pools = every_pool([*RunStore(data_dir).summaries(), *runs.summaries(),
                        *intraday_summaries(data_dir)],
                       ValidationLog(data_dir).studies())  # fmt: skip
    dsr = deflated_sharpe(m.sharpe, m.days, m.skew, m.kurtosis, pools["forex"])
    checks = mea.scorecard(m, cm, dsr, acct.by_currency(), len(acct.trades))
    lines = ["", "  The note's tests (all needed):"]
    lines += [f"    {c.name}: {c.detail}: {'pass' if c.passed else 'FAIL'}" for c in checks]
    passed = all(c.passed for c in checks)
    if passed:
        for t in mea.NEIGHBOURS:
            n_acct, _, nm, ncm, nid = one(t)
            ok = mea.neighbour_passes(nm, ncm)
            lines.append(f"    7. Threshold {t:.0%}: Sharpe {nm.sharpe:.2f} vs control "
                         f"{ncm.sharpe:.2f} ({len(n_acct.trades)} trades; run {nid}): "
                         f"{'pass' if ok else 'FAIL'}")  # fmt: skip
            passed = passed and ok
        pools = every_pool([*RunStore(data_dir).summaries(), *runs.summaries(),
                        *intraday_summaries(data_dir)],
                           ValidationLog(data_dir).studies())  # fmt: skip
    else:
        lines.append("    7. Neighbours not run: (1)-(6) did not all pass")
    lines += ["", f"  Verdict: {'PASS' if passed else 'FAIL'}", "", "  Reported, deciding nothing:"]
    sold = [t for t in acct.trades if not t.buy]
    bought = [t for t in acct.trades if t.buy]
    lines.append(f"    Round trips {len(acct.trades)}: selling USD {len(bought)} "
                 f"({sum(t.pnl for t in bought):+.2f} AUD), buying USD {len(sold)} "
                 f"({sum(t.pnl for t in sold):+.2f} AUD); spread paid "
                 f"{sum(t.spread for t in acct.trades):.2f} AUD")  # fmt: skip
    lines.append(f"    Control: {cm.final_equity:,.2f} AUD, Sharpe {cm.sharpe:.2f}, drawdown "
                 f"{cm.max_drawdown:.1%}")  # fmt: skip
    per_year: dict[int, float] = {}
    for t in acct.trades:
        per_year[t.at.year] = per_year.get(t.at.year, 0.0) + t.pnl
    lines.append("    By year (AUD): " + ", ".join(f"{y} {v:+.2f}"
                                                for y, v in sorted(per_year.items())))  # fmt: skip
    monthly = em.monthly_returns(acct.result.equity["close_time"].to_list(),
                                 acct.result.equity["equity"].to_list())  # fmt: skip
    for name, series in _fx_overlap_series(data_dir).items():
        common = [k for k in series if k in monthly]
        if len(common) >= 3:
            c = float(np.corrcoef([monthly[k] for k in common], [series[k] for k in common])[0, 1])
            lines.append(f"    Correlation of monthly returns with {name}: {c:+.2f} over "
                         f"{len(common)} months")  # fmt: skip
    if acct.left_out:
        lines.append(
            "    Left out: " + ", ".join(f"{k} {v}" for k, v in sorted(acct.left_out.items()))
        )
    lines += [
        "",
        f"  Deflated Sharpe   {'n/a' if dsr is None else f'{dsr:.0%}'} (95% needed)",
        f"  {format_pools(pools, 'forex')}",
        f"  Run {run_id}, logged as a trial of {slug} v{version} (forex pool)",
    ]
    report = format_fx_report(acct.result, m, lines)
    target = data_dir / "studies" / "month-end-fix-account.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"note": slug, "run": run_id, "verdict": passed,
                                  "report": report}, indent=2))  # fmt: skip
    return report


def _month_end_fix_wider(data_dir: Path, slug: str, version: int, cfg: Any) -> str:
    """The month-end revival on 13 currencies: Part A, the 6 new currencies alone (a study);
    Part B, the 13-currency account (a forex run, one trial) with the note's scorecard."""
    from kestrel.backtest.fx_runs import FxRunStore, compute_fx_metrics, format_fx_report
    from kestrel.backtest.runs import RunStore
    from kestrel.data import fx_hourly, indices
    from kestrel.provenance import code_version
    from kestrel.studies import economic_momentum as em
    from kestrel.studies import month_end_account as mea
    from kestrel.studies import month_end_fix as mef
    from kestrel.validation.deflated import deflated_sharpe, every_pool, format_pools
    from kestrel.validation.log import ValidationLog

    holdout = cfg.fx.holdout_start
    every = (*mef.CURRENCIES, *mef.WIDER)
    hours = {}
    for c in every:
        pair = mef.ALL_PAIRS[c][0]
        frame = fx_hourly.load(data_dir, pair).filter(pl.col("open_time") < holdout)
        hours[pair] = mef.bars_by_hour(frame)
    closes = {c: indices.load(data_dir, c) for c in indices.ALL}
    data = mef.Data(hours, mef.IndexCloses(closes))
    runs = FxRunStore(data_dir)

    def bp(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x * 1e4:+.1f} bps"

    # Part A: the 6 new currencies alone, the whole span.
    obs, left_a = mef.observe(data, currencies=mef.WIDER)
    slope, t, n = mef.clustered_slope(obs)
    net_a = mef.mean_net(mef.trades(obs))
    a1, a2 = slope < 0 and t <= mef.T_BAR, net_a > 0
    lines = ["", "  Part A, the 6 new currencies alone (NOK, SEK, SGD, ZAR, MXN, TRY):",
             f"    A1. Slope {slope:+.4f} per unit of R (t {t:+.2f}, clustered by month; {n} "
             f"currency-months; -2 needed): {'pass' if a1 else 'FAIL'}",
             f"    A2. Net per trade {bp(net_a)} over {len(mef.trades(obs))} trades: "
             f"{'pass' if a2 else 'FAIL'}"]  # fmt: skip

    # Part B: the 13-currency account and its control.
    def account(threshold: float) -> tuple[Any, Any, Any, Any]:
        acct = mea.simulate(data, threshold, currencies=every, size=mea.WIDER_SIZE)
        ctrl = mea.simulate(data, threshold, control=True, currencies=every, size=mea.WIDER_SIZE)
        for x in (acct, ctrl):
            x.result.config_fingerprint = cfg.fingerprint()
            x.result.code = code_version()
        return acct, ctrl, compute_fx_metrics(acct.result), compute_fx_metrics(ctrl.result)

    def save(acct: Any, m: Any, cm: Any, threshold: float) -> str:
        return runs.save(
            acct.result, m, params={"threshold_bps": round(threshold * 1e4), "currencies": 13},
            start="2007-04", end="2022-12", research={"slug": slug, "version": version},
            detail={"control": cm.to_dict(), "round_trips": len(acct.trades),
                    "left_out": dict(acct.left_out), "by_currency": acct.by_currency(),
                    "sizing": "3/13 of equity a trade", "financing": "none (one hour)"},
        )  # fmt: skip

    acct, _control, m, cm = account(mea.THRESHOLD)
    run_id = save(acct, m, cm, mea.THRESHOLD)
    pools = every_pool([*RunStore(data_dir).summaries(), *runs.summaries(),
                        *intraday_summaries(data_dir)],
                       ValidationLog(data_dir).studies())  # fmt: skip
    dsr = deflated_sharpe(m.sharpe, m.days, m.skew, m.kurtosis, pools["forex"])
    checks = mea.scorecard(m, cm, dsr, acct.by_currency(), len(acct.trades), mea.WIDER_BREADTH)
    lines += ["", "  Part B, the 13-currency account (the earlier note's scorecard):"]
    lines += [f"    {c.name}: {c.detail}: {'pass' if c.passed else 'FAIL'}" for c in checks]
    passed = a1 and a2 and all(c.passed for c in checks)
    if passed:
        for thr in mea.NEIGHBOURS:
            n_acct, _, nm, ncm = account(thr)
            nid = save(n_acct, nm, ncm, thr)
            ok = mea.neighbour_passes(nm, ncm)
            lines.append(f"    7. Threshold {thr:.0%}: Sharpe {nm.sharpe:.2f} vs control "
                         f"{ncm.sharpe:.2f} ({len(n_acct.trades)} trades; run {nid}): "
                         f"{'pass' if ok else 'FAIL'}")  # fmt: skip
            passed = passed and ok
        pools = every_pool([*RunStore(data_dir).summaries(), *runs.summaries(),
                        *intraday_summaries(data_dir)],
                           ValidationLog(data_dir).studies())  # fmt: skip
    else:
        lines.append("    7. Neighbours not run: A and B (1)-(6) did not all pass")
    lines += ["", f"  Verdict: {'PASS' if passed else 'FAIL'}", "", "  Reported, deciding nothing:"]
    for label, cur, size in (("the 7 alone at 3/7 (findings 68's run: a code check)",
                              mef.CURRENCIES, mea.SIZE),
                             ("the 6 alone at 3/13", mef.WIDER, mea.WIDER_SIZE)):  # fmt: skip
        part = mea.simulate(data, currencies=cur, size=size)
        pm = compute_fx_metrics(part.result)
        lines.append(f"    Account on {label}: {pm.final_equity:,.2f} AUD, Sharpe {pm.sharpe:.2f}, "
                     f"{len(part.trades)} trades")  # fmt: skip
    per: dict[str, list[Any]] = {c: [] for c in every}
    for tr in acct.trades:
        per[tr.currency].append(tr)
    lines.append("    By currency (trades, net AUD, spread AUD): " + ", ".join(
        f"{c} {len(v)} {sum(x.pnl for x in v):+.2f} {sum(x.spread for x in v):.2f}"
        for c, v in per.items()))  # fmt: skip
    tr_try = per["TRY"]
    calm = [x for x in tr_try if x.at.year not in (2018, 2021)]
    try_all, try_calm = sum(x.pnl for x in tr_try), sum(x.pnl for x in calm)
    lines.append(f"    TRY: {try_all:+.2f} AUD over {len(tr_try)} trades; without 2018 and "
                 f"2021 {try_calm:+.2f} over {len(calm)}")  # fmt: skip
    sold = [x for x in acct.trades if not x.buy]
    bought = [x for x in acct.trades if x.buy]
    got_b, got_s = sum(x.pnl for x in bought), sum(x.pnl for x in sold)
    lines.append(f"    Selling USD {len(bought)} ({got_b:+.2f} AUD), buying USD "
                 f"{len(sold)} ({got_s:+.2f} AUD); control "
                 f"{cm.final_equity:,.2f} AUD, Sharpe {cm.sharpe:.2f}")  # fmt: skip
    per_year: dict[int, float] = {}
    for tr in acct.trades:
        per_year[tr.at.year] = per_year.get(tr.at.year, 0.0) + tr.pnl
    lines.append("    By year (AUD): " + ", ".join(f"{y} {v:+.2f}"
                                                for y, v in sorted(per_year.items())))  # fmt: skip
    monthly = em.monthly_returns(acct.result.equity["close_time"].to_list(),
                                 acct.result.equity["equity"].to_list())  # fmt: skip
    for name, series in _fx_overlap_series(data_dir).items():
        common = [k for k in series if k in monthly]
        if len(common) >= 3:
            r = float(np.corrcoef([monthly[k] for k in common], [series[k] for k in common])[0, 1])
            lines.append(f"    Correlation of monthly returns with {name}: {r:+.2f} over "
                         f"{len(common)} months")  # fmt: skip
    left = Counter(left_a) + acct.left_out
    if left:
        lines.append(
            "    Left out (currency-months, A and B): "
            + ", ".join(f"{k} {v}" for k, v in sorted(left.items()))
        )
    lines += [
        "",
        f"  Deflated Sharpe   {'n/a' if dsr is None else f'{dsr:.0%}'} (95% needed)",
        f"  {format_pools(pools, 'forex')}",
        f"  Run {run_id}, logged as a trial of {slug} v{version} (forex pool)",
    ]
    report = format_fx_report(acct.result, m, lines)
    target = data_dir / "studies" / "month-end-fix-wider.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"note": slug, "run": run_id, "verdict": passed,
                                  "report": report}, indent=2))  # fmt: skip
    return report


def _fx_value(
    data_dir: Path, slug: str, rates: Any, markup: float, holdout: datetime
) -> tuple[str, Path]:
    """The FX value study on both day ends, with the overlap correlations."""
    from kestrel.data import fx
    from kestrel.data import oecd_revisions as oecd
    from kestrel.studies import economic_momentum as em
    from kestrel.studies import fx_value as fv

    frame = oecd.load(data_dir, oecd.CPI_6Y)
    wanted = {f"{em.from_index(em.month_index(fv.FIRST_DECISION) - 1):%Y%m}",
              f"{em.from_index(em.month_index(fv.LAST_DECISION) - 1):%Y%m}"}  # fmt: skip
    have = set(frame["edition"].unique().to_list())
    if not wanted <= have:
        raise ValueError(f"the CPI file lacks editions {sorted(wanted - have)}; re-ingest")
    revised_edition = max(have)
    real_editions = frame.filter(pl.col("edition") != revised_edition)
    revised_rows = frame.filter(pl.col("edition") == revised_edition)
    real, revised = fv.prepare_cpi(real_editions, revised_rows, revised_edition)
    since = datetime(2002, 5, 1, tzinfo=UTC)  # the first full month of OANDA dailies
    inputs = {}
    for end in ("ny", "utc"):
        closes = {}
        for pair, _ in em.PAIRS.values():
            bars, _ = fx.trading_days(fx.load(data_dir, pair, end), end)
            bars = bars.filter((pl.col("open_time") >= since) & (pl.col("open_time") < holdout))
            closes[pair] = em.month_end_closes(bars, end)
        market = em.Market(closes, rates, rates.known_rate, markup)
        inputs[end] = fv.Inputs(market, real, revised)
    result = fv.study(inputs["ny"], inputs["utc"])
    gone = Counter(c for side in real.values() for c in side.missing)
    if gone:
        result.notes.append(
            "CPI missing (decision months): "
            + ", ".join(f"{c} {k}" for c, k in sorted(gone.items()))
        )
    gone_rev = Counter(c for side in revised.values() for c in side.missing)
    if gone_rev:
        result.notes.append(
            f"revised CPI ({revised_edition}) missing: "
            + ", ".join(f"{c} {k}" for c, k in sorted(gone_rev.items()))
        )
    result.overlap["carry factor"] = fv.correlation(result.ny, fv.by_held(result.ny.carry))
    result.overlap["trend factor"] = fv.correlation(result.ny, fv.by_held(result.ny.trend))
    em_frame = oecd.load(data_dir)
    em_real, em_revised, _ = em.prepare_signals(em_frame, max(em_frame["edition"].to_list()))
    em_run = em.run(em.Inputs(inputs["ny"].market, em_real, em_revised), "ny", factors=False)
    result.overlap["economic momentum"] = fv.correlation(
        result.ny, {fv.held(m): m.gross for m in em_run.months}
    )
    for name, series in _fx_overlap_series(data_dir).items():
        result.overlap[name] = fv.correlation(result.ny, series)
    report = fv.format_result(result)
    return report, fv.save(result, slug, report, data_dir, _commit())


@app.command("event-study")
def event_study(
    event: Annotated[
        str,
        typer.Argument(
            help="perp-listing, token-unlocks, coinbase-listing, oi-flush, oi-flush-market, "
            "pre-fomc, crowded-shorts, crowded-shorts-regime or crowded-shorts-many."
        ),
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """An event study (kestrel.studies.events), run once from its frozen note: what coins
    do after an event, against the other coins at the same time, before the holdout.
    Exploration-half coins plus BTC, ETH and SOL; never the locked confirmation half."""
    from kestrel.data.panel import load_panel
    from kestrel.studies import events
    from kestrel.studies.cross_section import perp_funding

    notes = {
        "perp-listing": ("does-a-perp-listing-mark-a-top", "study:perp-listing"),
        "token-unlocks": ("do-coins-fall-into-large-token-unlocks", "study:token-unlocks"),
        "coinbase-listing": (
            "does-a-coinbase-listing-move-a-coin-on-binance",
            "study:coinbase-listing",
        ),
    }
    notes["oi-flush"] = ("do-falls-with-forced-perp-selling-bounce-more", "study:oi-flush")
    notes["oi-flush-market"] = (
        "do-market-wide-liquidation-flushes-bounce-on",
        "study:oi-flush-market",
    )
    notes["pre-fomc"] = ("do-crypto-prices-rise-into-fed-statements", "study:pre-fomc")
    notes["crowded-shorts"] = ("do-crowded-shorts-predict-squeezes", "study:crowded-shorts")
    notes["crowded-shorts-many"] = (
        "do-many-crowded-shorts-on-one-day-squeeze",
        "study:crowded-shorts-many",
    )
    notes["crowded-shorts-regime"] = (
        "do-crowded-shorts-squeeze-when-the-market-trends",
        "study:crowded-shorts-regime",
    )
    if event not in notes:
        typer.echo(f"no event study {event!r}; one of {', '.join(notes)}", err=True)
        raise typer.Exit(code=1)
    slug, implementation = notes[event]
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        cfg = load_config(config)
        if cfg.split is None:
            raise ValueError("no exploration split; the study's universe is its exploration half")
        holdout = cfg.backtest.holdout_start
        last = holdout - timedelta(days=1)
        if event == "crowded-shorts-many":
            from kestrel.studies import crowded_shorts_many as csm
            from kestrel.studies import crowded_shorts_regime as csr

            crowded, _ = _crowded_shorts(cfg, data_dir, holdout)
            btc = ParquetStore(data_dir).read("BTCUSDT", Interval.D1, None, holdout)
            btc = btc.sort("open_time")
            btc_on = csr.btc_filter(
                list(zip(btc["open_time"].to_list(), map(float, btc["close"]), strict=True))
            )
            many = csm.run(crowded.events, btc_on)
            report = csm.format_result(many, crowded.coins)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = csm.save(many, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if event == "crowded-shorts-regime":
            from kestrel.studies import crowded_shorts_regime as csr

            crowded, _ = _crowded_shorts(cfg, data_dir, holdout)
            btc = ParquetStore(data_dir).read("BTCUSDT", Interval.D1, None, holdout)
            btc = btc.sort("open_time")
            btc_on = csr.btc_filter(
                list(zip(btc["open_time"].to_list(), map(float, btc["close"]), strict=True))
            )
            split = csr.run(crowded.events, btc_on)
            report = csr.format_result(split)
            report += (
                f"\n\n  Findings 45's events reproduced: {len(crowded.events)} on {crowded.dates} "
                f"dates, verdict {crowded.verdict}"
            )
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = csr.save(split, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if event == "crowded-shorts":
            from kestrel.studies import crowded_shorts

            found, report = _crowded_shorts(cfg, data_dir, holdout)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = crowded_shorts.save(found, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if event == "oi-flush":
            from kestrel.studies import oi_flush

            found, report = _oi_flush(cfg, data_dir, holdout)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = oi_flush.save(found, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if event == "pre-fomc":
            from kestrel.data.fomc import statement_days
            from kestrel.studies import pre_fomc

            pick: dict[str, Any] = {}
            costs: dict[str, float] = {}
            for coin in ("BTC", "ETH"):
                symbol = f"{coin}USDT"
                bars = ParquetStore(data_dir).read(symbol, Interval.H4, None, holdout)
                if bars.is_empty():
                    raise ValueError(f"no 4h bars for {symbol}; run kestrel ingest -i 4h")
                times = bars["open_time"].to_list()
                pick[coin] = pre_fomc.Bars(
                    dict(zip(times, map(float, bars["open"]), strict=True)),
                    dict(zip(times, map(float, bars["close"]), strict=True)),
                )
                half = (
                    float(cfg.costs.half_spread_bps)
                    if symbol in cfg.instruments
                    else max(float(b) for _, b in cfg.universe.spread_tiers)
                )
                costs[coin] = 2 * (float(cfg.costs.taker_fee_bps) + half) / 1e4
            found = pre_fomc.run(pick["BTC"], pick["ETH"], statement_days(), costs, holdout)
            report = pre_fomc.format_result(found)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = pre_fomc.save(found, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if event == "oi-flush-market":
            from kestrel.studies import oi_flush_market

            found, report = _oi_flush_market(cfg, data_dir, holdout)
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = oi_flush_market.save(found, slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        coins = sorted(cfg.split.exploration | {"BTCUSDT", "ETHUSDT", "SOLUSDT"})
        panel: pl.DataFrame = load_panel(
            ParquetStore(data_dir), coins, Interval.D1, Month(2017, 8), Month(last.year, last.month)
        )
        panel = panel.filter(pl.col("open_time") < holdout)
        tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
        if event == "token-unlocks":
            from kestrel.data import unlocks

            schedules, gecko = unlocks.load(data_dir)
            mapping, dropped = unlocks.ticker_map(schedules, gecko)
            mapped = {p: c for p, c in mapping.items() if c in coins}
            target = Path(data_dir) / "unlocks" / "mapping.json"
            target.write_text(json.dumps({"mapped": mapping, "dropped": dropped}, indent=2))
            result, splits, unlocked, path = events.run_token_unlocks(
                panel, schedules, mapped, holdout, tiers
            )
            store.mark_backtested(s.slug, note.version)
            report = events.format_unlocks(result, splits, len({u.coin for u in unlocked}))
            typer.echo(report)
            saved = events.save(event, slug, result, report, path, data_dir, _commit())
            typer.echo(f"Saved for the dashboard: {saved}")
            typer.echo(f"\nMapping written to {target} ({len(mapping)} protocols mapped).")
            return
        if event == "coinbase-listing":
            # Its own universe: every coin outside the locked half (note v1).
            stored = [s for s, iv in ParquetStore(data_dir).datasets() if iv is Interval.D1]
            coins = events.open_universe(stored, cfg.split.confirmation)
            panel = load_panel(
                ParquetStore(data_dir), coins, Interval.D1, Month(2017, 8),
                Month(last.year, last.month),
            ).filter(pl.col("open_time") < holdout)  # fmt: skip
            listed = external.load(data_dir, external.LISTINGS)
            days = {f"{b}USDT": d for b, d in zip(listed["base"], listed["first_day"], strict=True)}
            result, found, path = events.run_coinbase_listing(
                panel, {c: d for c, d in days.items() if c in coins}, holdout, tiers
            )
            store.mark_backtested(s.slug, note.version)
            report = events.format_result(f"Coinbase listings (note {slug})", result)
            typer.echo(report)
            typer.echo(f"\n{len(found)} events found (the note counted them before any return).")
            saved = events.save(event, slug, result, report, path, data_dir, _commit())
            typer.echo(f"Saved for the dashboard: {saved}")
            return
        first: dict[str, datetime | None] = {}
        for c in coins:
            f = perp_funding(str(data_dir), c)
            first[c] = None if f is None or f.height == 0 else f["time"].min()  # type: ignore[assignment]
        result, found, path = events.run_perp_listing(panel, first, holdout, tiers)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    report = events.format_result(f"Perp listings (note {slug})", result)
    typer.echo(report)
    typer.echo(f"\n{len(found)} events found (the note counted 102 before any return was read).")
    saved = events.save(event, slug, result, report, path, data_dir, _commit())
    typer.echo(f"Saved for the dashboard: {saved}")


@app.command("short-study")
def short_study(
    name: Annotated[
        str,
        typer.Argument(
            help="btc-regime-trend, btc-rotation, trend-vol-target, long-short-momentum, "
            "cash-and-carry, cash-and-carry-okx, perp-listing, perp-listing-2, "
            "monitoring-tag or monitoring-tag-2."
        ),
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    holdout_year: Annotated[
        bool,
        typer.Option(
            "--holdout-year",
            help="cash-and-carry-okx only: its Part 2, the holdout year, once (not a trial).",
        ),
    ] = False,
) -> None:
    """A hypothetical shorting study (docs/rules.md, "Parked"), run once from its
    frozen note, before the holdout. Each market is logged as a trial; a pass is
    needs-shorting, never traded."""
    from kestrel.data.panel import load_panel
    from kestrel.studies import shorting
    from kestrel.studies.cross_section import perp_funding
    from kestrel.validation.deflated import deflated_sharpe, trial_set
    from kestrel.validation.log import Look, Study, ValidationLog

    if name == "monitoring-tag":
        _tag_short(research_dir, data_dir, config)
        return
    if name == "monitoring-tag-2":
        _tag_short_2(research_dir, data_dir, config)
        return
    if name == "perp-listing-2":
        _perp_listing_2(research_dir, data_dir, config)
        return
    if name == "cash-and-carry-okx":
        if holdout_year:
            _carry_okx_holdout(research_dir, data_dir, config)
        else:
            _carry_okx(research_dir, data_dir, config)
        return
    if name not in shorting.NOTES:
        typer.echo(f"no shorting study {name!r}; one of {', '.join(shorting.NOTES)}", err=True)
        raise typer.Exit(code=1)
    slug, implementation = shorting.NOTES[name]
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        last = holdout - timedelta(days=1)
        bars = ParquetStore(data_dir)

        def panel_for(coins: list[str]) -> pl.DataFrame:
            panel: pl.DataFrame = load_panel(
                bars, coins, Interval.D1, Month(2017, 8), Month(last.year, last.month)
            )
            return panel.filter(pl.col("open_time") < holdout)

        def funding_for(coin: str) -> pl.DataFrame | None:
            f = perp_funding(str(data_dir), coin)
            return None if f is None else f.filter(pl.col("time") < holdout)

        tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
        exploration = sorted(cfg.split.exploration) if cfg.split else None
        outcome = shorting.run_note(
            name, panel_for, funding_for, tiers, float(cfg.costs.taker_fee_bps) / 1e4,
            exploration, holdout,
        )  # fmt: skip
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    log = ValidationLog(data_dir)
    first = outcome.results[0]
    span = (str(getattr(first, "first", "")), str(getattr(first, "last", "")))
    for market, sharpe in outcome.looks:
        log.save(
            Study(
                kind="short-study", strategy=implementation, symbol=market, interval="1d",
                start=span[0], end=span[1], looks=[Look({}, sharpe)], verdict=outcome.verdict,
                detail={"note": slug, "hypothetical": True},
            )
        )  # fmt: skip
    trials = trial_set([*RunStore(data_dir).summaries(), *intraday_summaries(data_dir)],
                       log.studies())  # fmt: skip
    for r in outcome.results:
        if isinstance(r, shorting.LegResult):
            r.deflated = deflated_sharpe(r.sharpe, r.days, r.skew, r.kurtosis, trials)
        elif isinstance(r, shorting.NeutralResult):
            r.deflated = deflated_sharpe(r.sharpe, r.days, None, None, trials)
        elif isinstance(r, shorting.ListingShortResult):
            r.deflated = deflated_sharpe(r.sharpe, r.days, r.skew, r.kurtosis, trials)
    text = outcome.text
    if any(isinstance(r, shorting.LegResult) for r in outcome.results):
        legs = [r for r in outcome.results if isinstance(r, shorting.LegResult)]
        need = 1 if name == "btc-rotation" else 2
        text = shorting.format_leg(text.splitlines()[0], legs, need)
    elif isinstance(first, shorting.NeutralResult):
        text = shorting.format_neutral(first)
    elif isinstance(first, shorting.ListingShortResult):
        text = shorting.format_listing_short(first)
    store.mark_backtested(s.slug, note.version)
    outcome.text = text
    from kestrel.provenance import code_version

    version = code_version()
    commit = (
        None if version.commit is None else version.commit + ("-dirty" if version.dirty else "")
    )
    saved = shorting.save(outcome, slug, data_dir, commit)
    typer.echo(text)
    typer.echo(f"\nLogged {len(outcome.looks)} trial(s); the main pool now has {trials.count}.")
    typer.echo(f"Saved for the dashboard: {saved}")


def _tag_short(research_dir: Path, data_dir: Path, config: Path) -> None:
    """Shorting the Monitoring Tag (hypothetical): a study, not a trial, so nothing is
    logged to the trial pool. Needs kestrel ingest-tag-perps first."""
    from kestrel.studies import tag_short

    slug = "shorting-coins-given-binance-s-monitoring-tag"
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != "study:short-monitoring-tag":
            raise ValueError(f"{slug} names {note.implementation}, not study:short-monitoring-tag")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
        perps = {}
        for _, coins in tag_short.EVENTS:
            for coin in coins:
                got = tag_short.load_perp(data_dir, coin, holdout)
                if got is not None:
                    perps[coin] = got
        spot = tag_short.load_spot(data_dir, holdout)
        events = delistings.load(data_dir).filter(pl.col("announced_at") < holdout)
        delisted: dict[str, list[date]] = {}
        for coin, at in events.select("coin", "announced_at").iter_rows():
            delisted.setdefault(coin, []).append(at.date())
        result = tag_short.run(perps, spot, delisted, tiers, holdout.date())
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    report = tag_short.format_result(result)
    typer.echo(report)
    typer.echo(f"Saved: {tag_short.save(result, slug, report, data_dir, _commit())}")


@app.command("option-study")
def option_study(
    name: Annotated[str, typer.Argument(help="vol-straddle.")],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """A hypothetical options study (docs/rules.md, "Parked": no route to options), run once
    from its frozen note, before the holdout. A study, not a trial; a pass is never traded."""
    from kestrel.data.features import (
        REGIME_VOLATILE,
        REGIME_VOLATILE_4H,
        attach_regime_volatile,
    )
    from kestrel.studies import vol_straddle as vs

    notes = {"vol-straddle": ("do-straddles-pay-in-the-volatile-regime", "study:vol-straddle")}
    if name not in notes:
        typer.echo(f"no options study {name!r}; one of {', '.join(notes)}", err=True)
        raise typer.Exit(code=1)
    slug, implementation = notes[name]
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        rows: list[vs.Straddle] = []
        for symbol in ("BTCUSDT", "ETHUSDT"):
            bars = ParquetStore(data_dir).read(symbol, Interval.D1, None, holdout)
            bars = bars.sort("open_time")
            if bars.is_empty():
                raise ValueError(f"no daily bars for {symbol}")
            daily = attach_regime_volatile(bars, symbol, Interval.D1, data_dir, "1d")
            fast = attach_regime_volatile(bars, symbol, Interval.D1, data_dir, "4h")
            times = [t.date() for t in bars["open_time"].to_list()]
            closes = dict(zip(times, map(float, bars["close"]), strict=True))
            volatile = {
                d: v == 1.0
                for d, v in zip(times, daily[REGIME_VOLATILE].to_list(), strict=True)
                if v is not None
            }
            volatile_4h = {
                d: v == 1.0
                for d, v in zip(times, fast[REGIME_VOLATILE_4H].to_list(), strict=True)
                if v is not None
            }
            dv = external.load(data_dir, f"dvol:{symbol.removesuffix('USDT')}")
            dvol = {
                d: float(v)
                for d, v in zip(dv["date"], dv["value"], strict=True)
                if d < holdout.date()
            }
            rows += vs.straddles(symbol, closes, dvol, volatile, volatile_4h)
        result = vs.run(rows)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    report = vs.format_result(result)
    typer.echo(report)
    typer.echo(f"Saved: {vs.save(result, slug, report, data_dir, _commit())}")


@app.command("ingest-tags")
def ingest_tags(
    since: Annotated[str, typer.Option(help="Oldest notice to read, YYYY-MM-DD.")] = "2023-07-01",
    data_dir: DataDir = Path("data"),
) -> None:
    """Log Binance's Monitoring Tag notices not yet logged (kestrel.data.tags): append-only,
    each with when it was first seen. Titles only; no prices."""
    from kestrel.data import tags

    try:
        with httpx.Client(timeout=60) as http:
            new = tags.ingest(http, data_dir, date.fromisoformat(since))
    except (httpx.HTTPError, ValueError, KeyError) as e:
        typer.echo(f"tags: {e}", err=True)
        raise typer.Exit(code=1) from None
    for n in new:
        mark = " (backfilled)" if n.backfilled else ""
        typer.echo(
            f"{n.effective}{mark}: + {', '.join(n.added) or '-'}; - {', '.join(n.removed) or '-'}"
            + (f"  PARSE ERROR: {n.parse_error}: {n.title}" if n.parse_error else "")
        )
    typer.echo(
        f"{len(new)} new notice(s); {len(tags.load(data_dir))} logged in {tags.path(data_dir)}"
    )
    if any(n.parse_error for n in new):
        raise typer.Exit(code=1)


def _tag_short_2(research_dir: Path, data_dir: Path, config: Path) -> None:
    """The Monitoring Tag short on new tags (hypothetical; a study, not a trial). Reads the
    holdout year once, recorded before the result is shown. Needs kestrel ingest-tag-perps
    --new-tags and the tag log (kestrel ingest-tags) first."""
    from kestrel.data import tags
    from kestrel.studies import tag_short, tag_short_2

    slug = tag_short_2.SLUG
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != "study:short-monitoring-tag-2":
            raise ValueError(
                f"{slug} names {note.implementation}, not study:short-monitoring-tag-2"
            )
        if (Path(data_dir) / "holdout" / f"{slug}.json").exists():
            raise ValueError(f"{slug} has already read the holdout; it is used once")
        cfg = load_config(config)
        tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
        until, since = tag_short_2.UNTIL, tag_short_2.SINCE
        perps = {}
        for _, coins in tag_short_2.EVENTS:
            for coin in coins:
                got = tag_short.load_perp(data_dir, coin, until, since=since)
                if got is not None:
                    perps[coin] = got
        spot = tag_short.load_spot(data_dir, until, since=since)
        events = delistings.load(data_dir).filter(pl.col("announced_at") < until)
        delisted: dict[str, list[date]] = {}
        for coin, at in events.select("coin", "announced_at").iter_rows():
            delisted.setdefault(coin, []).append(at.date())
        typer.echo(f"HOLDOUT READ: {slug} v{note.version} (tagged coins and their spot controls)")
        result = tag_short_2.run(perps, spot, delisted, tiers, tags.load(data_dir))
        recorded = tag_short_2.record(data_dir, note.version, result)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    report = tag_short.format_result(result, events=tag_short_2.EVENTS)
    read = tag_short_2.coins_read(result)
    report += (
        f"\n\n  Holdout-year prices read for {len(read)} coins (recorded in {recorded}):\n    "
        + ", ".join(read)
    )
    typer.echo(report)
    saved = tag_short.save(result, slug, report, data_dir, _commit(), name="short-monitoring-tag-2")
    typer.echo(f"Saved: {saved}")


@app.command("ingest-tag-perps")
def ingest_tag_perps(
    data_dir: DataDir = Path("data"),
    new_tags: Annotated[
        bool,
        typer.Option(
            help="The revival note's 14 announcements (kestrel.studies.tag_short_2), with the "
            "current month topped up from Binance's futures API."
        ),
    ] = False,
) -> None:
    """The perp daily bars and funding the Monitoring Tag short study needs, for each tagged
    coin's window (from Binance's archive). Funding is merged into stored history."""
    from kestrel.studies import tag_short, tag_short_2

    def show(coin: str, symbol: str) -> None:
        typer.echo(f"  {coin}: {symbol}")

    try:
        with httpx.Client(timeout=60) as http:
            if not new_tags:
                found = tag_short.ingest_perps(data_dir, http, on_coin=show)
            else:
                found = tag_short.ingest_perps(
                    data_dir, http, on_coin=show, events=tag_short_2.EVENTS
                )
                # The archive has whole months only: the current one comes from the API.
                current = date(2026, 11, 1)
                for (coin, day0), symbol in found.items():
                    if symbol and day0 + timedelta(days=tag_short.HOLD_DAYS + 1) >= current:
                        n = tag_short_2.topup_perp(
                            http, data_dir, symbol, current, tag_short_2.UNTIL
                        )
                        typer.echo(f"  {coin} ({day0}): {n} bars topped up from the API")
    except httpx.HTTPError as e:
        typer.echo(f"ingest-tag-perps: {e}", err=True)
        raise typer.Exit(code=1) from None
    have = sum(v is not None for v in found.values())
    typer.echo(f"{have} of {len(found)} tagged coins have a perp in the archive for their window")


@app.command("cross-study")
def cross_study(
    signal: Annotated[str, typer.Argument(help="funding or taker-flow.")],
    research: Annotated[
        str, typer.Option(help="The frozen note that pre-registers this run (marked as run).")
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Does a coin's funding or taker flow predict its next week against the other coins,
    beyond its past week and size? Exploration-half coins plus BTC, ETH and SOL (never the
    locked confirmation half), Sunday closes, before the holdout. ``active-addresses``: do
    coins with more on-chain use for their price earn more next month (ten own-chain coins)?"""
    implementations = {
        "funding": "study:funding-cross-section",
        "taker-flow": "study:taker-flow",
        "active-addresses": "study:active-addresses",
    }
    store = ResearchStore(research_dir)
    try:
        if signal not in implementations:
            raise ValueError("signal must be funding, taker-flow or active-addresses")
        s, note = store.require_testable(research)
        if note.implementation != implementations[signal]:
            raise ValueError(
                f"{research} names {note.implementation}, not {implementations[signal]}"
            )
        cfg = load_config(config)
        if signal == "active-addresses":
            from kestrel.data.coinmetrics import CoinMetricsError
            from kestrel.studies import active_addresses as aa

            try:
                held, fee, missing = _address_coins(cfg, data_dir)
            except CoinMetricsError as e:
                raise ValueError(str(e)) from None
            found = aa.run(held, fee, missing)
            report = aa.format_result(found, held, fee, aa.run(held, fee, lag=1))
            store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            saved = aa.save(found, s.slug, report, data_dir, _commit())
            typer.echo(f"Saved: {saved}")
            return
        if cfg.split is None:
            raise ValueError("no exploration split; the study's universe is its exploration half")
        coins = sorted(cfg.split.exploration | SEARCHED)
        panel = build_panel(str(data_dir), coins, cfg.backtest.holdout_start)
        # One weekly round trip at the narrowest band an eligible (20M+) coin can't beat:
        # the taker fee and the 20M-100M band's half-spread, both ways.
        c = cfg.costs
        band = min(float(b) for v, b in cfg.universe.spread_tiers if float(v) == MIN_VOLUME)
        hurdle = math.log1p(2 * (float(c.taker_fee_bps) + band) / 1e4)
        result = run_cross_study(panel, signal, hurdle)  # type: ignore[arg-type]
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(format_cross_study(result))


def _address_coins(cfg: Config, data_dir: Path) -> tuple[dict[str, Any], float, dict[str, int]]:
    """The active-addresses study's ten coins: Coin Metrics days and Binance bars before the
    holdout, and each day's half-spread as known at its open (the band at the day before's
    close). Refuses a coin in the locked half."""
    from kestrel.backtest.spread import with_half_spread
    from kestrel.data import coinmetrics
    from kestrel.studies import active_addresses as aa

    holdout = cfg.backtest.holdout_start
    locked = set(cfg.split.confirmation) if cfg.split else set()
    tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
    chain = coinmetrics.load(data_dir).filter(pl.col("date") < holdout.date())
    store = ParquetStore(data_dir)
    coins: dict[str, Any] = {}
    for name in aa.COINS:
        symbol = f"{name}USDT"
        if symbol in locked:
            raise ValueError(f"{symbol} is in the locked half; the study never reads it")
        part = chain.filter(pl.col("asset") == name.lower())
        bars = store.read(symbol, Interval.D1, None, holdout).sort("open_time")
        if part.height == 0 or bars.height == 0:
            raise ValueError(f"no data for {name}: run kestrel ingest-coinmetrics and ingest")
        days = [t.date() for t in bars["open_time"].to_list()]
        if symbol in cfg.instruments:
            known = [float(cfg.costs.half_spread_bps) / 1e4] * bars.height
        else:
            banded = with_half_spread(
                bars.select("quote_volume").with_columns(_c=pl.lit(0)),
                cfg.universe.volume_window_days, tiers, ["_c"],
            )  # fmt: skip
            widest = max(b for _, b in tiers)
            at_close = [float(h) if h is not None else widest for h in banded["half_spread"]]
            known = [widest, *at_close[:-1]]  # a day's open knows the day before's close
        coins[name] = aa.Coin(
            addresses={d: float(v) for d, v in part.select("date", "active_addresses")
                       .drop_nulls().iter_rows()},
            market_cap={d: float(v) for d, v in part.select("date", "market_cap")
                        .drop_nulls().iter_rows()},
            opens=dict(zip(days, map(float, bars["open"]), strict=True)),
            closes=dict(zip(days, map(float, bars["close"]), strict=True)),
            half_spread=dict(zip(days, known, strict=True)),
        )  # fmt: skip
    missing = coinmetrics.gaps(chain)
    return coins, float(cfg.costs.taker_fee_bps) / 1e4, {k.upper(): v for k, v in missing.items()}


@app.command("anchor-study")
def anchor_study(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    interval: IntervalOpt = Interval.H1,
    tolerance_bps: Annotated[
        int, typer.Option(help="How close to the midpoint counts as a pullback, in bps.")
    ] = 50,
    horizon_days: Annotated[int, typer.Option(help="Days measured after each anchor day.")] = 4,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Is Monday's range special? Every weekday's range measured the same way (backlog S1).

    A raw-effect study, run before any trading rule. It never uses the holdout."""
    try:
        cfg = load_config(config)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    first, after = Month.parse(start), Month.parse(end).next()
    until = datetime(after.year, after.month, 1, tzinfo=UTC)
    if until > cfg.backtest.holdout_start:
        typer.echo(
            f"the range reaches the holdout (from {cfg.backtest.holdout_start:%Y-%m-%d}); "
            "studies never use it",
            err=True,
        )
        raise typer.Exit(code=1)
    bars = ParquetStore(data_dir).read(
        symbol, interval, datetime(first.year, first.month, 1, tzinfo=UTC), until
    )
    # The hurdle is one round trip of fee and spread: what a trade must clear to pay.
    c = cfg.costs
    hurdle = float(2 * (c.taker_fee_bps + c.half_spread_bps)) / 1e4
    try:
        result = run_study(
            bars,
            symbol.upper(),
            horizon_days=horizon_days,
            tolerance=tolerance_bps / 1e4,
            hurdle=hurdle,
        )
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(format_study(result))


@app.command()
def regimes(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")] = "2017-08",
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")] = "2025-10",
    interval: Annotated[
        str, typer.Option(help="1d (the preset) or 4h (findings 23's 4h model).")
    ] = "1d",
    save: Annotated[
        bool, typer.Option(help="Store the fit (data/regimes/, or data/regimes/4h/).")
    ] = False,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Market regimes from a hidden Markov model refitted monthly on past data only.

    Describes the states; it doesn't trade them. Never uses the holdout. A 4h fit is what
    the regime_volatile_4h feature reads; the dashboard shows only daily fits."""
    if interval not in ("1d", "4h"):
        typer.echo("--interval is 1d or 4h", err=True)
        raise typer.Exit(code=1)
    try:
        cfg = load_config(config)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    first, after = Month.parse(start), Month.parse(end).next()
    until = datetime(after.year, after.month, 1, tzinfo=UTC)
    if until > cfg.backtest.holdout_start:
        typer.echo(
            f"the range reaches the holdout (from {cfg.backtest.holdout_start:%Y-%m-%d}); "
            "studies never use it",
            err=True,
        )
        raise typer.Exit(code=1)
    bars = ParquetStore(data_dir).read(
        symbol, Interval(interval), datetime(first.year, first.month, 1, tzinfo=UTC), until
    )
    preset = REGIME_PRESET if interval == "1d" else FAST_PRESET
    typer.echo(f"Fitting {symbol.upper()} {interval} month by month; this takes a few minutes...")
    try:
        result = walk_regimes(bars, preset)
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(format_regimes(result, bars, symbol.upper()))
    if save:
        RegimeStore(data_dir, interval).save(symbol.upper(), result, bars)
        typer.echo(f"Saved to {RegimeStore(data_dir, interval).root / symbol.upper()}.json")


@app.command()
def update(
    symbols: list[str],
    interval: IntervalOpt = Interval.D1,
    data_dir: DataDir = Path("data"),
) -> None:
    """Add the latest closed bars from Binance's live API to stored markets (after the
    monthly archive). Each update is audited; problems are reported, never repaired."""
    store = ParquetStore(data_dir)
    failed = False
    with httpx.Client(timeout=30) as http:
        for symbol in symbols:
            try:
                up = live.update(store, symbol, interval, http)
            except (ValueError, httpx.HTTPError) as e:
                typer.echo(f"{symbol.upper()}: {e}", err=True)
                failed = True
                continue
            last = f"{up.last:%Y-%m-%d %H:%M}" if up.last else "none"
            gaps = f", {up.quality.missing_bars} missing" if up.quality.missing_bars else ""
            state = "clean" if up.quality.is_clean else "PROBLEMS"
            typer.echo(
                f"{up.symbol} {interval.value}: {up.new_bars} new bars, last {last} UTC "
                f"({state}{gaps})"
            )
            failed = failed or not up.quality.is_clean
    if failed:
        raise typer.Exit(code=1)


@app.command("volatile-study")
def volatile_study(
    symbols: list[str],
    horizon_days: Annotated[int, typer.Option(help="Days after the signal to measure.")] = 7,
    signal: Annotated[
        str,
        typer.Option(help="macd (its direction), stablecoins (supply growth) or vwap."),
    ] = "macd",
    research: Annotated[
        str | None,
        typer.Option(help="The frozen note that pre-registers this run (marked as run)."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Which way do volatile spells go? MACD's direction on the regime model's volatile days
    against the next week's return (a raw-effect study). Daily bars; never uses the holdout."""
    store = ResearchStore(research_dir)
    try:
        if research is not None:
            s, note = store.require_testable(research)
            wanted = "study:volatile-direction" if signal == "macd" else f"study:volatile-{signal}"
            if note.implementation != wanted:
                raise ValueError(f"{research} names {note.implementation}, not this study")
        cfg = load_config(config)
        if signal == "vwap":
            report = _volatile_vwap(symbols, data_dir, cfg)
            if research is not None:
                store.mark_backtested(s.slug, note.version)
            typer.echo(report)
            return
        markets = {}
        for symbol in symbols:
            bars = ParquetStore(data_dir).read(
                symbol, Interval.D1, None, cfg.backtest.holdout_start
            )
            if bars.is_empty():
                raise ValueError(f"no stored {symbol.upper()} 1d bars; ingest them first")
            markets[symbol.upper()] = attach_features(
                bars,
                ("regime_volatile", "stablecoins_up")
                if signal == "stablecoins"
                else ("regime_volatile",),
                symbol,
                Interval.D1,
                data_dir,
            )
        c = cfg.costs
        hurdle = math.log1p(float(2 * (c.taker_fee_bps + c.half_spread_bps)) / 1e4)
        result = run_volatile_study(
            markets, horizon_days=horizon_days, hurdle=hurdle, signal=signal
        )
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    if research is not None:
        store.mark_backtested(s.slug, note.version)
    typer.echo(format_volatile_study(result))


def _volatile_vwap(symbols: list[str], data_dir: Path, cfg: Config) -> str:
    """VWAP's direction in volatile spells (note does-vwap-tell-which-way-volatile-spells-go):
    the symbols pooled for the verdicts; each coin apart, and SOL on the 4h warning alone
    (it has no daily regime), as information."""
    from kestrel.data.features import REGIME_VOLATILE_4H, attach_regime_volatile
    from kestrel.studies import volatile_vwap as vv

    holdout = cfg.backtest.holdout_start
    store = ParquetStore(data_dir)

    def load(symbol: str, daily_regime: bool) -> list[vv.Day]:
        bars = store.read(symbol, Interval.D1, None, holdout).sort("open_time")
        if bars.is_empty():
            raise ValueError(f"no stored {symbol.upper()} 1d bars; ingest them first")
        if daily_regime:
            bars = attach_features(bars, ("regime_volatile",), symbol, Interval.D1, data_dir)
        bars = attach_regime_volatile(bars, symbol, Interval.D1, data_dir, "4h")
        if REGIME_VOLATILE_4H not in bars.columns:
            raise ValueError(f"no 4h regime fit for {symbol.upper()}")
        hourly = store.read(symbol, Interval.H1, None, holdout)
        if hourly.is_empty():
            raise ValueError(f"no stored {symbol.upper()} 1h bars; ingest them first")
        return vv.days(bars, vv.daily_vwap(hourly), symbol.upper())

    pooled = {sym.upper(): load(sym, True) for sym in symbols}
    a, b = vv.judge(pooled, "daily"), vv.judge(pooled, "4h")
    extra: list[str] = []
    for market, rows in pooled.items():
        one = {market: rows}
        for flag, name in (("daily", "A"), ("4h", "B")):
            v = vv.judge(one, flag)  # type: ignore[arg-type]
            extra.append(
                f"    {market} ({name}): spread {vv._pct(v.volatile.spread)} "
                f"(P {vv._p(v.volatile.p_positive)}), up weeks {vv._pct(v.up_mean)}, "
                f"{v.verdict}"
            )
    if "SOLUSDT" not in pooled:
        try:
            sol = vv.judge({"SOLUSDT": load("SOLUSDT", False)}, "4h")
            extra.append(
                f"    SOLUSDT (B only): spread {vv._pct(sol.volatile.spread)} "
                f"(P {vv._p(sol.volatile.p_positive)}), up weeks {vv._pct(sol.up_mean)}, "
                f"{sol.verdict}"
            )
        except ValueError as e:
            extra.append(f"    SOLUSDT: not measured ({e})")
    return vv.format_result(list(pooled), a, b, extra)


MIN_ORDER_NOTE = "does-the-5-usdt-minimum-distort-the-basket"


@app.command("min-order-study")
def min_order_study(
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Does the 5 USDT minimum distort the basket results? Each fixed pair (a saved run and
    its comparison) re-run at its own cash and at 5,000 USDT, unsaved, from the frozen note
    (kestrel.studies.min_orders). A study, not a trial."""
    from decimal import Decimal

    from kestrel.backtest.runs import RunRequest, RunStore, execute
    from kestrel.data.binance_vision import Month
    from kestrel.studies import min_orders as mo

    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(MIN_ORDER_NOTE)
        if note.implementation != "study:min-orders":
            raise ValueError(f"{MIN_ORDER_NOTE} names {note.implementation}, not study:min-orders")
        cfg = load_config(config)
        runs = RunStore(data_dir)
        bars = ParquetStore(data_dir)

        def once(run_id: str, cash: Decimal) -> tuple[Any, Decimal]:
            meta = runs.load(run_id).meta
            used = cash or Decimal(meta["initial_cash"])
            request = RunRequest(
                strategy=meta["strategy"], symbol=meta["symbol"],
                interval=Interval(meta["interval"]), start=Month.parse(meta["start"]),
                end=Month.parse(meta["end"]), initial_cash=used,
                params={k: int(v) for k, v in (meta.get("params") or {}).items()},
            )  # fmt: skip
            return execute(request, bars, cfg), used

        def side(m: Any) -> mo.Side:
            return mo.Side(float(m.sharpe), int(m.rejections), int(m.trades))

        def rerun(run_id: str, against: str, cash: Decimal) -> tuple[mo.Side, mo.Side, Decimal]:
            mine, used = once(run_id, cash)
            if against == mo.BTC_HELD:
                other = side(mine.benchmark_metrics)
            else:
                theirs, _ = once(against, used)
                other = side(theirs.metrics)
            return side(mine.metrics), other, used

        report = mo.format_result(mo.run(rerun))
    except (ConfigError, ValueError, OSError, KeyError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(report)


@app.command("ingest-okx")
def ingest_okx(
    end: Annotated[str, typer.Option(help="Last month to fetch, YYYY-MM.")],
    data_dir: DataDir = Path("data"),
) -> None:
    """OKX's daily candles (BTC, ETH, SOL spot and USDT swaps, from 2019-12) and its swap
    funding archive (from 2021-09), for the OKX cash-and-carry study (kestrel.data.okx).
    Public data, no keys; each instrument is rewritten and a revision reported."""
    from kestrel.data import okx
    from kestrel.studies import carry_okx

    last = Month.parse(end)
    stop = datetime(last.year + (last.month == 12), last.month % 12 + 1, 1, tzinfo=UTC)
    begin = datetime(2019, 12, 1, tzinfo=UTC)
    try:
        with okx.client() as http:
            for coin in carry_okx.COINS:
                for inst in (carry_okx.spot_inst(coin), carry_okx.swap_inst(coin)):
                    frame = okx.daily_candles(http, inst, begin, stop)
                    note = okx.save(data_dir, "candles", inst, frame)
                    first = str(frame["open_time"].min()) if frame.height else "none"
                    typer.echo(f"{inst}: {frame.height} days from {first}")
                    if note:
                        typer.echo(f"  {note}")
                fam = f"{coin}-USDT"
                fund = okx.funding(
                    http, fam, datetime(2021, 1, 1, tzinfo=UTC), stop - timedelta(days=1)
                )
                fund = fund.filter(pl.col("time") < stop)
                note = okx.save(data_dir, "funding", carry_okx.swap_inst(coin), fund)
                first = str(fund["time"].min()) if fund.height else "none"
                typer.echo(f"{fam} funding: {fund.height} settlements from {first}")
                if note:
                    typer.echo(f"  {note}")
    except (httpx.HTTPError, ValueError) as e:
        typer.echo(f"OKX ingest failed: {e}", err=True)
        raise typer.Exit(code=1) from None


def _okx_legs(data_dir: Path, cfg: Any, until: datetime) -> dict[str, Any]:
    """The OKX cash-and-carry study's inputs for every coin, with nothing from ``until`` on:
    OKX's candles and funding, Binance's funding (the fill) and kestrel's spread bands."""
    from kestrel.data import okx
    from kestrel.data.panel import load_panel
    from kestrel.studies import carry_okx as co
    from kestrel.studies import shorting
    from kestrel.studies.cross_section import perp_funding

    last = until - timedelta(days=1)
    symbols = [f"{c}USDT" for c in co.COINS]
    panel = load_panel(
        ParquetStore(data_dir), symbols, Interval.D1, Month(2019, 9), Month(last.year, last.month)
    ).filter(pl.col("open_time") < until)
    tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
    binance = {}
    for sym in symbols:
        f = perp_funding(str(data_dir), sym)
        if f is None:
            raise ValueError(f"no stored Binance funding for {sym}")
        binance[sym] = f.filter(pl.col("time") < until).sort("time")
    g = shorting.grid(panel, dict(binance), tiers)
    legs = {}
    for coin, sym in zip(co.COINS, symbols, strict=True):
        j = g.symbols.index(sym)
        band = {d: float(g.band[i, j]) for i, d in enumerate(g.days) if np.isfinite(g.band[i, j])}
        frames = [
            okx.load(data_dir, "candles", co.spot_inst(coin)),
            okx.load(data_dir, "candles", co.swap_inst(coin)),
            okx.load(data_dir, "funding", co.swap_inst(coin)),
        ]
        if any(f is None for f in frames):
            raise ValueError(f"no stored OKX data for {coin}: run kestrel ingest-okx first")
        spot, swap, fund = (f.filter(pl.col(f.columns[0]) < until) for f in frames if f is not None)
        legs[coin] = co.Leg(spot, swap, fund, binance[sym], band)
    return legs


HOLDOUT_END = datetime(2026, 11, 1, tzinfo=UTC)
"""The end of the holdout year that note cash-and-carry-on-okx-s-retail-perps scores."""


def _carry_okx_holdout(research_dir: Path, data_dir: Path, config: Path) -> None:
    """Part 2 of note cash-and-carry-on-okx-s-retail-perps: the holdout year, once. Part 1 is
    re-run first (deterministic) to confirm it passed and to take its drawdown. Not a trial;
    recorded once in data/holdout/."""
    import json as _json

    from kestrel.studies import carry_okx as co

    store = ResearchStore(research_dir)
    target = Path(data_dir) / "holdout" / f"{co.NOTE}.json"
    try:
        _, note = store.require_testable(co.NOTE)
        if note.implementation != co.IMPLEMENTATION:
            raise ValueError(f"{co.NOTE} names {note.implementation}, not {co.IMPLEMENTATION}")
        if target.exists():
            raise ValueError(f"{co.NOTE} has already used the holdout; it is used once")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        part1 = co.simulate(
            _okx_legs(data_dir, cfg, holdout), datetime(2020, 1, 1, tzinfo=UTC), holdout
        )
        part1.tests = co.part1_tests(part1)
        if not part1.passes:
            raise ValueError("Part 1 doesn't pass, so the note allows no holdout read")
        legs = _okx_legs(data_dir, cfg, HOLDOUT_END)
        for coin, leg in legs.items():
            for name, frame, col in (
                ("spot", leg.spot, "open_time"),
                ("swap", leg.swap, "open_time"),
            ):
                if frame.is_empty() or frame[col].max() < HOLDOUT_END - timedelta(days=1):
                    raise ValueError(
                        f"OKX {coin} {name} candles stop before the holdout year ends: "
                        "run kestrel ingest-okx --end 2026-10"
                    )
        hours = {}
        for coin, leg in legs.items():
            merged = co.settlements(leg).filter(
                (pl.col("time") >= holdout) & (pl.col("time") < HOLDOUT_END)
            )
            hours[coin] = (merged.height, int(merged["okx"].sum()))
        typer.echo(f"HOLDOUT USED: {co.IMPLEMENTATION} on BTC, ETH, SOL (OKX) for {co.NOTE} "
                   f"v{note.version}")  # fmt: skip
        result = co.simulate(legs, holdout, HOLDOUT_END)
        result.tests = co.part2_tests(result, part1.max_drawdown)
        on_binance = co.simulate(legs, holdout, HOLDOUT_END, source="binance")
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    total = float(np.prod(1 + result.returns) - 1)
    days = (HOLDOUT_END - holdout).days
    text = "\n".join([
        co.format_result(f"Cash-and-carry on OKX's retail perps, Part 2: the holdout year "
                         f"(note {co.NOTE})", result, None),
        f"  The year: {total:+.1%} on equity (4% bar); Part 1's drawdown {part1.max_drawdown:.1%}, "
        f"so the limit is {2 * part1.max_drawdown:.1%}",
        "  Settlements in the year (all / OKX's own): "
        + ", ".join(f"{c} {n} / {k}" for c, (n, k) in hours.items())
        + f" (about {3 * days} expected each at 8-hourly)",
        f"  On Binance's funding (stored only to the holdout): {on_binance.annual:+.1%} a year",
        "",
        f"Part 2 verdict: {'PASS' if result.passes else 'FAIL'}",
    ])  # fmt: skip
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "research": co.NOTE, "version": note.version,
        "recorded_at": datetime.now(UTC).isoformat(), "start": holdout.isoformat(),
        "end": HOLDOUT_END.isoformat(), "total_return": total, "annual": result.annual,
        "max_drawdown": result.max_drawdown, "trades": result.trades,
        "margin_calls": result.margin_calls, "funding": result.funding, "basis": result.basis,
        "costs": result.costs, "okx_share": result.okx_share, "held_share": result.held_share,
        "weekly_returns": result.returns.tolist(), "tests": result.tests,
        "passes": result.passes, "part1_max_drawdown": part1.max_drawdown, "report": text,
    }  # fmt: skip
    target.write_text(_json.dumps(doc, indent=2, default=str))
    typer.echo(text)
    typer.echo(f"\nRecorded in {target} (once; not a trial).")


def _carry_okx(research_dir: Path, data_dir: Path, config: Path) -> None:
    """Part 1 of note cash-and-carry-on-okx-s-retail-perps: 2020-01 to the holdout."""
    from kestrel.studies import carry_okx as co
    from kestrel.studies import shorting
    from kestrel.validation.deflated import trial_set
    from kestrel.validation.log import Look, Study, ValidationLog

    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(co.NOTE)
        if note.implementation != co.IMPLEMENTATION:
            raise ValueError(f"{co.NOTE} names {note.implementation}, not {co.IMPLEMENTATION}")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        legs = _okx_legs(data_dir, cfg, holdout)
        start = datetime(2020, 1, 1, tzinfo=UTC)
        result = co.simulate(legs, start, holdout)
        result.tests = co.part1_tests(result)
        on_binance = co.simulate(legs, start, holdout, source="binance")
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    verdict = "PASS" if result.passes else "FAIL"
    text = (
        co.format_result(
            f"Cash-and-carry on OKX's retail perps, Part 1 (note {co.NOTE})", result, on_binance
        )
        + f"\n\nPart 1 verdict: {verdict}"
        + (" (Part 2, the holdout year, is allowed)" if result.passes else " (no holdout read)")
    )
    sharpe = co.sharpe_weekly(result.returns)
    log = ValidationLog(data_dir)
    log.save(
        Study(
            kind="short-study", strategy=co.IMPLEMENTATION, symbol="UNIVERSE", interval="1d",
            start=str(result.first), end=str(result.last), looks=[Look({}, sharpe)],
            verdict=verdict, detail={"note": co.NOTE, "hypothetical": True, "part": 1},
        )
    )  # fmt: skip
    trials = trial_set([*RunStore(data_dir).summaries(), *intraday_summaries(data_dir)],
                       log.studies())  # fmt: skip
    store.mark_backtested(s.slug, note.version)
    from kestrel.provenance import code_version

    version = code_version()
    commit = (
        None if version.commit is None else version.commit + ("-dirty" if version.dirty else "")
    )
    ends = [w + timedelta(days=7) for w in _mondays(result)]
    stable = np.full(result.weeks, (1 + shorting.STABLECOIN_YIELD) ** (1 / 52) - 1)
    outcome = shorting.Outcome(
        "cash-and-carry-okx", text, [("UNIVERSE", sharpe)], verdict, {"part": 1}, [result],
        {"Cash-and-carry on OKX": (ends, result.returns), "A 4% stablecoin yield": (ends, stable)},
    )  # fmt: skip
    saved = shorting.save(outcome, co.NOTE, data_dir, commit)
    typer.echo(text)
    typer.echo(f"\nLogged 1 trial; the main pool now has {trials.count}. Saved: {saved}")


def _mondays(r: Any) -> list[Any]:
    return [r.first + timedelta(days=7 * k) for k in range(r.weeks)]


NEW_PERPS = "new-perps.json"
"""In data/funding/: the perps ``ingest-new-perps`` found, each with its spot pair."""


@app.command("ingest-new-perps")
def ingest_new_perps(
    since: Annotated[str, typer.Option(help="First month a new perp may start, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month of funding to fetch, YYYY-MM.")],
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Find every USDT-M perp in Binance's archive (delisted ones too) whose funding files
    start in or after ``since``, on a coin outside the locked confirmation half with spot
    bars stored, and fetch its funding to ``end`` (for note
    the-perp-listing-short-on-the-holdout-year). Perps already stored are left alone."""
    from kestrel.data.universe import ArchiveListing
    from kestrel.studies import listing_revival as lr

    try:
        cfg = load_config(config)
        if cfg.split is None:
            raise ValueError("no exploration split: the confirmation half can't be excluded")
        first, last = Month.parse(since), Month.parse(end)
        spot = {s for s, i in ParquetStore(data_dir).datasets() if i == Interval.D1}
        found: dict[str, str] = {}
        with ArchiveListing() as listing:
            perps = lr.funding_symbols(listing)
            typer.echo(f"{len(perps)} USDT-M perps in the archive")
            for perp in perps:
                pair = lr.spot_of(perp, spot)
                if pair is None or pair in cfg.split.confirmation:
                    continue
                if funding.path(data_dir, perp).exists():
                    continue  # already stored, so not new
                months = lr.funding_months(listing, perp)
                if not months or str(months[0]) < str(first):
                    continue
                history = funding.fetch(perp, months[0], last)
                funding.save(history, data_dir)
                found[perp] = pair
                typer.echo(f"  {perp} ({pair}): funding from {history.frame['time'][0]:%Y-%m-%d}")
    except (httpx.HTTPError, ValueError, ConfigError) as e:
        typer.echo(f"couldn't list or fetch new perps: {e}", err=True)
        raise typer.Exit(code=1) from None
    target = Path(data_dir) / "funding" / NEW_PERPS
    target.write_text(json.dumps({"since": since, "end": end, "perps": found}, indent=2))
    typer.echo(f"{len(found)} new perps; listed in {target}")


def _perp_listing_2(research_dir: Path, data_dir: Path, config: Path) -> None:
    """Note the-perp-listing-short-on-the-holdout-year: the original events plus the holdout
    year's new perps, pooled, run once and recorded once (one trial)."""
    from kestrel.data.panel import load_panel
    from kestrel.studies import listing_revival as lr
    from kestrel.studies import shorting
    from kestrel.studies.cross_section import perp_funding
    from kestrel.studies.events import perp_listings
    from kestrel.validation.deflated import trial_set
    from kestrel.validation.log import Look, Study, ValidationLog

    store = ResearchStore(research_dir)
    target = Path(data_dir) / "holdout" / f"{lr.NOTE}.json"
    try:
        s, note = store.require_testable(lr.NOTE)
        if note.implementation != lr.IMPLEMENTATION:
            raise ValueError(f"{lr.NOTE} names {note.implementation}, not {lr.IMPLEMENTATION}")
        if target.exists():
            raise ValueError(f"{lr.NOTE} has already used the holdout; it is used once")
        cfg = load_config(config)
        if cfg.split is None:
            raise ValueError("no exploration split")
        holdout = cfg.backtest.holdout_start
        listed = Path(data_dir) / "funding" / NEW_PERPS
        if not listed.exists():
            raise ValueError("no new perps listed: run kestrel ingest-new-perps first")
        new_perps: dict[str, str] = json.loads(listed.read_text())["perps"]
        btc = "BTCUSDT"
        old_coins = sorted(set(cfg.split.exploration) | {btc, "ETHUSDT", "SOLUSDT"})
        old_funding = {}
        for c in old_coins:
            f = perp_funding(str(data_dir), c)
            old_funding[c] = None if f is None else f.filter(pl.col("time") < holdout)
        new_funding = {pair: funding.load(data_dir, perp) for perp, pair in new_perps.items()}
        coins = sorted(set(old_coins) | set(new_funding))
        stored = {s for s, i in ParquetStore(data_dir).datasets() if i == Interval.D1}
        panel = load_panel(
            ParquetStore(data_dir), [c for c in coins if c in stored], Interval.D1,
            Month(2017, 8), Month(2026, 11),
        )  # fmt: skip
        tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
        all_funding = {**old_funding, **new_funding}
        typer.echo(f"HOLDOUT USED: {lr.IMPLEMENTATION} on {len(coins)} coins for {lr.NOTE} "
                   f"v{note.version}")  # fmt: skip
        g = shorting.grid(panel, all_funding, tiers)

        def first_of(f: pl.DataFrame | None) -> datetime | None:
            return None if f is None or f.height == 0 else cast(datetime, f["time"].min())

        old = [(e.coin, e.day) for e in perp_listings(
            g, {c: first_of(old_funding[c]) for c in old_coins}, holdout)]  # fmt: skip
        new = [
            (e.coin, e.day)
            for e in perp_listings(
                g,
                {c: first_of(f) for c, f in new_funding.items()},
                lr.YEAR_END + timedelta(days=30),
            )
            if lr.YEAR_START.date() <= e.day < lr.YEAR_END.date()
        ]
        fee = float(cfg.costs.taker_fee_bps) / 1e4
        revival, _ = lr.score(g, old, new, fee, shorting.market_returns(g, btc))
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    text = lr.format_revival(revival)
    log = ValidationLog(data_dir)
    p = revival.pooled
    log.save(
        Study(
            kind="short-study", strategy=lr.IMPLEMENTATION, symbol="UNIVERSE", interval="1d",
            start=str(p.first), end=str(p.last), looks=[Look({}, p.sharpe)],
            verdict=revival.verdict, detail={"note": lr.NOTE, "hypothetical": True},
        )
    )  # fmt: skip
    trials = trial_set([*RunStore(data_dir).summaries(), *intraday_summaries(data_dir)],
                       log.studies())  # fmt: skip
    store.mark_backtested(s.slug, note.version)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "research": lr.NOTE, "version": note.version,
        "recorded_at": datetime.now(UTC).isoformat(), "verdict": revival.verdict,
        "old_events": revival.old_events, "new_events": revival.new_events,
        "new_coins": [[c, str(d)] for c, d in revival.new_coins],
        "old_trades": revival.old_trades, "new_trades": revival.new_trades,
        "years": revival.years, "tests": revival.tests, "return": p.ret, "sharpe": p.sharpe,
        "max_drawdown": p.max_drawdown, "mean_trade": p.mean_trade, "p": p.p, "report": text,
    }  # fmt: skip
    target.write_text(json.dumps(doc, indent=2, default=str))
    typer.echo(text)
    typer.echo(f"\nLogged 1 trial; the main pool now has {trials.count}. Recorded in {target}.")


@app.command("doubt-study")
def doubt_study(
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Does a network ensemble's doubt flag trend-vol-target's bad weeks
    (kestrel.studies.ensemble_doubt), run once from its frozen note, before the holdout. A
    study, not a trial."""
    from kestrel.strategies.trend import TrendVolTarget
    from kestrel.studies import ensemble_doubt as ed

    slug, implementation = "does-a-network-ensemble-s-doubt-flag-trend-vol", "study:ensemble-doubt"
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        holdout = load_config(config).backtest.holdout_start
        bars = ParquetStore(data_dir)
        per_coin: dict[str, list[Any]] = {}
        first: dict[str, Any] = {}
        for sym in ed.COINS:
            daily = bars.read(sym, Interval.D1, None, holdout).sort("open_time")
            if daily.is_empty():
                raise ValueError(f"no stored {sym} 1d bars")
            weights = TrendVolTarget(sym).target_weights(daily)
            days = {
                t.date(): ed.Day(t.date(), float(o), float(c))
                for t, o, c in zip(daily["open_time"], daily["open"], daily["close"], strict=True)
            }
            holds = {
                t.date(): (w is not None and w > 0)
                for t, w in zip(daily["open_time"], weights, strict=True)
            }
            per_coin[sym] = ed.forecasts(sym, days, holds)
            first[sym] = per_coin[sym][0].day if per_coin[sym] else None
        result = ed.study(per_coin)
        report = ed.format_result(result, first)
        saved = ed.save(result, slug, report, data_dir, _commit())
    except (ConfigError, ValueError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(report)
    typer.echo(f"\nSaved: {saved}")


@app.command("direction-study")
def direction_study(
    name: Annotated[
        str, typer.Argument(help="absorbed-buying, negative-funding or beta-continuation.")
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """A direction study from the 2026-12-03 deep research (kestrel.studies.direction), run
    once from its frozen note, before the holdout. A study, not a trial."""
    from kestrel.data import funding as fund
    from kestrel.studies import crowded_shorts as cs
    from kestrel.studies import direction as dr

    notes = {
        "absorbed-buying": (
            "does-absorbed-taker-buying-lead-the-next-week",
            "study:absorbed-buying",
        ),
        "negative-funding": (
            "does-market-wide-negative-funding-mark-a-bottom",
            "study:market-negative-funding",
        ),
        "beta-continuation": (
            "do-higher-beta-coins-trend-more-after-volatility",
            "study:beta-continuation",
        ),
    }
    if name not in notes:
        typer.echo(f"no direction study {name!r}; one of {', '.join(notes)}", err=True)
        raise typer.Exit(code=1)
    slug, implementation = notes[name]
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(slug)
        if note.implementation != implementation:
            raise ValueError(f"{slug} names {note.implementation}, not {implementation}")
        cfg = load_config(config)
        holdout = cfg.backtest.holdout_start
        bars = ParquetStore(data_dir)
        if name == "absorbed-buying":
            from kestrel.studies.tag_short import band

            tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
            fee = float(cfg.costs.taker_fee_bps) / 1e4

            def trip(volume: float | None) -> float:
                return 2 * (fee + band(volume, tiers))

            markets = {}
            coins = ("BTCUSDT", "ETHUSDT", *(dr.V2_COINS if note.version >= 2 else ()))
            for sym in coins:
                daily = bars.read(sym, Interval.D1, None, holdout)
                if daily.is_empty():
                    raise ValueError(f"no stored {sym} 1d bars")
                fixed = sym in ("BTCUSDT", "ETHUSDT")
                markets[sym] = dr.weeks(daily, sym, None if fixed else trip)
            report = dr.format_absorbed(dr.absorbed(markets))
        elif name == "negative-funding":
            last = (holdout - timedelta(days=8)).date()

            def for_market(sym: str) -> Any:
                rates = fund.load(data_dir, sym).filter(pl.col("time") < holdout)
                daily_funding = cs.daily_funding(
                    list(zip(rates["time"], rates["interval_hours"], rates["rate"], strict=True))
                )
                daily = bars.read(sym, Interval.D1, None, holdout)
                return dr.negative_funding(dr.funding_days(daily_funding, daily), last)

            btc = for_market("BTCUSDT")
            eth = for_market("ETHUSDT")
            extra = [
                f"    ETHUSDT the same way: {len(eth.events)} events, next day "
                f"{dr._pct(eth.next1)}, excess {dr._pct(eth.excess1)}, 7-day excess "
                f"{dr._pct(eth.excess7)}: {eth.verdict}"
            ]
            report = dr.format_funding(btc, "BTCUSDT", extra)
        else:
            report = _beta_continuation(data_dir, holdout)
    except (ConfigError, ValueError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(report)


def _beta_continuation(data_dir: Path, holdout: datetime) -> str:
    """The note's 15 coins decide; ETH and SOL (seen) and BTC are reported beside them."""
    from statistics import fmean

    from kestrel.data.features import REGIME_VOLATILE_4H, attach_regime_volatile
    from kestrel.studies import beta_continuation as bc
    from kestrel.studies import volatile_vwap as vv

    store = ParquetStore(data_dir)

    def closes(sym: str) -> dict[date, float]:
        bars = store.read(sym, Interval.D1, None, holdout).sort("open_time")
        return {t.date(): float(c) for t, c in zip(bars["open_time"], bars["close"], strict=True)}

    btc = closes("BTCUSDT")

    def rows(sym: str) -> list[Any]:
        bars = store.read(sym, Interval.D1, None, holdout).sort("open_time")
        if bars.is_empty():
            raise ValueError(f"no stored {sym} 1d bars")
        bars = attach_regime_volatile(bars, sym, Interval.D1, data_dir, "4h")
        if REGIME_VOLATILE_4H not in bars.columns:
            raise ValueError(f"no 4h regime fit for {sym}")
        hourly = store.read(sym, Interval.H1, None, holdout)
        if hourly.is_empty():
            raise ValueError(f"no stored {sym} 1h bars; ingest them first")
        return vv.days(bars, vv.daily_vwap(hourly), sym)

    def coin_events(sym: str, **kw: Any) -> list[Any]:
        c = closes(sym)
        return bc.events(rows(sym), c, btc, bc.betas(c, btc), **kw)

    found = [e for sym in bc.COINS for e in coin_events(sym)]
    result = bc.run(found)
    extra: list[str] = []
    for sym in bc.COINS:
        mine = [e for e in found if e.market == sym]
        if mine:
            extra.append(
                f"    {sym}: {len(mine)} events, beta {fmean(e.beta for e in mine):.2f}, "
                f"abnormal {bc._pct(fmean(e.abnormal for e in mine))}, raw "
                f"{bc._pct(fmean(e.raw for e in mine))}"
            )
        else:
            extra.append(f"    {sym}: no events")
    for sym in (*bc.SEEN, "BTCUSDT"):
        seen = bc.run(coin_events(sym))
        extra.append(
            f"    {sym} (seen): {len(seen.events)} events, abnormal {bc._pct(seen.abnormal)}, "
            f"raw {bc._pct(seen.raw)}"
        )
    no_macd = bc.run([e for sym in bc.COINS for e in coin_events(sym, need_macd=False)])
    calm = bc.run([e for sym in bc.COINS for e in coin_events(sym, warning=False)])
    extra.append(
        f"    Without the MACD condition: {no_macd.dates} dates, abnormal "
        f"{bc._pct(no_macd.abnormal)}, raw {bc._pct(no_macd.raw)}"
    )
    extra.append(
        f"    Same signal on non-warning days: {calm.dates} dates, abnormal "
        f"{bc._pct(calm.abnormal)}, raw {bc._pct(calm.raw)}"
    )
    return bc.format_result(result, len(bc.COINS), extra)


@app.command("ingest-attention")
def ingest_attention(symbols: list[str], data_dir: DataDir = Path("data")) -> None:
    """Daily Wikipedia pageviews of each market's article (attention), from 2015-07."""
    failed = False
    with httpx.Client(timeout=60) as http:
        for symbol in symbols:
            try:
                saved = attention.ingest(symbol, http, data_dir)
            except (ValueError, httpx.HTTPError) as e:
                typer.echo(f"{symbol.upper()}: {e}", err=True)
                failed = True
                continue
            frame = attention.load(data_dir, symbol)
            missing = attention.gaps(frame)
            last = str(frame["date"].max())
            typer.echo(
                f"{symbol.upper()}: {frame.height} days to {last} -> {saved}"
                + (f"; {len(missing)} days missing (reported, not filled)" if missing else "")
            )
    if failed:
        raise typer.Exit(code=1)


NEWS_GAP = 60.0
"""Seconds between markets in a gentle (scheduled) news run."""


@app.command("ingest-news")
def ingest_news(
    symbols: list[str],
    max_months: Annotated[
        int | None, typer.Option(min=1, help="At most this many months per market per run.")
    ] = None,
    data_dir: DataDir = Path("data"),
) -> None:
    """Daily news tone for each market from GDELT, from 2017. Slow on purpose: GDELT allows
    about one request every few seconds, so a full history takes a while. Each month is
    saved as it arrives; run it again to continue an interrupted fetch. With --max-months
    (an hourly schedule) it is gentle: the market furthest behind goes first, each gets one
    try per month asked for, plus one retry 30 seconds after a refusal, a minute apart, and
    a refusal or a dropped connection waits for the next run instead of failing it. Within a
    run, months are 10 seconds apart: half GDELT's stated limit at most."""
    failed = False
    gentle = max_months is not None
    order = news.furthest_behind(symbols, data_dir) if gentle else symbols
    with httpx.Client(timeout=120) as http:
        for k, symbol in enumerate(order):
            if gentle and k:
                time.sleep(NEWS_GAP)
            try:
                frame = news.ingest(
                    symbol, http, data_dir, limit=max_months,
                    on_month=lambda m: typer.echo(f"  {m:%Y-%m}"),
                    backoff=news.GENTLE_BACKOFF if gentle else news.BACKOFF,
                )  # fmt: skip
            except (news.NewsRefusedError, httpx.TransportError) as e:
                if not gentle:
                    typer.echo(f"{symbol.upper()}: {e}", err=True)
                    failed = True
                    continue
                reason = (
                    "refused (rate limit)" if isinstance(e, news.NewsRefusedError) else "dropped"
                )
                typer.echo(f"{symbol.upper()}: GDELT {reason}; the next run tries again")
                continue
            except (ValueError, httpx.HTTPError) as e:
                typer.echo(f"{symbol.upper()}: {e}", err=True)
                failed = True
                continue
            typer.echo(f"{symbol.upper()}: {frame.height} days of news tone")
    if failed:
        raise typer.Exit(code=1)


@app.command("ingest-stablecoins")
def ingest_stablecoins(data_dir: DataDir = Path("data")) -> None:
    """Download the daily USD-pegged stablecoin supply from DefiLlama (from 2017-11)."""
    try:
        with httpx.Client(timeout=60) as http:
            frame = stablecoins.fetch(http)
    except (httpx.HTTPError, stablecoins.StablecoinError) as e:
        typer.echo(f"stablecoins: {e}", err=True)
        raise typer.Exit(code=1) from None
    stablecoins.save(frame, data_dir)
    missing = stablecoins.gaps(frame)
    first, last = frame["date"].to_list()[0], frame["date"].to_list()[-1]
    typer.echo(
        f"{frame.height} days of stablecoin supply, {first} to {last}"
        + (f"; {len(missing)} missing days (not filled)" if missing else "")
    )


@app.command("ingest-coinmetrics")
def ingest_coinmetrics(
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Download daily active addresses and market cap from Coin Metrics' free API for the
    active-addresses study's ten coins, 2018-01 to the day before the holdout."""
    from kestrel.data import coinmetrics
    from kestrel.studies import active_addresses as aa

    try:
        cfg = load_config(config)
        end = cfg.backtest.holdout_start.date() - timedelta(days=1)
        with httpx.Client(timeout=60) as http:
            frame = coinmetrics.fetch(http, aa.COINS, date(2018, 1, 1), end)
    except (ConfigError, httpx.HTTPError, coinmetrics.CoinMetricsError) as e:
        typer.echo(f"coinmetrics: {e}", err=True)
        raise typer.Exit(code=1) from None
    coinmetrics.save(frame, data_dir)
    for asset, missing in sorted(coinmetrics.gaps(frame).items()):
        part = frame.filter(pl.col("asset") == asset)
        first, last = part["date"].min(), part["date"].max()
        typer.echo(f"{asset}: {part.height} days, {first!s} to {last!s}"
                   + (f"; {missing} missing (not filled)" if missing else ""))  # fmt: skip


@app.command("ingest-oecd-revisions")
def ingest_oecd_revisions(
    data_dir: DataDir = Path("data"),
    first: Annotated[str, typer.Option(help="First edition, YYYYMM.")] = "200512",
    last: Annotated[str, typer.Option(help="Last edition, YYYYMM.")] = "202210",
    revised: Annotated[
        str, typer.Option(help="A later edition, for the revised-data comparison.")
    ] = "202611",
    cpi_6y: Annotated[
        bool,
        typer.Option(
            "--cpi-6y",
            help="CPI only, six years of history per edition (from 200704), into its own "
            "file: for the FX value study.",
        ),
    ] = False,
) -> None:
    """Download the OECD's macro data as first published (CPI, industrial production,
    unemployment) for the 8 forex economies: one edition a month, each with its three years
    of history, nothing dated after 2022. For the economic-momentum study. About 10 minutes.
    With --cpi-6y, CPI alone with six years per edition, and the revised edition with its
    history back to 2001, for the FX value study."""
    from kestrel.data import oecd_revisions as oecd

    if cpi_6y and first == "200512":
        first = "200704"  # the FX value study's first edition (decision 2007-05)
    wanted = [*oecd.editions(first, last)] + ([] if cpi_6y else [revised])
    measures = ("CP",) if cpi_6y else oecd.MEASURES
    years = 6 if cpi_6y else oecd.YEARS_BEFORE

    def progress(edition: str, done: int) -> None:
        if done % 24 == 0 or done == len(wanted):
            typer.echo(f"  {done}/{len(wanted)} editions (at {edition})")

    try:
        with httpx.Client(timeout=180) as http:
            frame, empty = oecd.fetch(http, wanted, progress=progress, measures=measures,
                                      years_before=years)  # fmt: skip
            if cpi_6y:  # the revised edition needs the whole history the study reads
                later, none = oecd.fetch(http, [revised], measures=measures,
                                         years_before=int(revised[:4]) - 2001)  # fmt: skip
                frame, empty = pl.concat([frame, later]), empty + none
    except (httpx.HTTPError, oecd.RevisionsError) as e:
        typer.echo(f"oecd: {e}", err=True)
        raise typer.Exit(code=1) from None
    saved = oecd.save(frame, data_dir, oecd.CPI_6Y if cpi_6y else "oecd-revisions")
    typer.echo(f"{frame.height} observations in {frame['edition'].n_unique()} editions: {saved}")
    if empty:
        typer.echo("Editions with no rows (not filled): " + ", ".join(empty))


@app.command("ingest-delistings")
def ingest_delistings(data_dir: DataDir = Path("data")) -> None:
    """Binance's spot delisting announcements (from 2022-02): when each coin's delisting was
    announced and when its trading stopped. Announcements only, no prices. Articles that
    can't be read are reported, never guessed."""
    try:
        with httpx.Client(timeout=60) as http:
            frame, problems = delistings.ingest(http, data_dir)
    except (httpx.HTTPError, delistings.DelistingError) as e:
        typer.echo(f"delistings: {e}", err=True)
        raise typer.Exit(code=1) from None
    announcements = frame["article"].n_unique()
    amended = frame.filter(pl.col("amended_by").is_not_null()).height
    first, last = frame["announced_at"].min(), frame["announced_at"].max()
    assert isinstance(first, datetime)
    assert isinstance(last, datetime)
    typer.echo(
        f"{frame.height} coins in {announcements} announcements, {first:%Y-%m-%d} to "
        f"{last:%Y-%m-%d}" + (f"; {amended} removal dates amended" if amended else "")
    )
    for problem in problems:
        typer.echo(f"  problem: {problem}")


@app.command("ingest-oi")
def ingest_oi(
    perp: Annotated[
        list[str] | None, typer.Option(help="One perp (repeatable); default the study's coins.")
    ] = None,
    workers: Annotated[int, typer.Option(help="Downloads at once (be polite).")] = 4,
    list_only: Annotated[bool, typer.Option(help="Show the coins and stop.")] = False,
    study: Annotated[
        str,
        typer.Option(
            help="Whose coins: oi-flush (perps listed by 2021-12-01) or oi-flush-market "
            "(listed after that, by 2024-10-31)."
        ),
    ] = "oi-flush",
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """USDT-M perp open interest from Binance's public archive (kestrel.data.open_interest),
    before the holdout. Resumes: days already stored aren't fetched again. The default
    coins are the forced-selling study's (perps listed by 2021-06-30 with a stored spot
    pair, outside the locked half)."""
    from kestrel.data import open_interest as oi

    try:
        cfg = load_config(config)
        last = (cfg.backtest.holdout_start - timedelta(days=1)).date()
        with oi.client() as http:
            if perp:
                chosen = {p.upper(): oi.spot_symbol(p.upper()) for p in perp}
            else:
                spot = {s for s, iv in ParquetStore(data_dir).datasets() if iv is Interval.D1}
                locked = set(cfg.split.confirmation) if cfg.split else set()
                if study == "oi-flush":
                    chosen, left = oi.universe(http, spot, locked)
                elif study == "oi-flush-market":
                    chosen, left = oi.universe(
                        http, spot, locked, oi.MARKET_LISTED_BY, listed_after=oi.LISTED_BY
                    )
                else:
                    raise ValueError("--study is oi-flush or oi-flush-market")
                typer.echo(f"{len(chosen)} perps in the study; {len(left)} left out")
                for why in left:
                    typer.echo(f"  left out: {why}")
            if list_only:
                for p, c in chosen.items():
                    typer.echo(f"  {p} -> {c}")
                return
            for i, p in enumerate(chosen, start=1):
                got = oi.ingest(p, http, data_dir, last, workers=workers)
                failed = f", {len(got.failed)} failed" if got.failed else ""
                typer.echo(
                    f"[{i}/{len(chosen)}] {p}: {got.added} days added, {got.stored} stored{failed}"
                )
    except (ConfigError, ValueError, httpx.HTTPError) as e:
        typer.echo(f"open interest: {e}", err=True)
        raise typer.Exit(code=1) from None


@app.command("ingest-unlocks")
def ingest_unlocks(data_dir: DataDir = Path("data")) -> None:
    """Token unlock schedules from DefiLlama's public dataset files, and CoinGecko's coin
    list (ids to tickers). Schedules only, no prices. Files that can't be read are
    reported, never guessed. Takes a few minutes (one file per protocol)."""
    from kestrel.data import unlocks

    def progress(k: int, n: int) -> None:
        if k % 50 == 0 or k == n:
            typer.echo(f"  {k}/{n} protocols")

    try:
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            schedules, coins, problems = unlocks.ingest(http, data_dir, progress=progress)
    except httpx.HTTPError as e:
        typer.echo(f"unlocks: {e}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"{schedules['protocol'].n_unique()} protocols with a schedule, "
        f"{coins.height} CoinGecko coins; {len(problems)} problems"
    )
    for problem in problems[:20]:
        typer.echo(f"  problem: {problem}")


@app.command("signal-study")
def signal_study(
    signal: Annotated[str, typer.Argument(help=f"One of: {', '.join(SIGNALS)}.")],
    symbols: list[str],
    research: Annotated[
        str | None,
        typer.Option(help="The frozen note that pre-registers this run (marked as run)."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Do the weeks after a signal beat the weeks without it? A raw-effect study on Sunday
    closes, daily bars, never the holdout."""
    store = ResearchStore(research_dir)
    try:
        if research is not None:
            s, note = store.require_testable(research)
            if note.implementation != f"study:{signal}":
                raise ValueError(f"{research} names {note.implementation}, not study:{signal}")
        cfg = load_config(config)
        markets: dict[str, tuple[pl.DataFrame, list[bool | None]]] = {}
        unadjusted: dict[str, tuple[pl.DataFrame, list[bool | None]]] = {}
        for symbol in symbols:
            bars = ParquetStore(data_dir).read(
                symbol, Interval.D1, None, cfg.backtest.holdout_start
            )
            if bars.is_empty():
                raise ValueError(f"no stored {symbol.upper()} 1d bars; ingest them first")
            if signal == "attention":
                flags = attention_flags(bars, attention.load(data_dir, symbol))
            elif signal == "news-tone":
                tone = news.load(data_dir, symbol)
                last = (cfg.backtest.holdout_start - timedelta(days=1)).date()
                news.require_through(tone, symbol, last)
                flags = news_flags(bars, tone)
            elif signal == "extreme-fear":
                bars = attach_features(bars, ("fear_greed",), symbol, Interval.D1, data_dir)
                flags = fear_flags(bars)
            elif signal == "stablecoins":
                flags = stablecoin_flags(bars, stablecoins.load(data_dir))
            elif signal == "coinbase-premium":
                coin = f"coinbase:{_coin(symbol)}-USD"
                cb, usdt = (
                    external.load(data_dir, coin),
                    external.load(data_dir, "coinbase:USDT-USD"),
                )
                times = bars["open_time"].to_list()
                flags = above_normal(times, coinbase_premium(bars, cb, usdt))
                # Beside it, deciding nothing (the note): from 2018-01 with USDT as a dollar.
                plain = above_normal(times, coinbase_premium(bars, cb, None))
                unadjusted[symbol.upper()] = (bars, _since(times, plain, date(2018, 1, 1)))
            elif signal == "variance-premium":
                dvol = external.load(data_dir, f"dvol:{_coin(symbol)}")
                flags = above_normal(bars["open_time"].to_list(), variance_premium(bars, dvol))
            elif signal == "net-liquidity":
                weekly = net_liquidity(
                    external.load(data_dir, "fred:WALCL"),
                    external.load(data_dir, "fred:WTREGEN"),
                    external.load(data_dir, "fred:RRPONTSYD"),
                )
                times = bars["open_time"].to_list()
                flags = _since(times, liquidity_flags(times, weekly), date(2018, 1, 1))
            else:
                raise ValueError(f"unknown signal {signal!r}; one of {', '.join(SIGNALS)}")
            markets[symbol.upper()] = (bars, flags)
        c = cfg.costs
        hurdle = math.log1p(float(2 * (c.taker_fee_bps + c.half_spread_bps)) / 1e4)
        result = run_signal_study(signal, markets, hurdle=hurdle)
        beside = run_signal_study(signal, unadjusted, hurdle=hurdle) if unadjusted else None
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    report = format_signal_study(result)
    if beside is not None:
        report += "\n\nBeside it, deciding nothing: from 2018-01, USDT taken as a dollar\n\n"
        report += format_signal_study(beside)
    if research is not None:
        store.mark_backtested(s.slug, note.version)
        save_signal_study(result, s.slug, report, data_dir, _commit(), beside)
    typer.echo(report)


@app.command("signal-examples")
def signal_examples(
    signal: Annotated[str, typer.Argument(help="news-tone (the only one so far).")],
    symbols: list[str],
    seed: Annotated[int, typer.Option(help="Which Sundays are drawn.")] = 0,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Worked examples of a signal study's rule, to check against its note before the run:
    a random on, off and unknown Sunday per coin, with every input the decision used.
    Decisions only: no outcome is computed or shown, so this is not a look."""
    try:
        if signal != "news-tone":
            raise ValueError(f"no worked examples for {signal!r} yet; news-tone only")
        cfg = load_config(config)
        blocks = []
        for symbol in symbols:
            bars = ParquetStore(data_dir).read(
                symbol, Interval.D1, None, cfg.backtest.holdout_start
            )
            if bars.is_empty():
                raise ValueError(f"no stored {symbol.upper()} 1d bars; ingest them first")
            tone = news.load(data_dir, symbol)
            for w, rose in news_examples(bars, tone, seed):
                blocks.append(format_news_example(symbol.upper(), w, rose))
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo("\n\n".join(blocks))


@app.command("strategy-examples")
def strategy_examples(
    strategy: Annotated[str, typer.Argument(help="Strategy key (a one-coin weight strategy).")],
    symbol: Annotated[str, typer.Argument(help="An exploration-half coin.")],
    interval: Annotated[Interval, typer.Option(help="Bar size.")] = Interval.D1,
    param: Annotated[
        list[str] | None, typer.Option(help="A setting as name=value (repeatable).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Which entries and exits are drawn.")] = 0,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Worked examples of a strategy's rule, to check against its note before the first run:
    random entries and exits on an exploration-half coin, with the weight chosen and the
    tests behind it (kestrel.strategies.examples). Not a backtest: nothing is scored."""
    from kestrel.strategies.examples import examples, format_example, require_exploration

    try:
        cfg = load_config(config)
        require_exploration(symbol, cfg.split)
        made = make_strategy(strategy, symbol, _parse_params(param or []))
        if isinstance(made, BracketStrategy) or spec_for(strategy).universe:
            raise ValueError("worked examples are for one-coin weight strategies")
        bars = ParquetStore(data_dir).read(symbol, interval, None, cfg.backtest.holdout_start)
        if bars.is_empty():
            raise ValueError(f"no stored {symbol.upper()} {interval.value} bars")
        bars = attach_features(bars, spec_for(strategy).features, symbol, interval, data_dir)
        found = examples(made, bars, seed=seed)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    if not found:
        typer.echo(f"{strategy} never enters or exits on {symbol.upper()} before the holdout")
        return
    typer.echo("\n\n".join(format_example(symbol.upper(), e) for e in found))


def _oi_days(
    cfg: Config, data_dir: Path, holdout: datetime, after: date | None, by: date
) -> tuple[dict[str, Any], int, dict[tuple[str, date], bool], set[date]]:
    """Scored coin-days for the stored perps whose open interest starts after ``after``
    (if given) and by ``by``; missing open-interest days; whether trend-vol-target was in
    cash on each coin-day; and the days BTC's spot close fell."""
    from kestrel.backtest.spread import with_half_spread
    from kestrel.data import open_interest as oi
    from kestrel.strategies.trend import TrendVolTarget
    from kestrel.studies import oi_flush

    root = Path(data_dir) / "open_interest"
    perps = []
    for path in sorted(root.glob("*.parquet")) if root.is_dir() else []:
        first = cast(date | None, oi.load(data_dir, path.stem)["file_date"].min())
        if first is not None and (after is None or first > after) and first <= by:
            perps.append(path.stem)
    if not perps:
        raise ValueError("no open interest stored for this study; run kestrel ingest-oi first")
    locked = set(cfg.split.confirmation) if cfg.split else set()
    tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
    fee = float(cfg.costs.taker_fee_bps) / 1e4
    store = ParquetStore(data_dir)
    days_by_coin: dict[str, Any] = {}
    trend_cash: dict[tuple[str, date], bool] = {}
    missing = 0
    for perp in perps:
        coin = oi.spot_symbol(perp)
        if coin in locked:
            raise ValueError(f"{coin} is in the locked half; the study never reads it")
        bars = store.read(coin, Interval.D1, None, holdout).sort("open_time")
        if bars.height < 2:
            continue
        if coin.upper() in cfg.instruments:
            spreads = [float(cfg.costs.half_spread_bps) / 1e4] * bars.height
        else:
            banded = with_half_spread(
                bars.select("quote_volume").with_columns(_c=pl.lit(0)),
                cfg.universe.volume_window_days, tiers, ["_c"],
            )  # fmt: skip
            spreads = [float(h) for h in banded["half_spread"]]
        found, gone = oi_flush.coin_days(
            coin, bars, oi.closes(oi.load(data_dir, perp)), fee, holdout, spreads
        )
        days_by_coin[coin], missing = found, missing + gone
        weights = TrendVolTarget(coin).target_weights(bars).to_list()
        for t, w in zip(bars["open_time"].to_list(), weights, strict=True):
            trend_cash[(coin, t.date())] = not (w or 0) > 0
    btc = store.read("BTCUSDT", Interval.D1, None, holdout).sort("open_time")
    closes = btc["close"].to_list()
    market_down = {
        t.date()
        for i, t in enumerate(btc["open_time"].to_list())
        if i and closes[i] < closes[i - 1]
    }
    return days_by_coin, missing, trend_cash, market_down


def _oi_flush(cfg: Config, data_dir: Path, holdout: datetime) -> tuple[Any, str]:
    """The forced-selling study (note v2): stored perps whose open interest starts by
    2021-12-01, outside the locked half; BTC, ETH, SOL apart. Perps stored for a later
    study (listed after that) are never read here."""
    from kestrel.data import open_interest as oi
    from kestrel.studies import oi_flush

    days_by_coin, missing, trend_cash, market_down = _oi_days(
        cfg, data_dir, holdout, None, oi.LISTED_BY
    )
    result = oi_flush.run_oi_flush(days_by_coin, missing)
    return result, oi_flush.format_oi_flush(result, len(days_by_coin), market_down, trend_cash)


def _crowded_shorts(cfg: Config, data_dir: Path, holdout: datetime) -> tuple[Any, str]:
    """The crowded-shorts study (note do-crowded-shorts-predict-squeezes): every stored perp
    with both open interest and funding, outside the locked half, read before the holdout."""
    from kestrel.backtest.spread import with_half_spread
    from kestrel.data import funding as fund
    from kestrel.data import open_interest as oi
    from kestrel.strategies.trend import TrendVolTarget
    from kestrel.strategy import Strategy
    from kestrel.studies import crowded_shorts as cs
    from kestrel.studies import tag_short
    from kestrel.studies.delisting_short import PERP_VENUE

    root = Path(data_dir) / "open_interest"
    perps = [p.stem for p in sorted(root.glob("*.parquet")) if fund.path(data_dir, p.stem).exists()]
    if not perps:
        raise ValueError(
            "no perp with both open interest and funding stored; run kestrel ingest-oi"
        )
    locked = set(cfg.split.confirmation) if cfg.split else set()
    tiers = [(float(v), float(b) / 1e4) for v, b in cfg.universe.spread_tiers]
    fee = float(cfg.costs.taker_fee_bps) / 1e4
    store = ParquetStore(data_dir)
    perp_store = ParquetStore(data_dir, venue=PERP_VENUE)
    regime = "btc-regime-trend"
    days_by_coin: dict[str, list[cs.CoinDay]] = {}
    in_market: dict[str, dict[tuple[str, date], bool]] = {"trend-vol-target": {}, regime: {}}
    perp_volume: dict[tuple[str, date], float] = {}
    unscorable = 0
    for perp in perps:
        coin = oi.spot_symbol(perp)
        if coin in locked:
            raise ValueError(f"{coin} is in the locked half; the study never reads it")
        frame = store.read(coin, Interval.D1, None, holdout).sort("open_time")
        if frame.height < 2:
            continue
        if coin.upper() in cfg.instruments:
            spreads = [float(cfg.costs.half_spread_bps) / 1e4] * frame.height
        else:
            banded = with_half_spread(
                frame.select("quote_volume").with_columns(_c=pl.lit(0)),
                cfg.universe.volume_window_days, tiers, ["_c"],
            )  # fmt: skip
            spreads = [float(h) for h in banded["half_spread"]]
        bars = [
            cs.Bar(t, float(o), float(h), float(c), float(v), half, float(lo))
            for t, o, h, c, v, half, lo in zip(
                frame["open_time"],
                frame["open"],
                frame["high"],
                frame["close"],
                frame["quote_volume"],
                spreads,
                frame["low"],
                strict=True,
            )
        ]
        rates = fund.load(data_dir, perp).filter(pl.col("time") < holdout)
        funding = cs.daily_funding(
            list(zip(rates["time"], rates["interval_hours"], rates["rate"], strict=True))
        )
        closes = oi.closes(oi.load(data_dir, perp)).filter(pl.col("date") < holdout.date())
        oi_by_day = dict(zip(closes["date"], closes["open_interest"], strict=True))
        found, gone = cs.coin_days(coin, bars, funding, oi_by_day, fee, holdout)
        days_by_coin[coin], unscorable = found, unscorable + gone
        event_days = {d.day for d in found if d.event}
        if not event_days:
            continue
        times = frame["open_time"].to_list()
        trend = TrendVolTarget(coin).target_weights(frame).to_list()
        featured = attach_features(frame, spec_for(regime).features, coin, Interval.D1, data_dir)
        rule = cast("Strategy", make_strategy(regime, coin))  # a weight strategy
        held = rule.target_weights(featured).to_list()
        for t, a, b in zip(times, trend, held, strict=True):
            if t.date() in event_days:
                in_market["trend-vol-target"][(coin, t.date())] = (a or 0) > 0
                in_market[regime][(coin, t.date())] = (b or 0) > 0
        perp_bars = perp_store.read(perp, Interval.D1, None, holdout)
        for t, v in zip(perp_bars["open_time"], perp_bars["quote_volume"], strict=True):
            if t.date() in event_days:
                perp_volume[(coin, t.date())] = float(v)
    btc = store.read("BTCUSDT", Interval.D1, None, holdout).sort("open_time")
    btc_closes = btc["close"].to_list()
    market_down = {
        t.date()
        for i, t in enumerate(btc["open_time"].to_list())
        if i and btc_closes[i] < btc_closes[i - 1]
    }

    def tagged(coin: str, day: date) -> bool:
        return _coin(coin) in tag_short.tagged_before(day + timedelta(days=1))

    result = cs.run(days_by_coin, unscorable)
    report = cs.format_result(result, market_down, tagged, in_market, perp_volume)
    return result, report


def _oi_flush_market(cfg: Config, data_dir: Path, holdout: datetime) -> tuple[Any, str]:
    """The market-wide flush study (note do-market-wide-liquidation-flushes-bounce-on): the
    perps listed after 2021-12-01 and by 2024-10-31, never the forced-selling study's.
    Findings 32's own flush dates are recomputed only to report how many dates overlap."""
    from kestrel.data import open_interest as oi
    from kestrel.studies import oi_flush_market

    days_by_coin, missing, trend_cash, market_down = _oi_days(
        cfg, data_dir, holdout, oi.LISTED_BY, oi.MARKET_LISTED_BY
    )
    earlier, _ = _oi_flush(cfg, data_dir, holdout)
    earlier_dates = {f.day.day for f in earlier.flushes}
    result = oi_flush_market.run_market(days_by_coin, market_down, missing)
    report = oi_flush_market.format_market(result, len(days_by_coin), earlier_dates, trend_cash)
    return result, report


def _coin(symbol: str) -> str:
    return symbol.upper().removesuffix("USDT")


def _since(times: list[datetime], flags: list[bool | None], first: date) -> list[bool | None]:
    """The flags, unknown before ``first`` (a note's span)."""
    return [f if t.date() >= first else None for t, f in zip(times, flags, strict=True)]


@app.command("ingest-coinbase-candles")
def ingest_coinbase_candles(data_dir: DataDir = Path("data")) -> None:
    """Coinbase Exchange's daily candles for BTC and ETH before Binance's history (to
    2017-08-16), stored as their own venue; a quality report each, gaps never filled."""
    from kestrel.data import coinbase
    from kestrel.data.quality import check_klines

    store = ParquetStore(data_dir, venue=coinbase.VENUE)
    try:
        with httpx.Client(timeout=60) as http:
            for symbol, (product, first) in coinbase.PRODUCTS.items():
                frame = coinbase.fetch(product, http, first)
                report = check_klines(frame, Interval.D1)
                typer.echo(f"{product} as {symbol} ({coinbase.VENUE}):\n{report.summary()}")
                store.write(symbol, Interval.D1, frame)
    except (httpx.HTTPError, external.ExternalError, ValueError) as e:
        typer.echo(f"coinbase: {e}", err=True)
        raise typer.Exit(code=1) from None


@app.command("ingest-external")
def ingest_external(data_dir: DataDir = Path("data")) -> None:
    """Download the outside daily series the signal studies read (kestrel.data.external):
    Coinbase closes, Deribit's DVOL, FRED's liquidity series. Gaps are reported."""
    today = datetime.now(UTC).date()
    try:
        with httpx.Client(timeout=60) as http:
            for name, every in external.SERIES.items():
                frame = external.fetch(name, http, date(2017, 1, 1), today)
                external.save(frame, data_dir, name)
                missing = external.gaps(frame, every)
                days = frame["date"].to_list() or [None]
                typer.echo(
                    f"{name}: {frame.height} rows, {days[0]} to {days[-1]}"
                    + (f"; {len(missing)} missing (not filled)" if missing else "")
                )
    except (httpx.HTTPError, external.ExternalError) as e:
        typer.echo(f"external: {e}", err=True)
        raise typer.Exit(code=1) from None


@app.command("ix-backtest")
def ix_backtest_cmd(
    run: Annotated[
        str,
        typer.Argument(
            help="reproduce (first), verdict, indices, neighbours, random or scorecard."
        ),
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    seeds: Annotated[int, typer.Option("--seeds", help="Random-direction runs.")] = 200,
) -> None:
    """The index CFD note's declared runs (kestrel.ix_backtest), each a trial in the index
    pool, from the frozen note an-intraday-trend-rule-on-the-nasdaq-before-2020; the
    reproduction runs first. ``random`` (the test 9 control, not trials) and ``scorecard``
    (the note's nine tests) read the verdict data. Data before the index holdout only."""
    from kestrel import ix_backtest as ixb
    from kestrel.provenance import code_version

    store = ResearchStore(research_dir)
    try:
        cfg = load_config(config)
        if run == "random":
            _, report = ixb.random_control(store, data_dir, cfg, seeds)
        elif run == "scorecard":
            _, report = ixb.scorecard(store, data_dir)
        else:
            from dataclasses import asdict as _asdict

            _, report = ixb.run(store, data_dir, cfg, run, code=_asdict(code_version()))
    except (ConfigError, ValueError, OSError, fx.FxError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(report)


@app.command("ci-backtest")
def ci_backtest_cmd(
    run: Annotated[str, typer.Argument(help="main (first), neighbours, random or scorecard.")],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    seeds: Annotated[int, typer.Option("--seeds", help="Random-entry runs per main run.")] = 200,
    note: Annotated[
        str | None,
        typer.Option("--note", help="A follow-up note's slug; the default is the first note."),
    ] = None,
) -> None:
    """The crypto intraday note's declared runs (kestrel.ci_backtest), each a trial in the
    crypto pool, from the frozen note the-nasdaq-intraday-trend-rule-on-btc-and-eth.
    ``neighbours`` runs only for long-only runs that passed test 1; ``random`` (the test 9
    control, not trials) and ``scorecard`` read the main runs. Data before the holdout only."""
    from kestrel import ci_backtest as cib
    from kestrel.provenance import code_version

    store = ResearchStore(research_dir)
    try:
        cfg = load_config(config)
        plan = cib.plan_for(note)
        if run == "random":
            report = cib.random_control(store, data_dir, cfg, seeds, plan)
        elif run == "scorecard":
            report = cib.scorecard(store, data_dir, plan)
        else:
            from dataclasses import asdict as _asdict

            _, report = cib.run(store, data_dir, cfg, run, code=_asdict(code_version()), plan=plan)
    except (ConfigError, ValueError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(report)


@app.command("ingest-gex")
def ingest_gex(data_dir: DataDir = Path("data")) -> None:
    """Download SqueezeMetrics' daily S&P 500 dealer gamma file once (kestrel.data.gex), for
    the dealer-gamma study; stored with its SHA-256, never replaced. Personal research only."""
    from kestrel.data import gex

    try:
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            meta = gex.save(gex.fetch(http), data_dir)
    except (httpx.HTTPError, gex.GexError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"{meta['rows']} days, {meta['first']} to {meta['last']}, sha256 {meta['sha256']}")


@app.command("ix-study")
def ix_study(
    study: Annotated[
        str, typer.Argument(help="gamma: the dealer-gamma study; gamma-rank: its 2020-24 check.")
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Index CFD studies from a frozen note. ``gamma``: findings 71's saved trades split by
    the previous day's S&P 500 dealer gamma (note dealer-gamma-and-the-nasdaq-intraday-rule);
    4 looks, trials in the index pool. ``gamma-rank``: the 2020-2024 Nasdaq trades split by
    the gex's one-year rank (note low-dealer-gamma-and-the-nasdaq-rule-2020-2024); 1 look.
    ``forward``: the Nasdaq rule's forward record (note a-forward-record-of-the-nasdaq-
    intraday-rule): records the collapse floor first, then does only what is due (the
    collapse check at 252 sessions, the verdict at 756, one trial); before that it fetches
    and computes nothing."""
    from kestrel.data.gex import GexError
    from kestrel.studies import dealer_gamma, gamma_rank

    runners = {"gamma": dealer_gamma.run_study, "gamma-rank": gamma_rank.run_study}
    if study == "forward":
        _forward_step(research_dir, data_dir, config)
        return
    if study not in runners:
        typer.echo(f"no index study {study!r}; one of: {', '.join(runners)}, forward", err=True)
        raise typer.Exit(code=1)
    try:
        _, report = runners[study](ResearchStore(research_dir), data_dir)
    except (ValueError, GexError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(report)


def _forward_step(research_dir: Path, data_dir: Path, config_path: Path) -> None:
    """``kestrel ix-study forward``: OANDA is reached only when a checkpoint is due."""
    from kestrel.data import index_cfd
    from kestrel.ix_backtest import NAS
    from kestrel.studies import nasdaq_forward as nf

    try:
        cfg = load_config(config_path)
        try:
            auth: str | None = fx.token()
        except fx.FxError:
            auth = None
        with httpx.Client(timeout=60) as http:
            fetch = None
            if auth is not None:
                token = auth

                def fetch(start: datetime, stop: datetime) -> pl.DataFrame:
                    return index_cfd.fetch(NAS, http, token, stop, start=start)

            report = nf.step(ResearchStore(research_dir), data_dir, cfg, fetch,
                             datetime.now(UTC))  # fmt: skip
    except (ValueError, ConfigError, fx.FxError, httpx.HTTPError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(report)


@app.command("ingest-indices")
def ingest_indices(
    data_dir: DataDir = Path("data"),
    instrument: Annotated[
        list[str] | None,
        typer.Option("--instrument", help="Only these (repeatable); the default is all four."),
    ] = None,
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Index CFDs (P7): OANDA 5-minute bid/ask for the fixed universe ([indices] in the
    config), 2005 up to the index holdout, never past it. Read-only; the token comes from
    KESTREL_OANDA_TOKEN. An instrument with integrity errors is not saved. Prints each
    year's New York session coverage (gaps reported, never filled). About 15 minutes."""
    from kestrel.data import index_cfd

    try:
        ix = load_config(config).indices
        if ix is None:
            raise ConfigError("no [indices] section in the config")
        auth = fx.token()
    except (ConfigError, fx.FxError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    failed = False
    with httpx.Client(timeout=60) as http:
        wanted = instrument or list(ix.instruments)
        unknown = [n for n in wanted if n not in ix.instruments]
        if unknown:
            typer.echo(f"not in the fixed universe: {', '.join(unknown)}", err=True)
            raise typer.Exit(code=1)
        for name in wanted:
            try:
                frame = index_cfd.fetch(name, http, auth, ix.holdout_start)
                saved = index_cfd.save(frame, data_dir, name, ix.holdout_start)
            except (httpx.HTTPError, fx.FxError) as e:
                typer.echo(f"{name}: {e}", err=True)
                failed = True
                continue
            span = f"{str(frame['open_time'].min())[:16]} to {str(frame['open_time'].max())[:16]}"
            typer.echo(f"{name}: {frame.height:,} candles, {span} UTC: {saved}")
            typer.echo("  year  session days  complete  missing session candles")
            for y in index_cfd.coverage(frame):
                typer.echo(f"  {y.year}  {y.weekdays:12}  {y.complete:8}  {y.missing:8,}")
    if failed:
        raise typer.Exit(code=1)


@app.command("ingest-fix-inputs")
def ingest_fix_inputs(
    data_dir: DataDir = Path("data"),
    wider: Annotated[
        bool,
        typer.Option(
            "--wider",
            help="The revival's 6 more currencies (NOK, SEK, SGD, ZAR, MXN, TRY) instead.",
        ),
    ] = False,
) -> None:
    """For the month-end fix study: hourly OANDA bid/ask for the 7 USD pairs (2007-03 to
    2022-12) and daily closes of the 8 national stock indices (Yahoo Finance, 2006-12 to
    2022-12). Nothing from the forex holdout. Read-only; the token comes from
    KESTREL_OANDA_TOKEN. A series with integrity errors is not saved. About 5 minutes."""
    from kestrel.data import fx_hourly, indices
    from kestrel.studies import month_end_fix as mef

    currencies = mef.WIDER if wider else ("AUD", *mef.CURRENCIES)
    pairs = sorted({mef.ALL_PAIRS[c][0] for c in currencies})
    wanted = indices.WIDER if wider else indices.INDICES

    try:
        auth = fx.token()
    except fx.FxError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    failed = False
    with httpx.Client(timeout=60) as http:
        for pair in pairs:
            try:
                frame = fx_hourly.fetch_hourly(pair, http, auth)
                saved = fx_hourly.save(frame, data_dir, pair)
            except (httpx.HTTPError, fx.FxError) as e:
                typer.echo(f"{pair}: {e}", err=True)
                failed = True
                continue
            span = f"{str(frame['open_time'].min())[:10]} to {str(frame['open_time'].max())[:10]}"
            typer.echo(f"{pair}: {frame.height} hours, {span}: {saved}")
        for currency, (symbol, name) in wanted.items():
            try:
                closes, empty = indices.fetch(currency, http)
                saved = indices.save(closes, data_dir, currency)
            except (httpx.HTTPError, indices.IndicesError) as e:
                typer.echo(f"{name}: {e}", err=True)
                failed = True
                continue
            span = f"{closes['date'].min()!s} to {closes['date'].max()!s}"
            gaps = f"; {empty} days without a close, left out" if empty else ""
            typer.echo(f"{name} ({symbol}): {closes.height} closes, {span}{gaps}")
    if failed:
        raise typer.Exit(code=1)


@app.command("ingest-fx")
def ingest_fx(
    pair: Annotated[
        list[str] | None, typer.Option(help="One pair (repeatable); default every [fx] pair.")
    ] = None,
    start: Annotated[str, typer.Option(help="First day, YYYY-MM-DD.")] = "2002-01-01",
    day_end: Annotated[
        str, typer.Option(help="ny (days close 17:00 New York, the default) or utc (00:00 UTC).")
    ] = "ny",
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Daily forex candles (bid, ask, mid) from OANDA for the pairs fixed in [fx], with a
    quality report per pair, and each currency's interest rate (FRED) for financing.
    Read-only; the token comes from KESTREL_OANDA_TOKEN. A pair with integrity errors is
    reported and not saved."""
    try:
        cfg = load_config(config)
        if cfg.fx is None:
            raise ConfigError("no [fx] table in the config")
        wanted = [p.upper() for p in pair] if pair else list(cfg.fx.pairs)
        unknown = sorted(set(wanted) - set(cfg.fx.pairs))
        if unknown:
            raise ConfigError(f"not in [fx] pairs (fixed; adding one is a note): {unknown}")
        if day_end not in ("ny", "utc"):
            raise ConfigError("--day-end is ny or utc")
        ends: fx.DayEnd = "ny" if day_end == "ny" else "utc"
        auth = fx.token()
        since = datetime.fromisoformat(start).replace(tzinfo=UTC)
    except (ConfigError, fx.FxError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    failed = False
    with httpx.Client(timeout=60) as http:
        for name in wanted:
            try:
                frame = fx.fetch_daily(name, http, auth, since, day_end=ends)
            except (httpx.HTTPError, fx.FxError) as e:
                typer.echo(f"{name}: {e}", err=True)
                failed = True
                continue
            report = fx.check(frame, name, cfg.fx.holdout_start, ends)
            typer.echo(report.summary())
            if report.is_clean:
                fx.save(frame, data_dir, name, ends)
            else:
                failed = True
        typer.echo("Interest rates for financing (OECD 3-month interbank, monthly, FRED):")
        try:
            for r in rates.ingest(data_dir, http, date(2005, 1, 1)):
                blanks = ", ".join(f"{m:%Y-%m}" for m in r.missing) or "none"
                typer.echo(
                    f"  {r.currency}: {r.first} to {r.last}; blank months since 2005: {blanks}"
                )
        except (httpx.HTTPError, external.ExternalError) as e:
            typer.echo(f"rates: {e}", err=True)
            failed = True
    if failed:
        raise typer.Exit(code=1)


@app.command("fx-backtest")
def fx_backtest_command(
    research: Annotated[str, typer.Option(help="The frozen forex note (fx:... strategy).")],
    start: Annotated[str, typer.Option(help="First month traded, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month traded, YYYY-MM (inclusive).")],
    cash: Annotated[float, typer.Option(help="Starting equity, in [fx] account_currency.")] = 500,
    param: Annotated[list[str] | None, typer.Option(help="name=value (repeatable).")] = None,
    warmup_from: Annotated[
        str | None, typer.Option(help="First month the strategy may see (its note says).")
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Backtest a frozen forex note across the [fx] pairs, before the forex holdout. Saved
    under data/fx/runs/ and counted in the forex trial pool."""
    from kestrel.fx_backtest import fx_backtest

    try:
        run = fx_backtest(
            ResearchStore(research_dir),
            research,
            data_dir,
            load_config(config),
            start,
            end,
            cash,
            _parse_params(param or []),
            warmup_from,
        )
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(run.report)


@app.command("ingest-coinbase-listings")
def ingest_coinbase_listings(
    data_dir: DataDir = Path("data"),
    research_dir: ResearchDir = Path("research"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Each study coin's first trading day on Coinbase Exchange (dates only: no price is
    read or kept), for the Coinbase-listing study: every stored coin outside the locked
    confirmation half. Dates already saved are kept and not fetched again. Tens of
    minutes: one request per 300 days of each product's history, 0.25 s apart."""
    from kestrel.studies.events import open_universe

    try:
        cfg = load_config(config)
        if cfg.split is None:
            raise ValueError("no exploration split: the locked half is unknown")
        stored = [s for s, iv in ParquetStore(data_dir).datasets() if iv is Interval.D1]
        bases = {c.removesuffix("USDT") for c in open_universe(stored, cfg.split.confirmation)}
        try:
            known = external.load(data_dir, external.LISTINGS)
        except external.ExternalError:
            known = pl.DataFrame(schema=external.LISTING_SCHEMA)
        end = (cfg.backtest.holdout_start - timedelta(days=1)).date()
        with httpx.Client(timeout=60) as http:
            fresh = external.coinbase_listings(bases - set(known["base"].to_list()), http, end)
    except (ConfigError, ValueError, OSError, httpx.HTTPError) as e:
        typer.echo(f"coinbase listings: {e}", err=True)
        raise typer.Exit(code=1) from None
    frame = pl.concat([known, fresh]).unique("base").sort("base")
    external.save(frame, data_dir, external.LISTINGS)
    typer.echo(f"{frame.height} of {len(bases)} study coins have traded on Coinbase by {end}")


@app.command("delisting-study")
def delisting_study(
    research: Annotated[
        str,
        typer.Option(help="The frozen note that pre-registers this run (marked as run)."),
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """What happens between a Binance delisting announcement and removal? Every coin
    removed before the holdout, daily bars, run once through its frozen note."""
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(research)
        if note.implementation != "study:delistings":
            raise ValueError(f"{research} names {note.implementation}, not study:delistings")
        paths, problems = measure_all(data_dir, load_config(config))
        result = run_delisting_study(paths, problems)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(format_delisting_study(result))


@app.command("ingest-delisting-perps")
def ingest_delisting_perps(
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """USDT-M perp daily bars and funding for each delisted coin the spot study measured,
    only for the months its window spans (for the hypothetical delisting short study)."""
    try:
        paths, _ = measure_all(data_dir, load_config(config))
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            found = ingest_perps(
                paths, str(data_dir), http, on_coin=lambda c, s: typer.echo(f"  {c}: {s}")
            )
    except (ConfigError, ValueError, httpx.HTTPError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    have = sum(s is not None for s in found.values())
    typer.echo(f"{have} of {len(found)} coins have perp bars for their window")


@app.command("delisting-short-study")
def delisting_short_study(
    research: Annotated[
        str,
        typer.Option(help="The frozen note that pre-registers this run (marked as run)."),
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Hypothetical: shorting each delisted coin's USDT-M perp from day 1 to removal, at 2x
    with liquidations. Run once through its frozen note; never the holdout."""
    store = ResearchStore(research_dir)
    try:
        s, note = store.require_testable(research)
        if note.implementation != "study:delisting-short":
            raise ValueError(f"{research} names {note.implementation}, not study:delisting-short")
        cfg = load_config(config)
        spot_fee = float(cfg.costs.taker_fee_bps) / 1e4
        spot_store = ParquetStore(data_dir)
        paths: list[ShortPath] = []
        problems: list[str] = []
        for spot in measure_all(data_dir, cfg)[0]:
            measured: ShortPath | str = f"{spot.coin}: no perp bars stored for its window"
            for symbol in perp_symbols(spot.coin):
                bars, rates = load_perp(str(data_dir), spot, symbol)
                if bars.is_empty():
                    continue
                day1 = datetime.combine(spot.announced, datetime.min.time(), tzinfo=UTC)
                spot_day1 = spot_store.read(
                    f"{spot.coin}USDT",
                    Interval.D1,
                    day1 + timedelta(days=1),
                    day1 + timedelta(days=2),
                )
                open1 = float(spot_day1["open"][0]) if spot_day1.height else None
                measured = short_path(spot, symbol, bars, rates, open1, spot_fee=spot_fee)
                break
            if isinstance(measured, str):
                problems.append(measured)
            else:
                paths.append(measured)
        result = run_short_study(paths, problems)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(s.slug, note.version)
    typer.echo(format_short_study(result))


@app.command("holdout-test")
def holdout_test_cmd(
    symbol: str,
    strategy: Annotated[str, typer.Option(help="The implementation the note names.")],
    research: Annotated[str, typer.Option(help="The frozen research note that names this test.")],
    warmup_start: Annotated[
        str, typer.Option(help="First month the strategy runs (before the holdout), YYYY-MM.")
    ],
    start: Annotated[str, typer.Option(help="First scored month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last scored month, YYYY-MM (inclusive).")],
    interval: IntervalOpt = Interval.D1,
    param: Annotated[
        list[str] | None,
        typer.Option(help="A setting the note names, as name=value; repeatable."),
    ] = None,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """The one look at the holdout, for a finished strategy's frozen note. Each note may
    use it once; every run is recorded in <data>/holdout/. Never a trial."""
    store = ResearchStore(research_dir)
    log = HoldoutLog(data_dir)
    try:
        key, link = run_target(store, strategy, research)
        if link is None:  # pragma: no cover - run_target always links a research slug
            raise ValueError("the holdout is only for a frozen research note")
        if key != strategy:
            raise ValueError(f"{research} names {key}, not {strategy}")
        if log.used(link[0]):
            raise ValueError(f"{link[0]} has already used the holdout; it is used once")
        cfg = load_config(config)
        if link[0].startswith(CONFIRMATION_PREFIX):
            # The exploration experiment's confirmation: only such a note may read the
            # locked confirmation half (kestrel.exploration).
            cfg = cfg.unlock_confirmation()
        first, scored, last = Month.parse(warmup_start), Month.parse(start), Month.parse(end)
        after = last.next()
        begin = datetime(scored.year, scored.month, 1, tzinfo=UTC)
        until = datetime(after.year, after.month, 1, tzinfo=UTC)
        params = resolve_params(key, _parse_params(param or []))
        money = Decimal(str(cash))
        warm = datetime(first.year, first.month, 1, tzinfo=UTC)
        store_ = ParquetStore(data_dir)
        if spec_for(key).universe:
            # A basket: the portfolio engine on the universe panel, against BTC held.
            panel = visible(strategy_panel(store_, key, interval, first, last), cfg, key)
            btc = store_.read(UNIVERSE_BENCHMARK, interval, warm, until)
            typer.echo(f"HOLDOUT USED: {key} on {UNIVERSE} for {link[0]} v{link[1]}")
            mine = run_portfolio(
                make_portfolio_strategy(key, params), panel, interval, cfg, money,
                allow_holdout=True,
            )  # fmt: skip
            held = run_backtest(
                BuyAndHold(UNIVERSE_BENCHMARK), btc, interval, cfg, money, allow_holdout=True
            )
            result = score_holdout(key, UNIVERSE, params, mine, held, start=begin, end=until)
        else:
            bars = store_.read(symbol, interval, warm, until)
            bars = attach_features(bars, spec_for(key).features, symbol, interval, data_dir)
            typer.echo(f"HOLDOUT USED: {key} on {symbol.upper()} for {link[0]} v{link[1]}")
            result = holdout_test(
                key, symbol.upper(), bars, interval, cfg, money, params, start=begin, end=until
            )
        log.record(link[0], link[1], result, datetime(first.year, first.month, 1, tzinfo=UTC))
    except (ConfigError, ValueError, ConfirmationLockedError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(*link)
    typer.echo(format_holdout(result))
    typer.echo(f"Recorded in {log.root / (link[0] + '.json')}")


@app.command("holdout-coins")
def holdout_coins_cmd(
    research: Annotated[
        str, typer.Option(help="The frozen research note that fixes the coins and counts.")
    ],
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """The one look at the holdout over a note's fixed coins, against holding and a rival
    strategy (kestrel.validation.holdout_coins). Recorded before it is shown; once per
    note; never a trial."""
    from kestrel.validation import holdout_coins as hc

    store = ResearchStore(research_dir)
    log = HoldoutLog(data_dir)
    try:
        if research not in hc.PLANS:
            raise ValueError(f"no coin list fixed for {research}; one of {', '.join(hc.PLANS)}")
        plan = hc.PLANS[research]
        key, link = run_target(store, plan.strategy, research)
        if link is None:  # pragma: no cover - run_target always links a research slug
            raise ValueError("the holdout is only for a frozen research note")
        if key != plan.strategy:
            raise ValueError(f"{research} names {key}, not {plan.strategy}")
        if log.used(link[0]):
            raise ValueError(f"{link[0]} has already used the holdout; it is used once")
        cfg = load_config(config)
        store_ = ParquetStore(data_dir)
        money = Decimal("330")

        def load(strategy: str, symbol: str) -> pl.DataFrame:
            bars = store_.read(symbol, Interval.D1, plan.warmup_start, plan.end)
            return attach_features(bars, spec_for(strategy).features, symbol, Interval.D1, data_dir)

        def test(strategy: str, symbol: str, bars: pl.DataFrame) -> HoldoutResult:
            return holdout_test(
                strategy, symbol, bars, Interval.D1, cfg, money, resolve_params(strategy, {}),
                start=plan.start, end=plan.end,
            )  # fmt: skip

        typer.echo(f"HOLDOUT USED: {key} on {len(plan.coins)} coins for {link[0]} v{link[1]}")
        result = hc.run(plan, load, test)
        saved = hc.record(log, link[0], link[1], result)
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    store.mark_backtested(*link)
    typer.echo(hc.format_result(result))
    typer.echo(f"Recorded in {saved}")


@app.command("walk-forward")
def walk_forward_cmd(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    strategy: Annotated[str, typer.Option(help="Strategy key.")],
    grid: Annotated[
        list[str] | None,
        typer.Option(
            help="A parameter's values as name=a,b,c; repeatable. Leave out to judge the "
            "fixed rule (its defaults) window by window."
        ),
    ] = None,
    interval: IntervalOpt = Interval.H4,
    train_months: Annotated[int, typer.Option(help="Months each choice is made on.")] = 24,
    test_months: Annotated[int, typer.Option(help="Months each choice is judged on.")] = 6,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research: Annotated[
        str | None,
        typer.Option(help="Research strategy slug: its frozen note must name the strategy."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Choose parameters on rolling training windows and judge them on the windows after
    (P3). Never uses the holdout."""
    try:
        key, _ = run_target(ResearchStore(research_dir), strategy, research)
        values = _parse_grid(grid or [])
        cfg = load_config(config)
        first, last = Month.parse(start), Month.parse(end)
        after = last.next()
        money = Decimal(str(cash))
        plug: dict[str, Any] = {}
        if spec_for(key).universe:
            # A basket: each window's panel through the portfolio engine, against BTC held.
            bars = visible(
                strategy_panel(ParquetStore(data_dir), key, interval, first, last), cfg, key
            )
            btc = ParquetStore(data_dir).read(
                UNIVERSE_BENCHMARK,
                interval,
                datetime(first.year, first.month, 1, tzinfo=UTC),
                datetime(after.year, after.month, 1, tzinfo=UTC),
            )

            def hold_btc(t0: datetime, t2: datetime) -> BacktestResult:
                window = btc.filter((pl.col("open_time") >= t0) & (pl.col("open_time") < t2))
                return run_backtest(BuyAndHold(UNIVERSE_BENCHMARK), window, interval, cfg, money)

            plug = {
                "build": lambda p: make_portfolio_strategy(key, p),
                "run": lambda s, frame: run_portfolio(s, frame, interval, cfg, money),
                "hold": hold_btc,
            }
            symbol = UNIVERSE
        else:
            bars = ParquetStore(data_dir).read(
                symbol,
                interval,
                datetime(first.year, first.month, 1, tzinfo=UTC),
                datetime(after.year, after.month, 1, tzinfo=UTC),
            )
            bars = attach_features(bars, spec_for(key).features, symbol, interval, data_dir)
        result = walk_forward(
            key,
            symbol.upper(),
            bars,
            interval,
            cfg,
            money,
            values,
            start=first,
            end=last,
            train_months=train_months,
            test_months=test_months,
            **plug,
        )
    except (HoldoutError, ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(format_walk_forward(result))
    study = Study(
        kind="walk-forward",
        strategy=key,
        symbol=symbol.upper(),
        interval=interval.value,
        start=start,
        end=end,
        looks=[Look(params, sharpe) for params, sharpe in result.looks],
        verdict="SURVIVES" if result.survives else "KILL",
        detail={
            "is_sharpe": result.is_sharpe,
            "oos_sharpe": result.oos_sharpe,
            "oos_return": result.oos_return,
            "benchmark_return": result.benchmark_return,
            "benchmark_sharpe": result.benchmark_sharpe,
            "folds": len(result.folds),
            "windows_beating_holding": result.windows_beating_holding,
        },
    )
    typer.echo(f"Saved as study {ValidationLog(data_dir).save(study)}")


@app.command()
def robustness(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    strategy: Annotated[str, typer.Option(help="Strategy key.")],
    interval: IntervalOpt = Interval.H4,
    param: Annotated[
        list[str] | None,
        typer.Option(help="Starting setting as name=value; repeatable. Default: the defaults."),
    ] = None,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research: Annotated[
        str | None,
        typer.Option(help="Research strategy slug: its frozen note must name the strategy."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Move each parameter around its setting and check the result survives: a plateau
    or a lucky peak? (P3). Every setting is saved as a trial. Never uses the holdout."""
    store = ParquetStore(data_dir)
    money = Decimal(str(cash))
    try:
        key, _ = run_target(ResearchStore(research_dir), strategy, research)
        spec = spec_for(key)
        center = resolve_params(key, _parse_params(param or []))
        cfg = load_config(config)
        first, last = Month.parse(start), Month.parse(end)
        evaluate: Callable[[dict[str, int]], Metrics]
        # Every setting reads history before the start and is scored over the same days:
        # from the start, or on a younger coin from when the slowest setting's lookback has
        # filled (kestrel.backtest.warmup). Holding is scored over those days too, and test 8
        # compares the neighbours with it.
        grid = [center, *(s for _, s in neighbourhood(spec.params, center))]
        if spec.universe:
            loaded = universe_bars(store, cfg, key, interval, first, last)
        else:
            loaded = coin_bars(store, key, symbol, interval, first, last)
        common = max(scored_start(loaded, key, s, first) for s in grid)
        if spec.universe:

            def evaluate(p: dict[str, int]) -> Metrics:
                history, panel = warm_split(loaded, key, p, first, common)
                strategy_ = warmed_portfolio(make_portfolio_strategy(key, p), history)
                return compute_metrics(run_portfolio(strategy_, panel, interval, cfg, money))

            _, scored_panel = warm_split(loaded, key, center, first, common)
            held_bars = store.read(UNIVERSE_BENCHMARK, interval).filter(
                pl.col("open_time").is_between(
                    scored_panel["open_time"].min(), scored_panel["open_time"].max()
                )
            )
            held_symbol = UNIVERSE_BENCHMARK
        else:

            def evaluate(p: dict[str, int]) -> Metrics:
                history, bars = warm_split(loaded, key, p, first, common)
                strategy_ = warmed(make_strategy(key, symbol, p), history)
                return compute_metrics(run_backtest(strategy_, bars, interval, cfg, money))

            _, held_bars = warm_split(loaded, key, center, first, common)
            held_symbol = symbol.upper()
        held = compute_metrics(
            run_backtest(BuyAndHold(held_symbol), held_bars, interval, cfg, money)
        ).sharpe
        result = check_robustness(key, spec.params, center, evaluate)
    except (HoldoutError, ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    market = f"{symbol.upper()} {interval.value}, {start} to {end}"
    typer.echo(format_robustness(result, market))
    settings = [result.center, *result.neighbours]
    study = Study(
        kind="robustness",
        strategy=key,
        symbol=symbol.upper(),
        interval=interval.value,
        start=start,
        end=end,
        looks=[Look(s.params, s.sharpe) for s in settings if s.error is None],
        verdict=result.verdict,
        detail={
            "center": result.center.params,
            "positive_share": result.positive_share,
            "median_sharpe": result.median_sharpe,
            "center_sharpe": result.center.sharpe,
            "scored_from": common.isoformat(),
            "held_sharpe": None if math.isnan(held) else held,
        },
    )
    typer.echo(f"Saved as study {ValidationLog(data_dir).save(study)}")


@app.command("random-entry")
def random_entry(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    strategy: Annotated[str, typer.Option(help="Strategy key (a bracket strategy).")],
    interval: IntervalOpt = Interval.H4,
    param: Annotated[
        list[str] | None,
        typer.Option(help="Setting as name=value; repeatable. Default: the defaults."),
    ] = None,
    paths: Annotated[int, typer.Option(help="Random-entry copies to run.")] = PATHS,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research: Annotated[
        str | None,
        typer.Option(help="Research strategy slug: its frozen note must name the strategy."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Is a bracket strategy better than random entries with the same stops, targets and
    sizing? Scorecard test 9. Saved as a study; never uses the holdout."""
    try:
        key, _ = run_target(ResearchStore(research_dir), strategy, research)
        spec = spec_for(key)
        settings = resolve_params(key, _parse_params(param or []))
        if spec.universe:
            raise ValueError(f"{key} ranks a universe; the control is for one-coin brackets")
        made = make_strategy(key, symbol, settings)
        if not isinstance(made, BracketStrategy):
            raise ValueError(f"{key} holds weights, not brackets: there is no payoff shape to copy")
        cfg = load_config(config)
        first, last = Month.parse(start), Month.parse(end)
        after = last.next()
        bars = ParquetStore(data_dir).read(
            symbol,
            interval,
            datetime(first.year, first.month, 1, tzinfo=UTC),
            datetime(after.year, after.month, 1, tzinfo=UTC),
        )
        if bars.height < 2:
            raise ValueError(f"no stored {symbol.upper()} {interval.value} bars in that range")
        bars = attach_features(bars, spec.features, symbol, interval, data_dir)
        tick = max(1, paths // 10)
        result = run_control(
            made,
            bars,
            interval,
            cfg,
            Decimal(str(cash)),
            paths=paths,
            on_path=lambda i: (
                typer.echo(f"  {i}/{paths} paths", err=True) if i % tick == 0 else None
            ),
        )
    except (HoldoutError, ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(format_control(result, f"{symbol.upper()} {interval.value}, {start} to {end}"))
    study = Study(
        kind="random-entry",
        strategy=key,
        symbol=symbol.upper(),
        interval=interval.value,
        start=start,
        end=end,
        looks=[],  # random paths aren't settings chosen from the data: no trials
        verdict=result.verdict,
        detail={
            "params": settings,
            "paths": paths,
            "expectancy_r": result.expectancy_r,
            "trades": result.trades,
            "beaten_share": result.beaten_share,
            "random_median_r": result.quantile(0.5),
            "random_p95_r": result.quantile(0.95),
        },
    )
    typer.echo(f"Saved as study {ValidationLog(data_dir).save(study)}")


@app.command("random-timing")
def random_timing(
    symbol: str,
    start: Annotated[str, typer.Option(help="First month, YYYY-MM.")],
    end: Annotated[str, typer.Option(help="Last month, YYYY-MM (inclusive).")],
    strategy: Annotated[str, typer.Option(help="Strategy key (a weight strategy).")],
    interval: IntervalOpt = Interval.D1,
    param: Annotated[
        list[str] | None,
        typer.Option(help="Setting as name=value; repeatable. Default: the defaults."),
    ] = None,
    paths: Annotated[int, typer.Option(help="Rotated copies to run.")] = TIMING_PATHS,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    research: Annotated[
        str | None,
        typer.Option(help="Research strategy slug: its frozen note must name the strategy."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Is a weight strategy's timing better than its own weights at random times (same
    exposure, holding lengths and costs)? Information only, not a scorecard test. Saved as
    a study; never uses the holdout; not a trial."""
    try:
        key, _ = run_target(ResearchStore(research_dir), strategy, research)
        spec = spec_for(key)
        settings = resolve_params(key, _parse_params(param or []))
        if spec.universe:
            raise ValueError(f"{key} ranks a universe; the control is for one-coin strategies")
        made = make_strategy(key, symbol, settings)
        if isinstance(made, BracketStrategy):
            raise ValueError(f"{key} trades brackets: use kestrel random-entry")
        cfg = load_config(config)
        first, last = Month.parse(start), Month.parse(end)
        after = last.next()
        bars = ParquetStore(data_dir).read(
            symbol,
            interval,
            datetime(first.year, first.month, 1, tzinfo=UTC),
            datetime(after.year, after.month, 1, tzinfo=UTC),
        )
        if bars.height < 2:
            raise ValueError(f"no stored {symbol.upper()} {interval.value} bars in that range")
        bars = attach_features(bars, spec.features, symbol, interval, data_dir)
        tick = max(1, paths // 10)
        result = run_timing_control(
            made,
            bars,
            interval,
            cfg,
            Decimal(str(cash)),
            paths=paths,
            on_path=lambda i: (
                typer.echo(f"  {i}/{paths} copies", err=True) if i % tick == 0 else None
            ),
        )
    except (HoldoutError, ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(format_timing(result, f"{symbol.upper()} {interval.value}, {start} to {end}"))
    study = Study(
        kind="random-timing",
        strategy=key,
        symbol=symbol.upper(),
        interval=interval.value,
        start=start,
        end=end,
        looks=[],  # rotated copies aren't settings chosen from the data: no trials
        verdict=result.verdict,
        detail={
            "params": settings,
            "paths": len(result.paths),
            "sharpe": result.sharpe,
            "exposure": result.exposure,
            "trades": result.trades,
            "beaten_share": result.beaten_share,
            "random_median_sharpe": result.quantile(0.5),
            "random_p95_sharpe": result.quantile(0.95),
        },
    )
    typer.echo(f"Saved as study {ValidationLog(data_dir).save(study)}")


@app.command("cost-gate")
def cost_gate_cmd(
    symbols: list[str],
    interval: IntervalOpt = Interval.M1,
    swing_bars: Annotated[int, typer.Option(help="Bars either side of a swing high.")] = 3,
    setup: Annotated[
        str, typer.Option(help="fvg (S2/S3 fair value gaps) or order-flow (batch 2 C).")
    ] = "fvg",
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Can a 1m/5m setup's stops carry a round trip's costs? Measures stop widths only
    (no outcomes, not a trial), on all stored bars before the holdout."""
    try:
        cfg = load_config(config)
        c = cfg.costs
        round_trip = float(2 * (c.taker_fee_bps + c.half_spread_bps))
        gates: list[cost_gate.Gate] = []
        spans: list[tuple[datetime, datetime]] = []
        for symbol in symbols:
            bars = ParquetStore(data_dir).read(symbol, interval, None, cfg.backtest.holdout_start)
            if bars.is_empty():
                raise ValueError(
                    f"no stored {symbol.upper()} {interval.value} bars; ingest them first"
                )
            if setup == "fvg":
                found = cost_gate.setups(bars, swing_bars=swing_bars)
            elif setup == "order-flow":
                found = cost_gate.order_flow_setups(bars)
            else:
                raise ValueError(f"unknown setup {setup!r}; fvg or order-flow")
            first, last = bars["open_time"][0], bars["open_time"][-1]
            spans.append((first, last))
            market = ("order flow " if setup == "order-flow" else "") + (
                f"{symbol.upper()} {interval.value}"
            )
            typer.echo(f"{market}: {bars.height} bars, {first:%Y-%m-%d} to {last:%Y-%m-%d}")
            gates += [
                cost_gate.measure(market, found, round_trip),
                cost_gate.measure(market, found, round_trip, ny_only=True),
            ]
    except (ConfigError, ValueError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo("")
    typer.echo(cost_gate.format_gates(gates, setup))
    first = min(a for a, _ in spans)
    last = max(b for _, b in spans)
    saved = cost_gate.save(gates, interval.value, first, last, data_dir, setup)
    typer.echo(f"Saved for the dashboard: {saved}")


def _parse_grid(pairs: list[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for pair in pairs:
        name, sep, raw = pair.partition("=")
        parts = [v.strip() for v in raw.split(",")]
        if not sep or not all(v.lstrip("-").isdigit() for v in parts):
            raise ValueError(f"--grid must be name=<whole numbers, comma separated>, got {pair!r}")
        out[name.strip()] = [int(v) for v in parts]
    return out


def _parse_params(pairs: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not value.strip().lstrip("-").isdigit():
            raise ValueError(f"--param must be name=<whole number>, got {pair!r}")
        out[name.strip()] = int(value)
    return out


LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
"""Where macOS launchd looks for per-user jobs."""

paper_app = typer.Typer(help="Paper trading on the simulated venue (P4).", no_args_is_help=True)
app.add_typer(paper_app, name="paper")


@paper_app.command("open")
def paper_open(
    name: str,
    symbol: Annotated[str, typer.Option(help="Market to trade.")],
    strategy: Annotated[str, typer.Option(help=f"One of: {', '.join(STRATEGIES)}.")],
    research: Annotated[
        str | None, typer.Option(help="Research note a research strategy runs under.")
    ] = None,
    interval: IntervalOpt = Interval.D1,
    cash: Annotated[float, typer.Option(help="Starting cash in USDT.")] = 330.0,
    venue: Annotated[
        str, typer.Option(help="sim (simulated fills) or testnet (Binance Spot Testnet orders).")
    ] = "sim",
    param: Annotated[
        list[str] | None,
        typer.Option(help="A setting the note fixes, as name=value; repeatable. Needs --research."),
    ] = None,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
) -> None:
    """Open a paper account. Its first decision is on the last bar closed now; the strategy
    runs at its defaults, or at the settings its note fixes (--param), recorded in the
    account's terms, and the terms never change."""
    try:
        if venue not in ("sim", "testnet"):
            raise ValueError(f"--venue must be sim or testnet, not {venue!r}")
        settings = _parse_params(param or [])
        if settings and research is None:
            raise ValueError("--param needs --research: a setting must come from a frozen note")
        key, link = run_target(ResearchStore(research_dir), strategy, research)
        if spec_for(key).universe and symbol.upper() != UNIVERSE:
            raise ValueError(f"{key} trades a basket: open it with --symbol {UNIVERSE}")
        now = datetime.now(UTC)
        step = interval.duration
        # The bar that closed most recently: its close is the first decision.
        first = datetime.fromtimestamp(
            (now.timestamp() // step.total_seconds() - 1) * step.total_seconds(), UTC
        )
        terms = paper_trading.Terms(
            name, key, symbol.upper(), interval, resolve_params(key, settings), Decimal(str(cash)),
            first,
            link[0] if link else None, venue,  # type: ignore[arg-type]
        )  # fmt: skip
        paper_trading.PaperAccount.open(data_dir, terms)
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"Opened paper account {name}: {key} on {terms.symbol} {interval.value} ({venue}), "
        f"{cash:g} USDT, first decision on the {first:%Y-%m-%d %H:%M} UTC bar"
    )


@paper_app.command("run")
def paper_run(
    name: str,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    alerts: Annotated[
        bool,
        typer.Option(
            "--alerts/--no-alerts",
            help="Afterwards, send a macOS notification for anything new: a halt, a failed "
            "run, falling behind, a missed day, a trade (kestrel.execution.alerts).",
        ),
    ] = False,
) -> None:
    """Bring the market up to date, then handle every closed bar the account hasn't:
    mark, decide, and trade at the next open. Refuses to trade on data with problems."""
    account = paper_trading.PaperAccount(data_dir, name)
    failure: str | None = None
    network = False
    try:
        _paper_run(account, name, data_dir, config)
    except _RunFailedError as e:
        failure = str(e)
        network = e.network
        typer.echo(failure, err=True)
        raise typer.Exit(code=1) from None
    except (typer.Exit, KeyboardInterrupt):
        raise
    except Exception as e:  # a bug, not a known failure: alert, then crash loudly
        failure = f"crashed: {type(e).__name__}: {e}"
        raise
    finally:
        if alerts:
            check: decay.Decay | None = None
            try:
                check = _decay_check(
                    account, _tracking(account, data_dir, config), data_dir, config
                )
            except Exception:
                check = None
            sent = alert_review(
                account, datetime.now(UTC), _notifier(), failure, check, network=network
            )
            for a in sent:
                typer.echo(f"alert sent: {a.message}")


class _RunFailedError(Exception):
    """A paper run that couldn't finish; the message says why. ``network``: the connection
    failed (no route, a name that won't resolve), not Kestrel or the data."""

    def __init__(self, message: str, network: bool = False) -> None:
        super().__init__(message)
        self.network = network


def _notifier() -> AlertSend:
    return alerts_from_env(os.environ)


def _paper_run(
    account: paper_trading.PaperAccount, name: str, data_dir: Path, config: Path
) -> None:
    try:
        if spec_for(account.terms().strategy).universe:
            _paper_run_basket(account, data_dir, config)
            return
    except (ValueError, ConfigError, httpx.HTTPError, ConfirmationLockedError) as e:
        raise _RunFailedError(str(e), network=isinstance(e, httpx.TransportError)) from None
    try:
        terms = account.terms()
        cfg = load_config(config)
        store = ParquetStore(data_dir)
        with httpx.Client(timeout=30) as http:
            features = spec_for(terms.strategy).features
            # The traded market, and any market a feature is read from (BTC for btc_close).
            for market in dict.fromkeys([terms.symbol.upper(), *markets_for(features)]):
                up = live.update(store, market, terms.interval, http)
                if not up.quality.is_clean:
                    raise ValueError(
                        f"{market} data has problems; not trading:\n{up.quality.summary()}"
                    )
            bars = store.read(terms.symbol, terms.interval)
            if stablecoins.FEATURE in features and bars.height:
                # The supply the latest closed bar may read (known from D + 2 days).
                last_bar = bars["open_time"].to_list()[-1]  # bars are sorted
                needed = (last_bar + timedelta(days=1) - stablecoins.KNOWN_AFTER).date()
                got = stablecoins.refresh(data_dir, http, needed)
                if got.revised:
                    typer.echo(
                        f"stablecoins: DefiLlama revised {got.revised} saved days (largest "
                        f"{got.largest:.2%}); the saved figures are kept",
                        err=True,
                    )
            bars = attach_features(bars, features, terms.symbol, terms.interval, data_dir)
            venue = _paper_venue(terms, cfg, http)
            _reconcile(account, venue, cfg)
            handled = paper_trading.run(
                account, bars, cfg,
                lambda at: live.open_of(terms.symbol, terms.interval, at, http),
                venue=venue, now=datetime.now(UTC),
            )  # fmt: skip
            _reconcile(account, venue, cfg)
    except (ValueError, ConfigError, httpx.HTTPError, BinanceError) as e:
        raise _RunFailedError(str(e), network=isinstance(e, httpx.TransportError)) from None
    halt_reason = safety.halted(account)
    if not handled and halt_reason is None:
        typer.echo(f"{name}: nothing new (the next bar hasn't closed)")
    for h in handled:
        outcome = (
            "MISSED (the run was late; a live venue can't fill at a past open)" if h.missed
            else "within the band, no trade" if h.order is None
            else f"{h.order.side.value} {h.order.quantity} at {h.order.price:.2f}"
            if isinstance(h.order, paper_trading.Fill)
            else f"REJECTED: {h.order.reason}"
        )  # fmt: skip
        typer.echo(
            f"{h.bar:%Y-%m-%d}: equity {h.equity:.2f}, target {float(h.target):.0%}: {outcome}"
        )
    if halt_reason is not None:
        typer.echo(f"HALTED: {halt_reason}", err=True)
        raise typer.Exit(code=1)


def _paper_venue(
    terms: paper_trading.Terms, cfg: Config, http: httpx.Client
) -> BinanceVenue | None:
    """The account's venue: None for the simulated one (the runner makes it). A basket's
    venue trades its strategy's fixed coins."""
    if terms.venue != "testnet":
        return None
    client = BinanceClient(Credentials.from_env(), http, TESTNET_URL)
    spec = spec_for(terms.strategy)
    symbols = list(spec.assets) if spec.universe else terms.symbol
    return BinanceVenue(
        client, symbols, cfg.account_currency, CostModel(cfg.costs), terms.initial_cash
    )


def _reconcile(
    account: paper_trading.PaperAccount, venue: BinanceVenue | None, cfg: Config
) -> None:
    """The exchange account must hold at least what every testnet account's ledger says,
    added up (they share one exchange account: two can hold BTC); if not, halt this one."""
    if venue is None or safety.halted(account) is not None:
        return
    root = account.dir.parent.parent
    owed: dict[str, Decimal] = {}
    for name in paper_trading.accounts(root):
        other = paper_trading.PaperAccount(root, name)
        terms, state = other.terms(), other.state()
        if terms.venue != "testnet":
            continue
        positions = state.positions or ({terms.symbol: state.position} if state.position else {})
        for asset, amount in venue.assets(state.cash, positions):
            owed[asset] = owed.get(asset, Decimal(0)) + amount
    short = safety.reconcile(sorted(owed.items()), venue.balances())
    if short:
        safety.halt(account, f"reconciliation failed: {safety.describe(short)}")


def _paper_run_basket(account: paper_trading.PaperAccount, data_dir: Path, config: Path) -> None:
    """``paper run`` for a basket strategy: bring every coin it can hold (and every market
    its features read) up to date, then handle each closed bar through the portfolio
    engine's day step."""
    terms = account.terms()
    cfg = load_config(config)
    store = ParquetStore(data_dir)
    spec = spec_for(terms.strategy)
    coins = list(spec.assets)
    if not coins:
        raise ValueError(f"{terms.strategy} has no fixed coin set; a paper basket needs one")
    with httpx.Client(timeout=30) as http:
        for market in dict.fromkeys([*coins, *markets_for(spec.features)]):
            up = live.update(store, market, terms.interval, http)
            if not up.quality.is_clean:
                raise ValueError(
                    f"{market} data has problems; not trading:\n{up.quality.summary()}"
                )
        panel = paper_trading.basket_panel(store, terms, coins, datetime.now(UTC))

        last_seen = dict(panel.group_by("symbol").agg(pl.col("open_time").max()).iter_rows())

        def forming(at: datetime) -> dict[str, Decimal]:
            opens = {c: live.open_of(c, terms.interval, at, http) for c in last_seen}
            return paper_trading.complete_opens(opens, last_seen, at, terms.interval.duration)

        try:
            venue = _paper_venue(terms, cfg, http)
            _reconcile(account, venue, cfg)
            handled = paper_trading.run_basket(
                account, panel, cfg, forming, venue=venue, now=datetime.now(UTC)
            )
            _reconcile(account, venue, cfg)
        except BinanceError as e:
            raise ValueError(str(e)) from None
    halt_reason = safety.halted(account)
    if not handled and halt_reason is None:
        typer.echo(f"{account.dir.name}: nothing new (the next bar hasn't closed)")
    for h in handled:
        orders = ", ".join(
            f"{o.side.value} {o.quantity} {o.symbol} at {o.price:.4f}"
            if isinstance(o, paper_trading.Fill)
            else f"REJECTED {o.symbol}: {o.reason}"
            for o in h.orders
        )
        decided = (
            "no decision"
            if h.target is None
            else "cash"
            if not h.target
            else ", ".join(f"{s} {float(w or 0):.0%}" for s, w in sorted(h.target.items()))
        )
        typer.echo(
            f"{h.bar:%Y-%m-%d}: equity {h.equity:.2f}, {decided}"
            + (f": {orders}" if orders else "")
            + (" (MISSED: the run was late)" if h.missed else "")
        )
    if halt_reason is not None:
        typer.echo(f"HALTED: {halt_reason}", err=True)
        raise typer.Exit(code=1)


@paper_app.command("track")
def paper_track(
    name: str,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Compare a paper account with its replay on the simulated venue: decisions (which must
    match), fill costs against the cost model, and equity."""
    account = paper_trading.PaperAccount(data_dir, name)
    try:
        result = _tracking(account, data_dir, config)
        check = _decay_check(account, result, data_dir, config)
    except (ValueError, ConfigError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(tracking.format_tracking(name, result))
    typer.echo(decay.format_decay(check))
    if result.decision_mismatches:
        raise typer.Exit(code=1)


def _tracking(
    account: paper_trading.PaperAccount, data_dir: Path, config: Path
) -> tracking.Tracking:
    """An account against its replay on the simulated venue, over the stored data."""
    terms = account.terms()
    spec = spec_for(terms.strategy)
    if spec.universe:
        panel = paper_trading.basket_panel(
            ParquetStore(data_dir), terms, list(spec.assets), datetime.now(UTC)
        )
        return tracking.track_basket(account, panel, load_config(config))
    bars = ParquetStore(data_dir).read(terms.symbol, terms.interval)
    bars = attach_features(bars, spec.features, terms.symbol, terms.interval, data_dir)
    return tracking.track(account, bars, load_config(config))


def _decay_check(
    account: paper_trading.PaperAccount, result: tracking.Tracking, data_dir: Path, config: Path
) -> decay.Decay:
    """The decay check (kestrel.validation.decay); its backtest runs only once it's due."""
    terms = account.terms()
    return decay.assess(
        decay.model_returns(result),
        lambda: decay.reference_returns(terms, data_dir, load_config(config)),
    )


@paper_app.command("go-live")
def paper_go_live(
    name: str,
    research_dir: ResearchDir = Path("research"),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """The go-live rule (kestrel.validation.golive, note go-live-rule-for-real-money): the
    four gates for real money, judged at the account's 395th paper day. Read only."""
    from kestrel.validation import golive

    try:
        _, note = ResearchStore(research_dir).require_testable(golive.NOTE)
        if note.implementation != "study:go-live":
            raise ValueError(f"{golive.NOTE} names {note.implementation}, not study:go-live")
        account = paper_trading.PaperAccount(data_dir, name)
        terms = account.terms()
        cfg = load_config(config)
        result = _tracking(account, data_dir, config)
        returns = decay.model_returns(result)
        final = len(returns) >= golive.VERDICT_DAYS
        spec = spec_for(terms.strategy)
        if spec.universe:
            prices = paper_trading.basket_panel(
                ParquetStore(data_dir), terms, list(spec.assets), datetime.now(UTC)
            ).select("open_time", "symbol", "close")
        else:
            prices = (
                ParquetStore(data_dir).read(terms.symbol, terms.interval)
                .select("open_time", "close").with_columns(symbol=pl.lit(terms.symbol))
            )  # fmt: skip
        if spec.assets:
            prices = prices.filter(pl.col("symbol").is_in(list(spec.assets)))
        cache: dict[str, Any] = {}

        def reference() -> Any:
            if "run" not in cache:
                run, ref_prices = decay.reference_run(terms, data_dir, cfg)
                if spec.assets:
                    ref_prices = ref_prices.filter(pl.col("symbol").is_in(list(spec.assets)))
                cache["run"] = run
                cache["pairs"] = golive.daily_pairs(daily_equity(run), ref_prices)
            return cache["run"]

        def ref_returns() -> list[float]:
            run = reference()
            equity = daily_equity(run)["equity"].to_list()
            return [b / a - 1 for a, b in itertools.pairwise(equity) if a > 0]

        gates = [golive.execution(result, account.ledger.events(), final)]
        if len(returns) >= golive.REVIEWS[0]:
            decayed, _ = golive.decay_reviews(
                returns, ref_returns(), terms.trade_from,
                golive.clearances(account.dir), datetime.now(UTC),
            )  # fmt: skip
        else:
            decayed = golive.Gate("not decayed", "pending", f"no review yet ({len(returns)} days)")
        gates.append(decayed)
        strat, held = golive.model_pairs(result, prices)

        def pairs() -> Any:
            reference()
            return cache["pairs"]

        gates.append(golive.edge(strat, held, pairs, final))
        bt_cost = golive.backtest_cost_bps(reference().fills) if result.fills else None
        gates.append(golive.costs(result, bt_cost, final))
        report = golive.GoLive(name, len(returns), gates)
    except (ConfigError, ValueError, OSError, KeyError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(golive.format_golive(report))


@paper_app.command("clear-flag")
def paper_clear_flag(
    name: str,
    review: Annotated[int, typer.Option(help="The review whose decay flag was a false alarm.")],
    reason: Annotated[str, typer.Option(help="Why it was a false alarm.")],
    data_dir: DataDir = Path("data"),
) -> None:
    """Record why a 90- or 182-day decay flag was a false alarm (the go-live rule's gate 2;
    append-only, in the account's go-live.jsonl). Luke's call, never automatic."""
    from kestrel.validation import golive

    account = paper_trading.PaperAccount(data_dir, name)
    try:
        account.terms()
        golive.clear_flag(account.dir, review, reason, datetime.now(UTC))
    except (ValueError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Recorded: {name}'s {review}-day flag cleared ({reason.strip()})")


@paper_app.command("schedule")
def paper_schedule(
    name: str,
    remove: Annotated[bool, typer.Option(help="Delete the job instead.")] = False,
    agents_dir: Annotated[
        Path, typer.Option(help="Where launchd looks for per-user jobs.")
    ] = LAUNCH_AGENTS,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Write (or remove) a macOS launchd job that runs the account every hour at 10 past.
    Hourly is safe (a run with nothing new does nothing) and catches up after sleep; bars
    close at 00:00 UTC, which launchd's local-time clock can't name across daylight saving.
    It is written, not loaded: the command to load it is printed."""
    account = paper_trading.PaperAccount(data_dir, name)
    label = f"com.kestrel.paper.{name}"
    path = agents_dir / f"{label}.plist"
    if remove:
        path.unlink(missing_ok=True)
        typer.echo(f"Removed {path}. If it was loaded: launchctl bootout gui/$(id -u)/{label}")
        return
    try:
        account.terms()
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    kestrel_bin = Path(sys.executable).parent / "kestrel"
    data, cfg = data_dir.resolve(), config.resolve()
    command = (
        "source ~/.zshrc >/dev/null 2>&1; "  # the testnet keys, never written into the job
        f"exec {shlex.quote(str(kestrel_bin))} paper run {shlex.quote(name)} "
        f"--data-dir {shlex.quote(str(data))} --config {shlex.quote(str(cfg))} --alerts"
    )
    log = account.dir.resolve() / "schedule.log"
    job = {
        "Label": label,
        "ProgramArguments": ["/bin/zsh", "-c", command],
        "StartCalendarInterval": [{"Minute": 10}],
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }
    agents_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(job))
    typer.echo(f"Wrote {path}: runs {name} hourly at 10 past, logging to {log}")
    typer.echo(f"Load it with:  launchctl bootstrap gui/$(id -u) {shlex.quote(str(path))}")


@paper_app.command("resume")
def paper_resume(
    name: str,
    reason: Annotated[str, typer.Option(help="Why it is safe to trade again (recorded).")],
    data_dir: DataDir = Path("data"),
) -> None:
    """Let a halted account trade again. The reason goes in its ledger."""
    account = paper_trading.PaperAccount(data_dir, name)
    try:
        account.terms()
        was = safety.halted(account)
        safety.resume(account, reason)
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"{name} resumed (was halted: {was})")


@app.command()
def kill(
    name: str,
    reason: Annotated[str, typer.Option(help="Why (recorded in the ledger).")],
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """The kill switch: sell a paper account's whole position at market now, then halt it."""
    account = paper_trading.PaperAccount(data_dir, name)
    try:
        terms = account.terms()
        cfg = load_config(config)
        store = ParquetStore(data_dir)

        def last_volume(symbol: str) -> Decimal:
            stored = store.read(symbol, terms.interval)
            return Decimal(str(stored["quote_volume"][-1])) if stored.height else Decimal(0)

        with httpx.Client(timeout=30) as http:
            venue = _paper_venue(terms, cfg, http) or SimVenue(
                cfg, terms.initial_cash, rules=cfg.rules_for
            )
            if spec_for(terms.strategy).universe:
                held = [s for s, q in account.state().positions.items() if q > 0]
                event = safety.kill_basket(
                    account,
                    venue,
                    {s: live.last_price(s, http) for s in held},
                    {s: last_volume(s) for s in held},
                    reason,
                )
                sales = [
                    f"sold {x['quantity']} {x['symbol']} at {Decimal(x['fill_price']):.4f}"
                    if "quantity" in x
                    else f"SALE OF {x['symbol']} REJECTED: {x['rejected']}"
                    for x in event["sales"]
                ]
                typer.echo(f"KILLED {name}: {'; '.join(sales) or 'nothing held'}; halted")
                return
            price = live.last_price(terms.symbol, http)
            event = safety.kill(account, venue, price, last_volume(terms.symbol), reason)
    except (ValueError, ConfigError, httpx.HTTPError, BinanceError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    sold = (
        f"sold {event['quantity']} at {Decimal(event['fill_price']):.2f}" if "quantity" in event
        else f"SALE REJECTED: {event['rejected']}" if "rejected" in event
        else "nothing held"
    )  # fmt: skip
    typer.echo(f"KILLED {name}: {sold}; halted until resumed")


@paper_app.command("status")
def paper_status(name: str, data_dir: DataDir = Path("data")) -> None:
    """Where a paper account stands."""
    account = paper_trading.PaperAccount(data_dir, name)
    try:
        terms, state = account.terms(), account.state()
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    events = account.ledger.events()
    marks = [e for e in events if e["type"] == "mark"]
    # A kill's sale is a fill too: it is recorded as its own event.
    fills = sum(e["type"] == "fill" or (e["type"] == "kill" and "side" in e) for e in events)
    fills += sum("side" in x for e in events if e["type"] == "kill" for x in e.get("sales", []))
    last = (
        f"{float(marks[-1]['equity']):.2f} USDT on {marks[-1]['bar'][:10]}"
        if marks
        else "not yet marked"
    )
    typer.echo(f"{name}: {terms.strategy} on {terms.symbol} {terms.interval.value}"
               + (f" (note {terms.research})" if terms.research else ""))  # fmt: skip
    typer.echo(f"  started with {terms.initial_cash} USDT; equity {last}")
    reason = safety.halted(account)
    if reason:
        typer.echo(f"  HALTED: {reason}")
    held = (
        ", ".join(f"{q} {s}" for s, q in state.positions.items()) or "nothing"
        if spec_for(terms.strategy).universe
        else f"{state.position} {terms.symbol}"
    )
    typer.echo(f"  holding {held}, cash {state.cash:.2f}; {fills} fills; "
               f"{len(marks)} days handled")  # fmt: skip


@paper_app.command("halt-odds")
def paper_halt_odds(
    names: Annotated[
        list[str] | None, typer.Argument(help="Accounts (default: every paper account).")
    ] = None,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """How likely each account is to trip its [risk] limits within a year, from its research
    backtest resampled (kestrel.validation.halts). Information only: says whether a halt
    would be expected or a surprise."""
    from kestrel.validation import halts

    try:
        cfg = load_config(config)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    daily, dd = float(cfg.risk.max_daily_loss), float(cfg.risk.max_drawdown)
    rows: list[tuple[str, str, halts.HaltOdds | str]] = []
    for name in names or paper_trading.accounts(data_dir):
        account = paper_trading.PaperAccount(data_dir, name)
        try:
            terms = account.terms()
            label = terms.strategy + (
                "" if spec_for(terms.strategy).universe else f" {_coin(terms.symbol)}"
            )
            returns = decay.reference_returns(terms, data_dir, cfg)
            rows.append((name, label, halts.odds(returns, daily, dd)))
        except (ValueError, ConfigError) as e:
            rows.append((name, "", f"not computed: {e}"))
    typer.echo(halts.format_odds(rows, daily, dd))


@paper_app.command("alert-test")
def paper_alert_test() -> None:
    """Send one test alert the way a scheduled run would: the Mac notification, and the phone
    when KESTREL_NTFY_TOPIC is set (the topic is never printed). Records nothing."""
    phone = bool(os.environ.get(alerting.NTFY_TOPIC_ENV, "").strip())
    _notifier()(alerting.Alert("test", "trade", "test", "Test alert: alerts reach you here"))
    typer.echo("Sent to the Mac" + (" and the phone (ntfy)." if phone else
               f"; the phone is off ({alerting.NTFY_TOPIC_ENV} is not set)."))  # fmt: skip


@paper_app.command("export")
def paper_export(
    push: Annotated[
        bool, typer.Option(help="Commit it, with TODO.md, and push to the private remote.")
    ] = False,
    repo: Annotated[Path, typer.Option(help="The git repository to publish from.")] = Path("."),
    remote: Annotated[
        str, typer.Option(help="The git remote of the private status repository.")
    ] = status_export.REMOTE,
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Every paper account as one JSON snapshot (equity, profit, holdings, trades, the
    model check, what each is waiting for). Printed, or with --push committed with the
    repository's TODO.md (gitignored) under refs/kestrel/status, never a branch here, and
    pushed to the main branch of a private repository (remote 'status')."""
    try:
        text = status_export.render(status_export.snapshot(data_dir, load_config(config)))
    except (ValueError, ConfigError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    if not push:
        typer.echo(text, nl=False)
        return
    try:
        files = {status_export.FILE: text}
        todo = repo / "TODO.md"
        if todo.exists():
            files["TODO.md"] = todo.read_text()
        said = status_export.publish(status_export.git_in(repo), files, remote)
    except status_export.PublishError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC: {said}")


@paper_app.command("schedule-export")
def paper_schedule_export(
    remove: Annotated[bool, typer.Option(help="Delete the job instead.")] = False,
    agents_dir: Annotated[
        Path, typer.Option(help="Where launchd looks for per-user jobs.")
    ] = LAUNCH_AGENTS,
    repo: Annotated[Path, typer.Option(help="The git repository to publish from.")] = Path("."),
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """Write (or remove) a launchd job that publishes the export hourly at 40 past, half an
    hour after the paper runs. A run that changes nothing commits nothing. Written, not
    loaded: the command to load it is printed."""
    label = "com.kestrel.paper-export"
    path = agents_dir / f"{label}.plist"
    if remove:
        path.unlink(missing_ok=True)
        typer.echo(f"Removed {path}. If it was loaded: launchctl bootout gui/$(id -u)/{label}")
        return
    kestrel_bin = Path(sys.executable).parent / "kestrel"
    command = (
        f"exec {shlex.quote(str(kestrel_bin))} paper export --push "
        f"--repo {shlex.quote(str(repo.resolve()))} "
        f"--data-dir {shlex.quote(str(data_dir.resolve()))} "
        f"--config {shlex.quote(str(config.resolve()))}"
    )
    log = data_dir.resolve() / "paper" / "export.log"
    job = {
        "Label": label,
        "ProgramArguments": ["/bin/zsh", "-c", command],
        "StartCalendarInterval": [{"Minute": 40}],
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }
    agents_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(job))
    typer.echo(f"Wrote {path}: publishes hourly at 40 past, logging to {log}")
    typer.echo(f"Load it with:  launchctl bootstrap gui/$(id -u) {shlex.quote(str(path))}")


@app.command("schedule-tags")
def schedule_tags(
    remove: Annotated[bool, typer.Option(help="Delete the job instead.")] = False,
    agents_dir: Annotated[
        Path, typer.Option(help="Where launchd looks for per-user jobs.")
    ] = LAUNCH_AGENTS,
    data_dir: DataDir = Path("data"),
) -> None:
    """Write (or remove) a launchd job that logs new Monitoring Tag notices daily at 11:20
    local time (after 00:00 UTC in Australia; launchd runs a missed job on wake). Written,
    not loaded: the command to load it is printed."""
    label = "com.kestrel.tags"
    target = agents_dir / f"{label}.plist"
    if remove:
        target.unlink(missing_ok=True)
        typer.echo(f"Removed {target}. If it was loaded: launchctl bootout gui/$(id -u)/{label}")
        return
    kestrel_bin = Path(sys.executable).parent / "kestrel"
    command = (
        f"exec {shlex.quote(str(kestrel_bin))} ingest-tags --since 2025-01-01 "
        f"--data-dir {shlex.quote(str(data_dir.resolve()))}"
    )
    log = data_dir.resolve() / "tags" / "ingest.log"
    job = {
        "Label": label,
        "ProgramArguments": ["/bin/zsh", "-c", command],
        "StartCalendarInterval": [{"Hour": 11, "Minute": 20}],
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }
    agents_dir.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plistlib.dumps(job))
    typer.echo(f"Wrote {target}: logs new tags daily at 11:20, to {log}")
    typer.echo(f"Load it with:  launchctl bootstrap gui/$(id -u) {shlex.quote(str(target))}")


@app.command("demo-export")
def demo_export(
    out: Annotated[Path, typer.Argument(help="Where to write the snapshot (emptied first).")],
    data_dir: DataDir = Path("data"),
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
) -> None:
    """A read-only snapshot of the dashboard's API for the public demo (kestrel.api.demo).
    Refuses a snapshot holding a local path or a term from data/demo-banned.txt."""
    from fastapi.testclient import TestClient

    from kestrel.api import demo
    from kestrel.api.app import create_app

    client = TestClient(create_app(data_dir, static_dir=None, config_path=config))
    snap = demo.collect(client)
    try:
        demo.check(snap, demo.banned_terms(data_dir), str(Path.home()))
    except demo.DemoError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    if out.exists():
        shutil.rmtree(out)
    size = demo.write(snap, out, demo.commit(Path(".")))
    typer.echo(f"Wrote {len(snap.files)} files ({size / 1e6:.1f} MB) to {out}")
    for path in snap.missing:
        typer.echo(f"  left out (the API refused it): {path}")


@app.command()
def serve(
    data_dir: DataDir = Path("data"),
    host: Annotated[
        str, typer.Option(help="Bind address. Keep local unless you know why.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8000,
    reload: Annotated[bool, typer.Option(help="Auto-reload on code changes (dev).")] = False,
    config: Annotated[
        Path, typer.Option("--config", envvar="KESTREL_CONFIG", help="Config file.")
    ] = Path("kestrel.toml"),
    research_dir: ResearchDir = Path("research"),
) -> None:
    """Run the API and dashboard at http://HOST:PORT."""
    import os

    import uvicorn

    os.environ["KESTREL_DATA"] = str(data_dir)
    os.environ["KESTREL_CONFIG"] = str(config)
    os.environ["KESTREL_RESEARCH"] = str(research_dir)
    os.environ["KESTREL_HOST"] = host
    typer.echo(f"Kestrel dashboard: http://{host}:{port}   API docs: http://{host}:{port}/api/docs")
    uvicorn.run("kestrel.api.server:app", host=host, port=port, reload=reload, factory=False)


if __name__ == "__main__":
    app()
