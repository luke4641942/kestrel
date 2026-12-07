# Kestrel: the rules

The rulebook this project is built and researched under: the constraints, the layers, the
conventions, the research rules every result is judged by, and the engine decisions. Read
[README.md](../README.md) for the architecture, [research/findings.md](../research/findings.md)
for what the research has found, and [research/decisions.toml](../research/decisions.toml) for
where each strategy stands. Results go in the findings, not here.

Notes frozen before 2026-11-24 cite this file as `CLAUDE.md`, where these rules lived until
then.

## Goals and constraints
- Spot only, long-only (Binance). Strategies output target weights in [0, 1] per symbol
  (sum <= 1, rest is cash).
- Account ~A$500 (~330 USDT). Research at the real size. Binance refuses orders under
  5 USDT, so a strategy holds at most 3 coins at once. Revisit if the account grows.
- Low turnover (4h/daily horizons). Fees dominate at this size; never present a result
  without costs included.
- **Forex (P6, Luke 2026-11-23): research first, its own market.** Long and short, through
  an ASIC-licensed CFD broker (retail leverage capped by ASIC); costed as spread plus
  overnight financing. The spot, long-only rule above stays for crypto. No forex trading
  (paper or live) before a pass. Futures are research-only and parked until the account is
  far bigger.
- **Index CFDs (P7, Luke 2026-12-07): research first, their own market.** The four big US
  indices as CFDs through an ASIC-licensed broker, long and short (retail leverage capped
  by ASIC); costed as the bid/ask spread from the data, plus overnight financing for any
  position held past the broker's daily cut-off. Chosen over futures: free 5-minute bid/ask
  history back to 2005 (OANDA), and a position size that fits the account. No index
  trading (paper or live) before a pass.
- A strategy must behave identically in backtest, paper and live. Strategies talk to an
  `ExecutionVenue` interface, never to an exchange directly.

## Layers (dependencies point downward only)
1. `frontend/` React + TypeScript dashboard. Talks only to the API.
2. `kestrel.api` FastAPI adapter + JobManager. No business logic here.
3. Engine: `kestrel.data`, `kestrel.backtest`, `kestrel.validation`, `kestrel.strategies`,
   `kestrel.execution`. The engine must never import from `kestrel.api`.

Long-running operations (ingest, backtests, validation) run as jobs via `JobManager`,
reporting progress and logs and checking cancellation.

## Conventions
- Python 3.11+, polars (not pandas), strict mypy, ruff. Type everything.
- Timestamps: tz-aware UTC, microseconds. `open_time` is a bar's identity.
- Data problems are reported, never silently repaired.
- Every change ships with tests, frontend included (Vitest + Testing Library; keep page
  logic in plain modules like `frontend/src/summary.ts` so it can be tested directly).
  HTTP is injected so tests run offline; anything that hits the real network is marked
  `@pytest.mark.network`.
- No lookahead: a decision at bar t may only use data from bars <= t (closed bars).
  Swings only count once confirmed (k bars later); that is the whole lookahead defence
  for lines. Indicators are checked by recomputing on truncated histories.
- Config lives in `kestrel.toml`, version-controlled. Every backtest run stores the full
  config, its fingerprint, the git commit and a dirty flag. No global settings UI.

## Before calling a task done
```bash
scripts/check.sh   # ruff, format, mypy, pytest, frontend tests, build; stops at the first failure
```
Never pipe check output through `tail` or similar inside an `&&` chain: it hides failures.

## Roadmap
- [x] P1 Data: Binance bulk ingestion, Parquet store, quality checks
- [x] P1.5 Platform: API, job runner, dashboard
- [x] P2 Backtester: cost model, event-driven and vectorised engines (parity-tested),
      stops/targets and risk sizing, metrics and analysis, Backtests page. Left: expectancy
      by conviction bucket, once a strategy varies its sizing.
- [x] P3 Validation: deflated Sharpe, walk-forward, parameter robustness, trial log
- [x] The scorecard (below) in code: `kestrel.validation.scorecard` grades every run from
      its metrics, analysis, deflated Sharpe and studies on the same market and period;
      shown on each backtest. Walk-forward studies record each test window against holding.
- [x] HMM regimes (backlog S2/S3): `kestrel.regimes`, `kestrel regimes`, and the Regimes
      page under More (fitted as a job, stored in `data/regimes/`). Describes; never trades.
      A strategy using states (S2 as a filter) is a research note and the scorecard.
