// Plain logic behind the Backtests page: the verdict, the test-period wording and the
// chart's trade markers. Kept out of components so it can be tested directly.
import type { Concentration, Dataset, Decision, GradeStatus, HoldoutRecord, ResearchStatus, Scorecard, Study, RunDetail, RunSummary, StartDateRow, StrategyInfo, StrategyKind } from "./api";
import type { Tone } from "./components/ui";
import type { TradeMarker } from "./components/EquityChart";

export const usdt = (x: number, digits = 2) =>
  x.toLocaleString("en-AU", { minimumFractionDigits: digits, maximumFractionDigits: digits });

/** Signed money: "+1.63", "−440.08" (a true minus sign, not a hyphen). */
export const money = (x: number) => `${x >= 0 ? "+" : "−"}${usdt(Math.abs(x))}`;

/** How each kind of strategy is named in lists. A control is the plainer strategy a
 * research idea has to beat, so it is called a comparison. */
export const KIND_LABEL: Record<StrategyKind, string> = {
  benchmark: "benchmark",
  "engine-test": "engine test",
  research: "research",
  control: "comparison",
};

/** The dataset a form starts on: 4h, then daily, the horizons Kestrel trades (fees
 * dominate anything faster at this account size), else whatever exists. */
export function defaultDataset<T extends { interval: string }>(datasets: T[]): T | undefined {
  return datasets.find((d) => d.interval === "4h") ?? datasets.find((d) => d.interval === "1d") ?? datasets[0];
}

/** What a signals chart shows, when the range had more bars than are drawn. */
export function signalsCaption(start: string, end: string, drawn: number, total: number, firstTime?: number): string {
  if (drawn >= total || firstTime === undefined) return `${start} to ${end}. Research data stops before the holdout.`;
  const from = new Date(firstTime * 1000).toISOString().slice(0, 10);
  return `Signals computed on ${start} to ${end}; the most recent ${drawn.toLocaleString("en-AU")} of ${total.toLocaleString(
    "en-AU",
  )} bars are drawn (from ${from}). Research data stops before the holdout.`;
}

/** Where a research idea stands, in the order it moves through. */
export const RESEARCH_STATUS: Record<ResearchStatus, { tone: Tone; label: string }> = {
  idea: { tone: "neutral", label: "Idea" },
  specified: { tone: "info", label: "Frozen" },
  backtested: { tone: "info", label: "Backtested" },
  validated: { tone: "ok", label: "Validated" },
  paper: { tone: "ok", label: "Paper" },
  live: { tone: "ok", label: "Live" },
  rejected: { tone: "bad", label: "Rejected" },
};

export type VerdictTone = "ok" | "warn" | "bad" | "neutral";

export interface Verdict {
  tone: VerdictTone;
  headline: string;
  /** Whether the result can be trusted yet. */
  trust: string;
  profit: number;
  btcProfit: number;
  vsBtc: number;
  isBenchmark: boolean;
  trades: number;
  wins: number;
}

/** What the benchmark holds: the symbol without its quote currency (ETHUSDT -> ETH).
 * Every run is compared with buy-and-hold of its own market, not always BTC. */
export function heldAsset(r: { symbol: string; account_currency: string; benchmark_symbol?: string | null }): string {
  const cur = r.account_currency;
  const held = r.benchmark_symbol ?? r.symbol;
  return cur && held.endsWith(cur) ? held.slice(0, -cur.length) : held;
}

/** The market a cross-sectional strategy runs on: every coin in the stored universe. */
export const UNIVERSE = "UNIVERSE";

/** "All coins 1d" for a cross-sectional run, else "BTCUSDT 4h". */
/** How a non-Binance venue is named beside a market (kestrel.data.coinbase). */
const VENUES: Record<string, string> = { coinbase: "Coinbase, before Binance" };

export function marketLabel(r: {
  symbol: string;
  interval: string;
  universe_coins?: number | null;
  venue?: string;
}): string {
  if (r.venue && r.venue !== "binance") return `${r.symbol} ${r.interval} · ${VENUES[r.venue] ?? r.venue}`;
  if (r.symbol !== UNIVERSE) return `${r.symbol} ${r.interval}`;
  return `All coins${r.universe_coins ? ` (${r.universe_coins})` : ""} ${r.interval}`;
}

/** The markets a strategy can run on. A cross-sectional strategy runs on the whole
 * universe of daily bars, dated by BTC's daily history (its benchmark); one-market
 * strategies run on any stored dataset. */
export function marketsFor(impl: Pick<StrategyInfo, "universe"> | undefined, datasets: Dataset[]): Dataset[] {
  if (!impl?.universe) return datasets;
  const btc = datasets.find((d) => d.symbol === "BTCUSDT" && d.interval === "1d");
  return btc ? [{ ...btc, symbol: UNIVERSE }] : [];
}

/** Did it make money, did it beat holding the same market, and can it be trusted? */
export function verdict(r: RunDetail): Verdict {
  const m = r.metrics;
  const start = Number(r.initial_cash);
  const profit = m.final_equity - start;
  const btcProfit = r.benchmark_metrics.final_equity - start;
  const vsBtc = profit - btcProfit;
  const isBenchmark = r.strategy === "buy-and-hold";
  const cur = r.account_currency;
  const asset = heldAsset(r);
  const trades = r.style === "brackets" ? (m.round_trips ?? 0) : m.trades;
  const wins = r.trades.filter((t) => t.r_multiple > 0).length;

  let tone: VerdictTone;
  let headline: string;
  if (isBenchmark) {
    tone = "neutral";
    headline = `The benchmark: simply holding ${asset} ${profit >= 0 ? "made" : "lost"} ${usdt(Math.abs(profit))} ${cur}.`;
  } else if (profit <= 0) {
    tone = "bad";
    headline = `Lost money: ${usdt(Math.abs(profit))} ${cur} down after costs.`;
  } else if (vsBtc < 0) {
    tone = "warn";
    headline = `Made money, but less than just holding ${asset} (${usdt(btcProfit)} ${cur}).`;
  } else {
    tone = "ok";
    headline = `Beat holding ${asset} by ${usdt(vsBtc)} ${cur} after costs.`;
  }

  let trust: string;
  if (isBenchmark) {
    // One buy is the whole strategy, so "too few trades" doesn't apply.
    trust = `The bar every strategy on ${asset} has to clear, after the same costs on the same bars.`;
  } else if (m.few_trades) {
    trust = `Only ${trades} trade${trades === 1 ? "" : "s"}: too few to tell skill from luck. Aim for 30 or more.`;
  } else if (m.psr === null) {
    trust = "Equity never moved, so there's nothing to measure.";
  } else {
    // PSR is the confidence that the true Sharpe is above zero, from this one sample;
    // it is not corrected for the number of variants tried (that is P3's deflated Sharpe).
    const conf = `${Math.round(m.psr * 100)}% confidence the true Sharpe is above zero`;
    if (m.psr >= 0.95) trust = `Statistically convincing: ${conf}, before correcting for variants tried.`;
    else if (m.psr >= 0.8) trust = `Promising but not proven: ${conf}.`;
    else trust = `Not convincing: only ${conf}. This could easily be luck.`;
    trust += deflatedNote(r);
  }
  return { tone, headline, trust, profit, btcProfit, vsBtc, isBenchmark, trades, wins };
}

/** "3 years 10 months", "7 months", "12 days". */
export function span(startIso: string, endIso: string): string {
  const days = (new Date(endIso).getTime() - new Date(startIso).getTime()) / 86_400_000;
  if (days < 60) return `${Math.round(days)} days`;
  let years = Math.floor(days / 365.25);
  let months = Math.round((days - years * 365.25) / 30.44);
  if (months === 12) {
    years += 1;
    months = 0;
  }
  const parts = [years && `${years} year${years === 1 ? "" : "s"}`, months && `${months} month${months === 1 ? "" : "s"}`];
  return parts.filter(Boolean).join(" ");
}