- [x] Charts page (its own main tab since 2026-11-14): any market, bar size and range, the indicator chips, and a
      plain-English card per indicator switched on (`Preset.reading`)
- [x] P4 Execution (built 2026-11-14): sim and Binance testnet venues, the paper runner,
      reconciliation, risk limits, kill switch, tracking against the model, a launchd
      schedule, the Trading page. Left: a live venue (real money: not before the paper test
      says so). Alerts (`kestrel.execution.alerts`, 2026-11-22): `paper run --alerts` (the
      launchd jobs pass it) sends a macOS notification for a new halt, failed run, falling
      behind, missed day or trade, and a phone push through ntfy when `KESTREL_NTFY_TOPIC`
      is set (2026-11-28; the topic only from the environment, never printed; `kestrel paper
      alert-test` sends one); sent keys in each account's `alerts.jsonl`. `kestrel paper export --push`
      (launchd hourly at :40, `paper schedule-export`) publishes a status snapshot of every
      account to a separate private repository through git plumbing: never this repository's
      branches, index or working tree; a commit only when the content changed. A network failure
      alerts only the second time in a row (Luke, 2026-11-23); the first is logged as held. The
      backtest and the paper runner share one rebalance step (`kestrel.execution.rebalance`);
      the latest closed bars come from `kestrel.data.live` (`kestrel update`). The paper
      runner (`kestrel.execution.paper`) handles each closed bar like the engine (mark, decide,
      trade at the next open) and writes an append-only ledger in `data/paper/<account>/`; a
      day-by-day replay must reproduce the backtest exactly (`tests/test_paper.py`).
      `kestrel.execution.binance` is the Binance venue (Spot Testnet now): an account trades
      its own allocation, accounted from real fills; keys only from `KESTREL_TESTNET_KEY` /
      `KESTREL_TESTNET_SECRET`, never logged or stored. Testnet prices aren't the market's.
      Safety (`kestrel.execution.safety`, `[risk]` in kestrel.toml): breaches and failed
      reconciliations halt an account; only `kestrel paper resume --reason` lifts a halt;
      stale data stops a run without halting; `kestrel kill` sells to cash and halts.
      A halt is a prompt to look, not a verdict (limits kept, 2026-11-26): some strategies
      cross the limits in their own backtests, so a halt in a crash is expected; resume once
      the account matches its model replay. `kestrel paper halt-odds` (2026-12-01,
      `kestrel.validation.halts`) gives each account's chance of a halt within a year, from its
      backtest resampled, so a halt can be read as expected or a surprise.
      A live account that was behind records missed days (no trade) and trades the latest.
      `kestrel.execution.tracking` compares an account with its sim replay (decisions must
      match). A basket strategy (G1) trades through the portfolio engine's own day step
      (`kestrel.execution.basket`, `paper.run_basket`); its Binance venue holds a fixed coin set,
      and reconciliation adds up every testnet account (they share one exchange account). `kestrel paper schedule` writes a launchd job (keys from ~/.zshrc at run time).
      A run refreshes every market a strategy's features read (`kestrel.data.features
      .markets_for`: BTC for `btc_close`) and refuses to decide a bar with a missing input.
      The dashboard's Trading page is read-only; every action is a CLI command. Running:
      trend-vol-target on BTC, ETH, SOL, btc-regime-trend on ETH, SOL (watch since 2026-12-01), G1
      (btc-rotation-8, one basket account, rot-g1), and stablecoin-vol-hold on BTC, ETH (watch,
      scs-btc and scs-eth), and btc-regime-trend fully in on ETH, SOL (a forward test of the
      ablation's no-vol-sizing variant, brf-eth and brf-sol, opened with `paper open --param`),
      and the four pursued strategies in one account (pursued-mix, a quarter each, pmix, from
      2026-12-03), each its own testnet account.
- [x] Public demo (2026-11-24): `kestrel demo-export` snapshots the API's reads
      (`kestrel.api.demo`: long series thinned for charts, refused if it holds a local path
      or a locally banned term) and `scripts/publish-demo.sh --push` publishes the dashboard,
      built with `VITE_DEMO=1` (`frontend/src/demo.ts`: reads from the snapshot, writes
      refused), to GitHub Pages as one fresh gh-pages commit.
- [x] Research tooling: the Research tab (decisions by family, the luck bar over time, the
      exploration experiment), the exploration split and confirmation run, cross-sectional
      studies, delisting studies, the minute-chart cost gate, the overlap report
      (`kestrel overlap`: how much saved runs are one bet).
- [ ] P6 Forex (started 2026-11-23): rules (pools, holdout, universe),
      bid/ask daily data, an engine that takes signed and leveraged weights (margin,
      financing, AUD accounting; parity with the crypto engine when both are off), then the
      first note: trend following across the 10 pairs, with published outside evidence.
- [ ] P7 Index CFDs (started 2026-12-07): rules (market, pool, holdout, universe; `[indices]`
      in kestrel.toml, `ix:` keys), 5-minute bid/ask data, an intraday engine (New York
      session, entries and a forced exit by the clock), then the first note: an intraday
      trend rule from a viewer's published backtest, judged on 2007-2019.
- Parked: P5 perps (see Parked), futures research (paid data; contracts too large for the
  account), multi-strategy portfolios, Settings page.

## Research rules (reviewed 2026-11-14)
- **What a pass means.** A strategy passes only if it beats holding the same coin *at the
  same average exposure* on Sharpe, after costs, and its deflated Sharpe clears the bar.
  Lower drawdown alone is not an edge: holding less of the coin gives it for free.
  Drawdown is a limit, not a goal.
- **The scorecard.** Every strategy, on pre-holdout data. A note may add tests, never
  remove one:
  1. Sharpe beats exposure-matched holding of the same coin, after costs.
  2. Deflated Sharpe >= 95% (counts every trial).
  3. Walk-forward: most test windows beat exposure-matched holding.
  4. Beats exposure-matched holding in at least half of the 2-year start windows.
  5. Break-even cost >= 2x the actual cost.
  6. At least 30 trades.
  7. Max drawdown <= 50%.
  8. Neighbouring settings also pass test 1 (a plateau, not a peak).
  9. Bracket strategies only: net expectancy per trade beats 95% of random-entry paths
     with the same stops, targets and sizing (`kestrel random-entry`,
     `kestrel.validation.control`; added 2026-11-15). n/a for weight strategies.
- **Independence (information only; Luke, 2026-11-21).** A new strategy's result also
  reports how much it overlaps the pursued strategies (`kestrel overlap`: correlation, in
  BTC's falls too, and BTC beta). It never decides a pass; it says whether a pass would be a
  second edge or more of the same bet (findings 16).
- **Random-timing control (information only; Luke, 2026-11-26).** A one-coin weight
  strategy's Sharpe after costs against 200 copies of its own weights rotated in time
  (`kestrel random-timing`, `kestrel.validation.timing`): the weight-strategy counterpart of
  test 9, shown beside test 9's n/a. Not a trial, and not a scorecard test unless Luke adds
  it (findings 28).
- **Decay check (information only; Luke, 2026-11-22).** After 90 paper days, an account's model
  replay is flagged if its Sharpe is below the 5th percentile of its own backtest's (same
  strategy, settings and market, 2020-01 to the holdout; circular block-bootstrapped paths of
  the same length): `kestrel.validation.decay`, `paper track`, the Trading page, an alert. A
  flag is a prompt to look; any downgrade waits for Luke. At 90 days the floor is near Sharpe
  -2.3, at 395 near -0.4: it catches collapse early, not slow fading.
- **Go-live rule (Luke, 2026-12-04; frozen before any paper result).** Real money only by
  note go-live-rule-for-real-money: one candidate, pursued-mix (pmix); four gates at its 395th
  paper day (execution matches its replay, the decay check at 90/182/395 days, its edge over
  holding its coins above its backtest's 5th percentile, model costs within 2x the
  backtest's); then 330 USDT, labelled not a proven edge, with live stop rules. `kestrel paper
  go-live` reports the gates (`kestrel.validation.golive`); `kestrel paper clear-flag`
  records why an early decay flag was a false alarm. No date, percentile, candidate or stake
  moves after a result is seen.
- **Risk-managed holding** is a separate category for a strategy that hasn't passed but
  Luke may run because it smooths the ride. It is labelled "not a proven edge" and never
  counts as a pass.
- **Decisions** (`research/decisions.toml`, one per strategy and market): `pursue` means
  carry on to paper trading, not "passed"; `watch`; `needs-shorting` (a hypothetical shorting study that passed: never traded until a
  licensed retail route exists); `drop` (final). Pursued (2026-11-16):
  trend-vol-target on BTC, ETH and SOL (each beat exposure-matched holding, failed luck and
  walk-forward, and passed its holdout), and btc-rotation-8
  (G1: passed a holdout year on unseen coins; fails luck and walk-forward on its own coins,
  2018-25, whose coin list is survivorship-biased). btc-regime-trend on ETH and SOL was
  pursued from 2026-11-16 (passed its confirmation on unsearched coins and every scorecard
  test but luck) and moved to watch on 2026-12-01 (Luke): it failed its holdout year on ten
  untouched coins (findings 49); its paper accounts keep running. The four pursued strategies in one account (pursued-mix,
  a quarter each) were pursued on 2026-12-03 (Luke; findings 58). The holdout is spent
  for BTC, ETH and SOL. A rejected *note* stays rejected; the decision file is the separate
  "what do we do with it" layer. A finished note closes as `validated` or `paper`.
- **Entry bar for a new idea.** Its note states who pays you and why (an economic reason,
  not a chart pattern), outside evidence (published or out-of-sample elsewhere), and how
  many runs it will use; if it is in a rejected family, the revival rule below. More
  history (2017+) is preferred to more ideas.
- **Published backtests (Luke, 2026-12-06).** When a note's outside evidence is a backtest
  on data we hold, before our own run it reproduces the published headline number on the
  paper's own period and market (pre-holdout data only; where the paper's period runs into
  the holdout, it stops at the holdout and says so). A mismatch is found and explained before
  our result, never after it. The note also reports the years after the paper was published
  apart from the rest: published edges shrink once known (McLean and Pontiff, 2016: about a
  quarter lower out of sample, about half lower after publication), so the post-publication
  years are the honest out-of-sample test of the paper. Both are information only, never a
  pass test and never a reason to change a setting; both runs are declared in the note's run
  count and are trials in the market's pool.
- **Rejected families (Luke, 2026-11-26).** A family is rejected by the record of how its
  members failed, not by its name: research/findings.md ("Rejected families") lists each,
  its notes and trials, and each member's failure mode:
  - *no edge before costs* (the effect isn't there);
  - *edge eaten by costs* (there before costs, gone after);
  - *below holding at the same exposure* (it earned, but only what holding less earns);
  - *failed out of sample* (in-sample edge, gone in walk-forward, confirmation or holdout);
  - *too weak to tell* (a positive edge after costs, not significant).
  A note may revive a rejected family only if, before any run on the data it will be judged
  on, it names the earlier note it revives, the failure mode it addresses (as the record
  states it: "eaten by costs" needs a recorded gross edge), and its one change, and says why
  that change follows from that mode (for example: "the 4h version's gross edge was eaten
  by costs; this runs daily at a sixth of the turnover"). Retuning a setting is not a
  change. "No edge before costs" can't be fixed by lower costs, and "failed out of sample"
  isn't fixed by new settings: both need a different who-pays story, which makes it a new
  idea under the full entry bar. "Too weak to tell" is addressed by more data (more coins
  or earlier history), never by a new setting. More than one change is a new idea, not a
  revival. Each failure mode of a family may be revived once; a second attempt needs a
  different mode or a different who-pays story. The family's history is disclosed in the
  note, its runs are trials in the same pool, and the family stays rejected when it fails.
- **Trials.** Every setting tried counts (`kestrel.validation.log`, `data/validation/`).
  Runs in the exploration half are not trials (see Exploration experiment).
  863 trials by 2026-11-21 (robustness and walk-forward grids count every setting), luck
  bar Sharpe 2.28; the Research tab shows how it moved. The bar depends on how spread out
  the trials' Sharpes are as well as their number, so very bad strategies raise it too.
  An unchanged setup saved again under a newer note version is a new trial (the version is
  in the trial key), so `kestrel backtest` refuses it without `--as-new-trial` and the API
  refuses it (findings 33). Confirmation runs have their own pool. It may be that nothing passes; that is an
  acceptable result. Scripts reading runs use `RunStore("data")` (it adds `runs/`).
- **Exploration experiment (started 2026-11-16, kept after round 1; Luke's call;
  revert by deleting this section and its line under Trials).**
  The coins in research/exploration/split.toml are split, fixed before any look:
  - Exploration half: anything goes (grid searches, mining, machine learning,
    overfitting). Runs are saved apart (data/exploration/), are not trials, and are
    never evidence: nothing found there is a result.
  - Confirmation half: locked like the holdout. The engine refuses it except
    through a frozen confirmation note.
  - At most 3 ideas graduate, each as a frozen note with its exact rule and a
    who-pays story (outside evidence not required; a rejected family is allowed
    but disclosed). Each is run once on the confirmation half under the full
    scorecard, with its own trial count (only confirmation trials), not the main
    luck bar.
  - Pre-registered test of the method: it works if at least one graduate beats
    holding at the same exposure on most confirmation coins and passes walk-forward.
  - One round only. Then Luke decides: keep the method, or revert. Round 1 (2026-11-16):
    btc-regime-trend PASSED (83% of coins, 55% of windows), crash-rebound FAILED; Luke
    kept the method. The confirmation half is now spent: a second round needs fresh,
    unsearched data (new listings, or time going forward) and its own split.
  - The holdout rule is unchanged: a graduate that passes still needs its own
    holdout test before it could be pursued.
- **Keeping a passed rule private (Luke, 2026-11-24; fixed before any strategy has
  passed).** The research is public, and everything up to this date stays public. A
  strategy's exact rule may be held back only once it has passed the full scorecard, luck
  included, and then its paper test. Then its rule, code and settings move to a private
  repository. What stays public, always: that it exists, its family and who-pays story,
  every scorecard result, its trial count, its holdout and paper record, and a plain line
  saying the rule is held back. Only the rule is ever held back, never a result. Failures
  are never hidden, so the public record has no survivorship. Its trials still count in its
  market's pool, so every luck bar stays honest. Holding back is decided by this rule, not
  case by case after seeing a result.
- **Don't rescue a strategy by tuning.** A setting chosen after seeing results is a new
  trial. A genuinely new reason means a new note version, and its runs count.
- **Markets on the dashboard (Luke, 2026-11-23).** A switcher in the top bar (All, Crypto,
  Forex, Index CFDs, Futures parked) filters Research, Strategies and Backtests; pages built
  for crypto only say so under another market. A strategy's market is read from its key
  (`kestrel.markets`: `fx:` is forex, `ix:` index CFDs; a study by its registered
  command), never written twice. The Research tab's grid lays
  families against markets, each column with its own luck bar and every pool's total; a
  good cell nobody predicted is a lead for a new note, never a finding.
- **Trial pools: one per market (Luke, 2026-11-23).** Crypto (every trial up to now),
  forex, and futures each have their own trial log and luck bar; a pass is judged only
  against its own pool. Fixed before any forex or futures result; pools are never merged
  or split after a look. Index CFDs (2026-12-07) have their own pool too, fixed before any
  index result. Every report of a luck bar also states the total trials across all pools. An idea carried over from crypto (trend-vol-target, say) is a new trial in
  the new pool, and its note says where its shape came from.
- **Forex holdout starts 2023-01-01 00:00 UTC (fixed, pre-registered 2026-11-23 before any
  forex data was ingested; never move it).** Research uses forex data before it. Disclosed:
  trend-vol-target already ran on Binance's EURUSDT and GBPUSDT (2020-01 to 2025-10, Sharpe
  -0.68 and -0.88, dropped), so EUR/USD and GBP/USD from 2023 have been seen once by a trend
  rule. A forex holdout verdict for a trend strategy is reported with and without those two
  pairs, and must pass both ways. Universe fixed now: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD,
  AUDUSD, NZDUSD, EURGBP, EURJPY, GBPJPY; adding a pair later is a note, never a rescue.
- **Index CFD holdout starts 2025-01-01 00:00 UTC (fixed, pre-registered 2026-12-07 before
  any index data was ingested; never move it).** Only four candles' timestamps were read
  first, to confirm the instruments and that their 5-minute history starts in 2005.
  Research uses index data before it. Universe fixed now: Nasdaq 100, S&P 500, Dow, Russell
  2000 (OANDA's NAS100_USD, SPX500_USD, US30_USD, US2000_USD); adding one later is a note,
  never a rescue. Disclosed: published backtests (a viewer's and a video's) have already
  read 2020 to 2026-11 on all four with one intraday trend rule, so for any rule shaped
  like it those years are seen; 2005-2019 is unseen by them, and is where such a rule is
  judged.
- **Forward records (Luke, 2026-12-07).** Sessions after a note's freeze, never read by
  anyone before it, are a forward record, not a holdout: a frozen note may run its rule on
  them without trading (no account, no orders). The holdout before the freeze stays as it
  is, unspent; the note reads it only as indicator warm-up. The note fixes its checkpoints
  by session count before any forward data exists, fetches and computes nothing before a
  checkpoint, and stores its candles apart from the research store. First:
  a-forward-record-of-the-nasdaq-intraday-rule (`kestrel ix-study forward`,
  `kestrel.studies.nasdaq_forward`).
- **Holdout starts 2025-11-01 00:00 UTC (fixed, pre-registered 2026-10-31).** All
  research, tuning and validation use data before it. The engine refuses holdout data
  without the CLI's explicit flag and logs every such run; the dashboard and API can never
  use it. Used once, for a final verdict on a finished strategy. Never move this date.
  The path for that verdict is `kestrel holdout-test` (`kestrel.validation.holdout`): a
  frozen note only, a warm-up before 2025-11, the holdout year scored against holding
  (returns at the same exposure in a falling year), recorded once per note in
  `data/holdout/`, never a trial.
- **Notes.** Research notes live in `research/strategies/<slug>/`. Backtesting a research
  strategy requires a frozen note; changes need a new version with a reason; rejection
  needs a reason and is final. `kestrel.research.run_target` is the one rule set for
  starting a backtest (CLI and API both call it). Strategy code lives in the repo, never
  in a browser editor. Pine Script export was rejected: a second implementation drifts.
- **Research assistant** (Claude, `claude-opus-5-5`) sees the note, code and conversation
  only, never results, metrics or the trial log. Never add a results tool or pass run data
  into `ResearchAssistant.reply`.
- **Indicators** (`kestrel.indicators`): one tested implementation each; new strategies
  use them rather than their own copies. The dashboard draws a fixed menu (`PRESETS`) at
  textbook settings. No UI to change lengths and no automatic combination search.

## Engine decisions
Agreed decisions; changed only for a stated reason.
- **Engine currency is USDT** (Binance spot quote). The dashboard converts to A$ for
  display only.
- **No-trade band: 2% of equity** (`kestrel.toml`). Only rebalance when a target differs
  from the position by more than the band; report how often it suppressed a trade.
- **Benchmark: buy-and-hold of the same market** over the same period, paying one entry's
  costs, plus the same market at the strategy's average exposure. Labels name the actual
  asset (`BacktestResult.asset`, `heldAsset()`); never hard-code "BTC". Universe
  strategies are judged against the `large-basket` control, never just BTC; a strategy over a
  fixed coin list against those coins held equally (G1: `own-8-basket`).
- **Warm-up (2026-11-26, findings 33):** a backtest's strategy reads up to 400 days of
  bars before its start (`kestrel.backtest.warmup`), read only: the account opens with its
  cash at the start and trades from the next open, as holding does. On a coin listed after
  the start, scoring begins when the strategy's declared lookback (`StrategySpec.warmup`)
  has filled, and holding is scored over the same days. A robustness grid scores every
  setting and holding over the same days. Runs saved before then read no history. A new
  research strategy must declare its warm-up (`tests/test_warmup.py`).
- **Backtest conventions:** decide at bar t's close, fill at bar t+1's open; annualise
  with 365 days; risk-free rate 0; returns measured daily at 00:00 UTC; engine parity is
  tested on a large account (the vectorised engine can't model minimums). Keep the
  fractional-weights parity case: it catches drift bugs.
- **Forex engine** (`kestrel.backtest.fx_engine`, P6, 2026-11-23): its own engine, so
  shorting and leverage never touch the crypto engine the paper accounts use. Signed
  weights per pair, gross at most `[fx] max_gross_leverage`; fills at the bid/ask from the
  data; marks at the mid; financing per calendar night (rate difference less
  `financing_markup_pct`, 1.0% measured from OANDA, both sides; rates are an input, never
  defaulted: `kestrel.data.rates`, OECD 3-month interbank, the month's own rate for
  charging, `known_rate` (month before last) for any decision); P&L in AUD
  through the pairs' own mids; a holiday is neither traded nor marked; a wipe-out stops
  the run. Parity-tested against the crypto engine (long only, unlevered). Weekend candles
  are dropped (`fx.trading_days`, Luke's decision 2026-11-23). Forex strategies have `fx:`
  keys (`kestrel.fx_strategy`, lookahead-checked like crypto's) and run only through
  `kestrel fx-backtest` from a frozen note; runs live in `data/fx/runs/` (never with crypto
  runs), metrics on calendar days (equity carried over weekends) so annualising stays 365,
  and count in the forex pool (`validation.deflated.pool_of`).
- **Stops and sizing:** intrabar stop/target exits from the bar's high/low, the stop
  assumed first when a bar touches both; size = risk% x equity / stop distance, capped at
  100%; results in R. Bracket strategies may emit an `exit` column and a null target, and
  a `limit` with `valid_bars` for a resting buy limit (fills when a bar reaches it, at the
  open if it opens below; on its fill bar only the stop can end the trade). A fixed R:R
  exit is a hypothesis to test, not an edge.
- **Universe:** `kestrel.data.universe` reads every USDT pair, delisted ones included.
  Binance reuses symbols (LUNAUSDT is two coins), so `kestrel.data.panel` numbers each
  coin's unbroken histories and nothing is computed across a gap (one-coin runs too, from 2026-11-26: the
  engines refuse bars with a day or more missing, naming the histories, and `kestrel
  confirm` runs a coin with a gap on its latest history; a shorter outage, such as
  Binance's 8 hours on 2020-02-19, is not a gap; findings 31). Each coin without its own
  `[instruments]` entry pays a half-spread band set by its 30-day median daily volume
  (`kestrel.backtest.spread`, `[universe] spread_tiers`; on sub-daily bars, the complete
  days before; Abdi-Ranaldo was tried and dropped as too noisy). Tokenized stocks (AAPLBUSDT...,
  from June 2026) are excluded by Binance's `bStocks` product tag, read at ingest; delisted
  BUSDT pairs the live list can't classify are reported, not guessed.
- **Regimes** (`kestrel.regimes`): Gaussian HMM written here on numpy (no hmmlearn: its
  `predict`/`predict_proba` smooth over the whole sequence). Probabilities are always
  *filtered* (inputs up to t only); refitted monthly on the 4 years before, states sorted
  calmest first after every fit. Fixed `PRESET` (3 states; log return and log 20-day
  volatility). Other inputs are compared by out-of-sample log-likelihood, never by trading
  results. A strategy that trades on states needs its own note and the scorecard.
  `FAST_PRESET` is findings 23's 4h model (20 *bars* of volatility, a 1-year window, 3
  restarts), stored apart (`kestrel regimes <COIN> --interval 4h --save`, `data/regimes/4h/`)
  and read on daily bars as `regime_volatile_4h` (the 4h bar closing at the day's close).
- **Features** (`kestrel.data.features`: Fear & Greed, funding, BTC's close, the volatile
  regime, stablecoin supply) are joined on `open_time` and must be known by the bar's close.
- **Metrics.** Headline row, in order: return vs buy-and-hold of the same market · Sharpe
  with 95% CI and P(true SR > 0) · net expectancy per trade with 95% CI · max drawdown and
  longest time underwater · break-even vs actual cost (bps) · number of trades, warning
  when too few. The detail view (`kestrel.backtest.analysis`) covers returns, market
  exposure, costs, tails, profit per trade, block-bootstrap confidence, start dates, the
  blotter and an information-only AU tax view. CIs assume a single trial; say so. Max
  drawdown is a floor, not a forecast. Capacity is out of scope.

## Parked
- **Hypothetical shorting studies** (Luke, 2026-11-16) are allowed: frozen notes, counted
  trials, costed as a 2:1 CFD (spread plus financing) and as a Binance perp (funding). A
  result that would be pursue or watch is recorded as `needs-shorting`: never traded until
  a licensed retail route exists.
- **P5 perps.** Binance doesn't offer futures to Australian retail (licence cancelled April
  2023; Federal Court penalty reported March 2026); ASIC caps retail crypto CFD leverage at
  2:1. Revisit only if a spot strategy passes and shorting would clearly help. Never route
  around this via offshore exchanges or a wrong wholesale status.
  A licensed retail route exists since 2026 (OKX Australia Financial, AFSL 379035: USDT
  perps at up to 2x, over the counter); cash-and-carry, re-costed there, failed its holdout
  year (findings 64) and was dropped (Luke, 2026-12-05).
- **Multi-strategy portfolios.** Strategies emit target positions, never orders; an
  allocator would own the wallet and net orders before the `ExecutionVenue`. Every
  strategy/weight combination tried counts as a trial; weights come from a rule.
- **Settings page (P4+).** Only risk limits (audited edits) and exchange connection
  status. Live balances are read from the exchange. API keys stay in env vars or the
  keychain, never in the UI.