/** How long paper trading must run before a Sharpe like this one is credible. */
export function trackRecord(days: number | null): string {
  if (days === null) return "Never, at this Sharpe";
  const years = days / 365;
  if (years > 50) return "More than 50 years";
  if (years >= 1) return `About ${years.toFixed(1)} years`;
  const months = Math.max(1, Math.round(days / 30.44));
  return `About ${months} month${months === 1 ? "" : "s"}`;
}

/** Whether costs could rise before the edge disappears, in plain words. */
export function costHeadroom(breakEven: number | null, paying: number | null): string {
  if (breakEven === null || paying === null) return "No trades, so no costs to compare.";
  if (breakEven <= paying) return "No room: costs already exceed the edge.";
  const ratio = breakEven / Math.max(paying, 1e-9);
  return ratio >= 3 ? `Robust: costs could rise ${ratio.toFixed(0)}x before the edge is gone.` : `Fragile: costs could only rise ${ratio.toFixed(1)}x before the edge is gone.`;
}

/** Labels beyond this many trades overlap into noise; colour still shows each result. */
export const MAX_LABELLED_TRADES = 20;

/** Beyond this many markers the arrows cover the equity line; the trade list has them all. */
export const MAX_MARKED_TRADES = 150;

/** Exits coloured (and, when few, labelled) by result for bracket runs; buys and sells
 * for weight runs. */
export function tradeMarkers(r: RunDetail): TradeMarker[] {
  const epoch = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);
  if (tooManyToMark(r)) return [];
  if (r.style === "brackets") {
    const labelled = r.trades.length <= MAX_LABELLED_TRADES;
    return r.trades.flatMap((t): TradeMarker[] => [
      { time: epoch(t.entry_time), side: "buy" },
      {
        time: epoch(t.exit_time),
        side: "sell",
        good: t.r_multiple > 0,
        label: labelled ? `${t.r_multiple >= 0 ? "+" : ""}${t.r_multiple.toFixed(1)}R` : undefined,
      },
    ]);
  }
  return r.fills.map((f) => ({ time: epoch(f.time), side: f.side }));
}

export function tooManyToMark(r: RunDetail): boolean {
  return (r.style === "brackets" ? r.trades.length : r.fills.length / 2) > MAX_MARKED_TRADES;
}

/** What a run was: a logged trial of a research note, or which kind of strategy. */
export function runRole(r: Pick<RunSummary, "research" | "strategy_kind">): string {
  return r.research ? `trial of ${r.research.slug} v${r.research.version}` : KIND_LABEL[r.strategy_kind];
}

/** "swing_bars=3 target_r=4", or "default parameters" when there are none. */
export function paramsText(params: Record<string, number>): string {
  const entries = Object.entries(params);
  return entries.length ? entries.map(([k, v]) => `${k}=${v}`).join(" ") : "no parameters";
}

/** Trades for the summary: round trips for bracket runs, fills (orders) otherwise. */
export function tradeCount(r: Pick<RunSummary, "style" | "metrics">): number {
  return r.style === "brackets" ? (r.metrics.round_trips ?? 0) : r.metrics.trades;
}

/** Too few trades to trust per-trade statistics. Never said of the benchmark, whose one
 * buy is the whole strategy. */
export function fewTrades(r: Pick<RunSummary, "strategy" | "metrics">): boolean {
  return r.metrics.few_trades && r.strategy !== "buy-and-hold";
}

export type RunSortKey = "profit" | "vsHold" | "sharpe" | "drawdown" | "trades" | "saved";

export interface RunSort {
  key: RunSortKey;
  dir: "desc" | "asc";
}

export const DEFAULT_RUN_SORT: RunSort = { key: "saved", dir: "desc" };

/** The number a runs-table column sorts by; null when the run has none. Profit sorts by
 * return, not cash, so runs with different starting cash compare fairly. */
function sortValue(r: RunSummary, key: RunSortKey): number | null {
  const m = r.metrics;
  switch (key) {
    case "profit":
      return m.total_return;
    case "vsHold":
      // The benchmark against itself is not a result.
      return r.strategy === "buy-and-hold" ? null : m.total_return - r.benchmark_metrics.total_return;
    case "sharpe":
      return m.sharpe;
    case "drawdown":
      return m.max_drawdown; // negative: the shallowest drawdown is the largest value
    case "trades":
      return tradeCount(r);
    case "saved":
      return new Date(r.created_at).getTime();
  }
}

/** Sorted copy of the runs. Descending puts the best first in every column; runs with no
 * value go last either way. Ties keep their existing order. */
export function sortRuns(runs: RunSummary[], sort: RunSort): RunSummary[] {
  const sign = sort.dir === "desc" ? -1 : 1;
  return [...runs].sort((a, b) => {
    const x = sortValue(a, sort.key);
    const y = sortValue(b, sort.key);
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
    return sign * (x - y);
  });
}

/** Clicking a column: a new column sorts best first; the same column flips direction. */
export function nextSort(current: RunSort, key: RunSortKey): RunSort {
  return current.key === key ? { key, dir: current.dir === "desc" ? "asc" : "desc" } : { key, dir: "desc" };
}

/** The universe spread bands in words: "1 bp over 500M a day, 3 bps over 100M a day, …, else 15 bps". */
export function spreadBands(tiers: [number, number][]): string {
  const bps = (b: number) => `${b} bp${b === 1 ? "" : "s"}`;
  const short = (v: number) => (v >= 1e9 ? `${v / 1e9}B` : `${v / 1e6}M`);
  return tiers.map(([v, b]) => (v > 0 ? `${bps(b)} over ${short(v)} a day` : `else ${bps(b)}`)).join(", ");
}

/** " After 31 strategies tried, 4% chance it beats the best of them by luck." */
export function deflatedNote(r: Pick<RunSummary, "deflated_sharpe" | "deflated_trials">): string {
  if (r.deflated_sharpe == null || !r.deflated_trials || r.deflated_trials < 2) return "";
  return ` After ${r.deflated_trials} strategies tried: ${Math.round(r.deflated_sharpe * 100)}% chance it beats the best of them by luck.`;
}

/** How a validation study's verdict reads: passed, failed, or nothing to test. */
export function studyTone(verdict: string): Tone {
  if (verdict === "ROBUST" || verdict === "SURVIVES" || verdict === "BEATS RANDOM" || verdict === "BEATS RANDOM TIMING" || verdict === "PASS")
    return "ok";
  if (verdict === "NO EDGE" || verdict === "NO TRADES") return "neutral";
  return "bad";
}

const STUDY_KINDS: Record<Study["kind"], string> = {
  robustness: "Robustness",
  "walk-forward": "Walk-forward",
  "random-entry": "Random-entry control",
  "random-timing": "Random-timing control",
  confirmation: "Confirmation run",
};

/** "Robustness of channel-breakout" / "Walk-forward of ma-trend". */
export function studyTitle(s: Pick<Study, "kind" | "strategy">): string {
  return `${STUDY_KINDS[s.kind]} of ${s.strategy}`;
}

/** Pursue, watch or drop, as shown. Dropped is grey, not red: dropping a failed idea is
 * the system working, not an alarm. */
export const DECISION: Record<Decision["decision"], { tone: Tone; label: string }> = {
  pursue: { tone: "ok", label: "Pursue" },
  watch: { tone: "info", label: "Watch" },
  "needs-shorting": { tone: "warn", label: "Needs shorting" },
  drop: { tone: "neutral", label: "Drop" },
};

/** Split a list into what is still live and what is closed (rejected ideas, dropped
 * strategies), each keeping its order. Closed items stay as evidence, folded away. */
export function splitClosed<T>(items: T[], isClosed: (item: T) => boolean): { live: T[]; closed: T[] } {
  return { live: items.filter((i) => !isClosed(i)), closed: items.filter(isClosed) };
}

/** "1 year", "2 years". */
export const windowLabel = (days: number) => {
  const years = Math.round(days / 365);
  return `${years} year${years === 1 ? "" : "s"}`;
};

/** One line on how a strategy fares against holding from any start date, from the longest
 * window the run is long enough for; null when it is too short for any. */
export function startDateVerdict(rows: StartDateRow[]): string | null {
  const usable = rows.filter((r) => r.windows > 0 && r.sharpe !== null);
  const r = usable[usable.length - 1];
  if (!r) return null;
  const p = (x: number | null) => `${Math.round((x ?? 0) * 100)}%`;
  return (
    `Started on any of ${r.windows} dates and held for ${windowLabel(r.window_days)}, it beat holding on ` +
    `Sharpe from ${p(r.sharpe)} of them, on drawdown from ${p(r.drawdown)} and on return from ${p(r.total_return)}.`
  );
}

/** The luck bar in words: what a backtest Sharpe must beat after this many trials. */
export function luckBar(trials: number, expectedMax: number): string {
  if (trials < 2) return "No trials logged yet, so there is no luck bar to beat.";
  return `${trials.toLocaleString("en-AU")} trials so far: a backtest Sharpe has to beat about ${expectedMax.toFixed(2)} before it stands out from luck.`;
}

/** Beside the crypto bar: how many trials every pool holds (one pool per market). */
export function poolsNote(pools: Record<string, number> | undefined, all: number | undefined): string {
  if (!pools || all === undefined) return "crypto pool";
  const forex = pools.forex ?? 0;
  return `crypto pool; ${all.toLocaleString("en-AU")} across all pools${forex ? ` (forex ${forex})` : ""}`;
}

export const GRADE: Record<GradeStatus, { tone: Tone; label: string }> = {
  pass: { tone: "ok", label: "Pass" },
  fail: { tone: "bad", label: "Fail" },
  "not run": { tone: "neutral", label: "Not run" },
  "n/a": { tone: "neutral", label: "Doesn't apply" },
};

/** The scorecard's verdict in one sentence, naming the tests that failed or didn't run. */
export function scorecardHeadline(card: Scorecard): { tone: Tone; text: string } {
  const named = (status: GradeStatus) =>
    card.grades.filter((g) => g.status === status).map((g) => g.name.toLowerCase());
  const list = (names: string[]) =>
    names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  if (card.verdict === "pass") return { tone: "ok", text: "Passes every test that applies." };
  const missing = named("not run");
  const pending = missing.length ? ` Not yet run: ${list(missing)}.` : "";
  if (card.verdict === "fail") {
    const failed = named("fail");
    return {
      tone: "bad",
      text: `Fails ${failed.length === 1 ? "one test" : `${failed.length} tests`}: ${list(failed)}.${pending}`,
    };
  }
  return { tone: "warn", text: `Passes every test run so far.${pending}` };
}

/** What's stored, in one short line: the main markets by name, the rest counted. The coin
 * universe adds hundreds of symbols, so listing them all would swamp the Overview. */
export function datasetsLine(symbols: string[], intervals: string[], shown = 3): string {
  if (!symbols.length) return "Ingest a dataset to begin";
  const majors = ["BTCUSDT", "ETHUSDT", "SOLUSDT"];
  const ordered = [...majors.filter((m) => symbols.includes(m)), ...symbols.filter((s) => !majors.includes(s)).sort()];
  const names = ordered.slice(0, shown).join(", ");
  const rest = ordered.length - shown;
  const coins = rest > 0 ? `${names} and ${rest.toLocaleString("en-AU")} more` : names;
  return `${coins} at ${intervals.join(", ")}`;
}

const signedPct = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(1)}%`;

/** How a holdout test judged the edge, in the terms its note fixed: Sharpe against holding
 * in a rising year; return against holding at the same exposure in a falling one. */
export function holdoutEdge(r: HoldoutRecord): string {
  if (r.falling_year) {
    return `${signedPct(r.mine.total_return)} vs ${signedPct(r.matched_return)} for holding at its ${Math.round(r.exposure * 100)}% exposure`;
  }
  const sr = (x: number | null) => (x === null ? "n/a" : x.toFixed(2));
  return `Sharpe ${sr(r.mine.sharpe)} vs ${sr(r.held.sharpe)} for holding`;
}

/** A cost gate verdict's colour: carrying the costs is good, failing is bad. */
export function gateTone(verdict: string): VerdictTone {
  if (verdict === "CARRIES") return "ok";
  if (verdict === "MARGINAL") return "warn";
  if (verdict === "FAILS") return "bad";
  return "neutral";
}

const GATE_SETUPS: Record<string, string> = {
  fvg: "S2: a change of character, then a fair value gap",
  "order-flow": "Order flow Model 2: a failed breakdown back to the point of control",
};

/** What a saved cost gate measured, in words. */
export function gateSetupName(setup: string): string {
  return GATE_SETUPS[setup] ?? setup;
}

/** A cost gate's identity: its setup and bar size (two setups can share a bar size). */
export function gateKey(gate: { setup: string; interval: string }): string {
  return `${gate.setup}-${gate.interval}`;
}

/** Whether any row names its own target, so the table needs that column. */
export function hasOwnTarget(rows: { target_r: number | null }[]): boolean {
  return rows.some((r) => r.target_r !== null && r.target_r !== undefined);
}

/** A break-even win rate: "30%", or "never" when even winning every trade can't cover costs. */
export function breakEvenLabel(rate: number | null): string {
  if (rate === null) return "–";
  return rate >= 1 ? "never" : `${Math.round(rate * 100)}%`;
}

/** "-48% in the test; median -41%, 1 in 20 worse than -63%": the backtest's drawdown beside
 * the same days reshuffled in blocks. */
export function drawdownPaths(paths: number[], actual: number): string {
  const p = (x: number) => `${Math.round(x * 100)}%`;
  const [mid, bad] = paths;
  if (mid === undefined || bad === undefined) return "n/a";
  return `${p(actual)} in the test; median ${p(mid)}, 1 in 20 worse than ${p(bad)}`;
}

/** The newest ``limit`` items (already newest first) and the rest, for a table that
 * shows only its latest rows until asked. */
export function newestFirst<T>(items: T[], limit: number): { shown: T[]; older: T[] } {
  return { shown: items.slice(0, limit), older: items.slice(limit) };
}

/** How many strategies the "Most promising" panel shows. */
export const PROMISING = 5; // Luke, 2026-12-01 (was 3)

/** The strategies closest to passing, by a fixed rule rather than by hand: among research
 * runs (not on the holdout) whose Sharpe beat holding the same market, each strategy's best
 * deflated Sharpe, highest first. Its label (pursue, watch, drop) doesn't matter: these are
 * the ideas worth revisiting, not proven ones. */
export function mostPromising(runs: RunSummary[], n = PROMISING): RunSummary[] {
  const best = new Map<string, RunSummary>();
  for (const r of runs) {
    const mine = r.metrics.sharpe;
    const held = r.benchmark_metrics.sharpe;
    if (r.research == null || r.used_holdout || r.deflated_sharpe == null) continue;
    if (mine == null || held == null || mine <= held) continue;
    const seen = best.get(r.strategy);
    if (!seen || (seen.deflated_sharpe ?? 0) < r.deflated_sharpe) best.set(r.strategy, r);
  }
  return [...best.values()].sort((a, b) => (b.deflated_sharpe ?? 0) - (a.deflated_sharpe ?? 0)).slice(0, n);
}

/** A note whose work is finished: rejected (its test failed) or validated (it passed).
 * Both are kept as evidence and folded away, so the pages show what is still live. */
export const isSettled = (status: ResearchStatus) => status === "rejected" || status === "validated";

const DECISION_RANK: Record<Decision["decision"], number> = {
  pursue: 0,
  watch: 1,
  "needs-shorting": 2,
  drop: 3,
};

/** One strategy's decisions across the markets it was tested on. */
export interface StrategyDecisions {
  strategy: string;
  /** The name on its best-ranked, most recent decision. */
  name: string;
  /** Its best decision on any market: pursue over watch over drop. */
  decision: Decision["decision"];
  /** Markets still pursued or watched, best first. */
  live: Decision[];
  /** Markets it was dropped on. */
  dropped: Decision[];
}

/** Decisions grouped by strategy, so the same rule on several coins is one entry; groups
 * ordered by their best decision, then by when last decided (newest first). */
export function groupDecisions(decisions: Decision[]): StrategyDecisions[] {
  const by = new Map<string, Decision[]>();
  for (const d of decisions) by.set(d.strategy, [...(by.get(d.strategy) ?? []), d]);
  const groups = [...by.entries()].map(([strategy, ds]) => {
    const ranked = [...ds].sort(
      (a, b) =>
        DECISION_RANK[a.decision] - DECISION_RANK[b.decision] ||
        b.decided.localeCompare(a.decided) ||
        a.market.localeCompare(b.market),
    );
    const best = ranked[0]!;
    return {
      strategy,
      name: best.name,
      decision: best.decision,
      live: ranked.filter((d) => d.decision !== "drop"),
      dropped: ranked.filter((d) => d.decision === "drop"),
      newest: ds.reduce((m, d) => (d.decided > m ? d.decided : m), ""),
    };
  });
  groups.sort(
    (a, b) => DECISION_RANK[a.decision] - DECISION_RANK[b.decision] || b.newest.localeCompare(a.newest),
  );
  return groups.map(({ newest: _newest, ...g }) => g);
}

/** "BTCUSDT 1d" -> "BTC 1d"; anything else is shown as it is. */
export function shortMarket(market: string): string {
  return market.replace(/^([A-Z0-9]+)USDT\b/, "$1");
}

const signed0 = (x: number) => `${x >= 0 ? "+" : "\u2212"}${Math.abs(x * 100).toFixed(0)}%`;

/** How much of a run's return its best days and best year carry, beside holding's, as
 * ledger rows. Empty when the run is too short (or saved without its equity). */
export function concentrationRows(
  c: Concentration | null | undefined,
  hold: Concentration | null | undefined,
): [string, string][] {
  if (!c) return [];
  const beside = (mine: number | null, held: number | null | undefined) =>
    mine === null ? null : `${signed0(mine)}${held === null || held === undefined ? "" : ` (holding ${signed0(held)})`}`;
  const rows: [string, string][] = [];
  const days = beside(c.without_top_days, hold?.without_top_days);
  if (days) rows.push([`Return without its ${c.top_days} best days`, days]);
  const year = beside(c.without_best_year, hold?.without_best_year);
  if (year && c.best_year !== null && c.best_year_return !== null) {
    rows.push([`Return without ${c.best_year}, its best year (${signed0(c.best_year_return)})`, year]);
  }
  return rows;
}

/** How a run was warmed up (kestrel.backtest.warmup): the history its strategy read before
 * the first scored day, and a later scored start on a coin listed too late for the lookback. */
export function warmupLabel(r: Pick<RunSummary, "start" | "scored_from" | "history_from">): string {
  if (r.scored_from === undefined) return "read no history before its start (saved before 2026-11-26)";
  const day = (iso: string) => iso.slice(0, 10);
  const parts: string[] = [];
  if (r.scored_from && day(r.scored_from) > `${r.start}-01`) {
    parts.push(`scored from ${day(r.scored_from)}, when its lookback had filled`);
  }
  parts.push(r.history_from ? `strategy read history from ${day(r.history_from)}` : "no history before its start");
  return parts.join("; ");
}

/** A long reason cut at the last sentence end before `max` characters, and the rest; the
 * reason whole when it is short or has no sentence end in range. Decision reasons grow a
 * dated line with every re-check, so the Overview shows the start and opens the rest. */
export function reasonPreview(reason: string, max = 360): { head: string; rest: string } {
  if (reason.length <= max) return { head: reason, rest: "" };
  const cut = reason.lastIndexOf(". ", max);
  if (cut < max / 3) return { head: reason, rest: "" };
  return { head: reason.slice(0, cut + 1), rest: reason.slice(cut + 2) };
}
