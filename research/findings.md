# Findings

Kestrel has written 114 pre-registered research notes, most tested on Binance spot data (920 counted
crypto trials by 2026-12-01, luck bar Sharpe 2.29; 924 across all pools; plus an uncounted
exploration search). Nothing has passed the full scorecard: every survivor fails the luck
test once every trial is counted. Three strategies are being paper-traded as the forward
test, the second now on watch (a one-page summary: [docs/research-summary.md](../docs/research-summary.md)):

- **Trend following with volatility targeting** on BTC, ETH and SOL. It beat holding each
  coin at the same exposure over 2020-25 and passed the one-off holdout year on all three,
  but won only 2 of 7 out-of-sample windows (2 of 6 on SOL) and deflates to 28-59%.
- **The BTC regime rule** (hold a coin while BTC is above its 50-day average and the coin
  is rising, sized by volatility). It was found by searching one half of the altcoins and
  confirmed once on the other, unsearched half. On ETH and SOL it passes every scorecard
  test but luck. Both coins' holdout years were already spent; on ten untouched coins'
  holdout year it failed (findings 49): no better than holding at its exposure, and behind
  trend-vol-target. Its fully-in variant runs
  beside it as a forward test, not a pursue (findings 29, 44).
- **G1, a BTC-regime rotation** among 8 large coins (findings 15). It passed a holdout year
  on coins it had never seen, but fails luck and walk-forward on its own, survivorship-
  biased coin list.

**The working hypothesis (revised 2026-12-01, after findings 42-48).** What the record
supports, and what it has ruled out:

1. **One effect survives: being out of crypto while it trends down.** Every survivor is
   that bet (findings 16); its timing beats its own weights at random times (findings 28),
   and how it sizes matters little (findings 29, 44). It is real enough to paper-trade and
   not yet proven against the number of things tried. On the cleanest data left, the BTC
   regime rule did no more than step aside (findings 49), so trend-vol-target is the
   stronger form of the bet.
2. **Signals that predict how much a coin will move don't say which way.** The volatile
   regime, forced selling and crowded shorts all predict bigger moves, both ways (findings
   8, 32, 45); and the options market already charges for that, and more (findings 48).
3. **Crowded shorts in one coin are usually right.** Low funding picks worse coins
   (findings 14), lone crowded shorts lose to their matched coins, worst of all while the
   market rises (findings 45, 46); the one bullish slice was a single date (findings 47).
4. **Events are exits, not entries.** Delisting announcements, first perp listings and
   Binance's Monitoring Tag all mark coins that go on falling (findings 11, 18, 43); a
   long-only account can only step aside, and as shorts they were eaten by funding and
   squeezes.
5. **Being paid to carry a risk has worked; predicting direction mostly hasn't.** The one
   idea to pass every test is cash-and-carry (findings 17); option buyers paid sellers
   about 15% of the premium a week (findings 48). Both need instruments this account
   can't use.
6. **Altcoins as a class lose, and picking among them loses to a little BTC** (findings 5,
   14, 20, 39, 40); outside-the-price signals (news, attention, the Fed, liquidity,
   economic data) added nothing once the past week is known (findings 10, 22, 37, 41, 42).
7. **Slices of seen data rarely survive fresh data** (findings 38, 47); more history and
   time going forward are worth more than new ideas.

This document explains how the tests were run, what they found, where the process went
wrong, and what the results can't tell us.

The decision on each strategy is in `research/decisions.toml` (shown on the dashboard's
Overview). Each links to frozen research notes in `research/strategies/` holding the
hypothesis, rules and pass test, written down before the strategy saw market data.

## How the tests were run

- **Pre-registered.** Each idea was written up (hypothesis, rules, what would falsify it,
  its settings) and frozen before it was run. A note is never edited after a run; a change
  needs a new version with a reason, and its runs count as new trials.
- **Costs included.** Binance's 10 bp taker fee (7.5 bp with the BNB discount from 2026-11-15,
  which needs a BNB balance kept in the account; earlier results used 10), a half-spread (1 bp for BTC and ETH, wider
  for smaller coins) and square-root market impact on every fill.
  Orders above 1% of a bar's volume, or under Binance's 5 USDT minimum, are refused, as
  they would be live. A BTC round trip costs about 22 bp.
- **Realistic size.** A 330 USDT account (about A$500), the size this will trade with.
- **No lookahead.** Decisions use closed bars only and fill at the next bar's open.
  Strategies are checked by recomputing them on truncated histories: a value at bar t must
  not change when later bars are added.
- **A holdout nobody has looked at.** Data from 2025-11-01 was set aside on 2026-10-31,
  before any research, for one final test of a finished strategy. Everything here uses data
  before it, mostly 2020-01 to 2025-10, with some ideas retested on 2017-19.
- **Every trial counted.** 805 distinct settings had been tried by 2026-11-16, including
  every setting of the robustness and walk-forward grids. With that many, the best backtest
  Sharpe you would expect from luck alone is about 2.29 (it was 1.45 at 172 trials). The
  deflated Sharpe (Bailey and López de Prado) measures each result against that bar,
  allowing for skew and fat tails. The bar rises with every trial, so a deflated Sharpe is
  only true as of its date: at 880 trials (2026-11-26, bar 2.28) every strategy on paper
  deflates to 0-9% (trend-vol-target 0%, 1%, 4% on BTC, ETH, SOL; the BTC regime rule 1%
  and 9% on ETH and SOL; G1 1%). Figures quoted below are as of when each was measured.
- **Search, then confirm.** Since 2026-11-16, ideas can also be searched freely on one half
  of the altcoins, uncounted and never evidence, and a few graduates run once on the other,
  locked half under a test fixed in advance, with their own trial count.
- **Costs checked before building.** A minute-chart idea first goes through a cost gate:
  how wide its stops are against a 22 bp round trip, in R, measured without looking at
  outcomes. A bracket strategy must also beat random entries with the same stops, targets
  and sizing, so a 4R-win/1R-loss payoff shape can't pass as an edge.
- **A fair benchmark.** Every result is compared with holding the same coin, and with
  holding it at the strategy's average exposure (rebalanced daily, without costs). Being in
  cash half the time halves drawdowns for free, so only beating the second is skill.

Two engines (event-driven and vectorised) are tested against each other and agree to
within 0.13% of final equity. 1,048 backend and 207 dashboard tests run on every change (2026-11-22).

## The closest call: trend following with volatility targeting

Three trend votes, each 1 if today's close is above the close 20, 60 or 120 days ago, set
how much BTC to hold (0, a third, two thirds or all). The position is scaled down when
30-day volatility is above 50% a year. Daily bars, fixed settings, no leverage.

| BTC, 2020-01 to 2025-10, after costs | Strategy | BTC at the same exposure (50%) | BTC held |
|---|---|---|---|
| Total return | +639% | +423% | +1,420% |
| Sharpe | 1.21 | about 1.07 | 1.07 |
| Worst drawdown | -48% | | -77% |

Against the scorecard every strategy is now judged on (docs/rules.md, "Research rules"):

| Test | Result | |
|---|---|---|
| 1. Beats holding at the same exposure | Sharpe 1.21 vs 1.07; +639% vs +423% | Pass |
| 2. Deflated Sharpe at least 95% | 28% then; 0% at 880 trials (2026-11-26) | **Fail** |
| 3. Walk-forward | Beat holding's Sharpe in only 2 of 7 six-month windows (4 needed); joined, 0.97 vs 0.72 | **Fail** |
| 4. At least half of 2-year start windows | Better Sharpe than holding in 58% | Pass |
| 5. Break-even cost at least 2x actual | 288 bp vs 22 bp a round trip | Pass |
| 6. At least 30 trades | 510 | Pass |
| 7. Worst drawdown at most 50% | -48% | Pass, narrowly |
| 8. Neighbouring settings also work | A plateau, not a peak | Pass |

Holding at a smaller size has the same Sharpe as holding at full size, so tests 3 and 4
compare with holding's Sharpe directly. Test 3 was measured on 2026-11-14 by repeating the
identical walk-forward window by window (note trend-vol-target-btc-scorecard-walk-forward).

It fails two tests: the walk-forward window by window, and the one that matters most. A Sharpe of 1.21 over six years is what the best
of 172 worthless strategies would often reach. Its record outside 2020-25 is mixed: over
2017-25 it still beat holding (Sharpe 1.07 vs 0.92), but over 2017-18 it cut the worst drawdown
from -83% to -35% yet lost 32% overall, more than holding's 14%. On
ETH it did well in-sample but failed walk-forward (out-of-sample Sharpe 0.28).

It then passed the one-off holdout test (below) and goes to paper trading (P4), labelled
risk-managed holding rather than a proven edge.

## The strongest result: the BTC regime rule

Hold an altcoin only while BTC closes above its 50-day average and the coin is above its
close 30 days earlier, sized to 50% annual volatility (capped at 100%); otherwise cash.
Daily bars, no tuning after it was found.

It came from the exploration experiment (docs/rules.md, research/exploration/log.md): about
230 daily rules searched on 181 altcoins, two graduates, each run once on 180 coins nobody
had looked at. On those it beat holding on 149 of 180 coins and won 427 of 771
walk-forward windows (55%); the other graduate, a crash rebound, failed.

Then, unchanged, on the two large coins Kestrel already trades:

| 2020-25, after costs | ETH | SOL |
|---|---|---|
| Sharpe (holding; trend-vol-target) | 1.33 (1.12; 1.24) | 1.72 (1.24; 1.52) |
| Return (holding at the same exposure) | +1,094% (+398%) | +1,759% (+380%) |
| Worst drawdown | -35% | -32% |
| Walk-forward windows beating holding | 4 of 7 | 4 of 6 |
| Neighbouring settings beating holding | 94% | 94% |
| Deflated Sharpe (at 880 trials, 2026-11-26) | 1% | 8% (9%) |

It passes every scorecard test but luck on both coins, a higher bar than trend-vol-target
cleared. The luck test counts all 805 trials, though this rule wasn't found on these
coins; its cleaner evidence is the confirmation run. Its weaknesses: it leans on BTC's
trend as trend-vol-target does, beating altcoins that mostly lost 90% is a low bar, and
both coins' holdout years were spent before it existed. Paper trading (brt-eth, brt-sol,
from 2026-11-16) is the test that's left.

## What the evidence says

1. **Trend rules limit losses; two beat holding, neither by enough.** Trend following, a
   trend basket and weekly momentum all cut drawdowns, often by half. Trend following on BTC
   and weekly momentum on ETH also beat the same coin held at the same exposure, but by
   margins that 175 trials could produce by chance, and trend following won only 2 of 7
   six-month windows out of sample.
2. **The trend votes carry it, not the sizing.** The same volatility sizing without the trend
   votes (vol-hold) scored a Sharpe of 0.93 on BTC, below holding.
3. **Reversal, pullback and chart-pattern rules failed.** Structure pullbacks, pivot reversals,
   buying big down days, a Fear & Greed contrarian rule and four chart patterns: none was
   convincingly better than zero after costs, and each was worse than its simpler control
   (a plain breakout, a plain pullback).
4. **Results on one coin and period rarely repeat.** Weekly momentum passed every test on ETH
   2020-25, then failed on BTC, on ETH 2017-19 and on SOL. Channel breakout was robust to its
   settings but failed walk-forward on both coins.
5. **Baskets of large coins are worse than BTC alone.** And at 330 USDT a basket's slots are
   too small to trade: 13.6% of the trend basket's orders were below Binance's minimum.
6. **No lead from BTC at a weekly lag.** BTC's week was no better a signal for ETH or SOL than
   their own.
7. **Stops made the survivors worse.** A 2 ATR trailing crash brake on weekly momentum (ETH)
   and trend-vol-target (BTC) lowered both Sharpes (1.23 to 1.21, 1.21 to 0.91) and barely
   moved drawdowns. Most trips sold a dip that recovered; crypto's normal swings are wider
   than a stop that tight, and the strategies' own exits already do the job.
8. **Trend-vol-target already avoids volatile markets.** A filter that stepped out whenever
   the regime model (an HMM) said the market was in its volatile state lowered the Sharpe
   (0.64 vs 0.69): on those days the strategy already held 13% on average, against 54% on
   others, because its trend votes and volatility sizing do the same job.
9. **In volatile spells, MACD's direction continued (a study, not yet a strategy).** On days
   the regime model called volatile, the week after a positive MACD histogram returned
   +1.63% on average and the week after a negative one -2.00% (BTC and ETH, 2021-25, 75
   non-overlapping weeks, P = 98%); on other days the relationship slightly reversed. The
   coins move together, so the sample is smaller than it looks. As a long-only strategy it
   failed (BTC Sharpe -0.13, ETH 0.42 against 0.46 for holding at its exposure, 19-26
   trades): most of the spread was the down weeks, which a long-only account can only sit
   out, and sitting out is what holding less does for free. A short side would change that.
10. **Attention and extreme fear don't pick better weeks.** Weeks after rising Wikipedia
    attention returned +0.65% against +0.74% for the rest (854 weeks, BTC and ETH 2017-25);
    weeks after Extreme Fear returned +0.27% against +0.59% (806 weeks). Liu and Tsyvinski's
    attention effect didn't appear with this stand-in for Google searches, and fear mostly
    followed falls that continued: in crypto, moves tend to carry on, and buying fear or
    dips keeps losing.
11. **After a Binance delisting announcement, coins keep falling until removal (a study).**
    Across 21 announcements (80 coins, 2022-10 to 2025-09), a coin bought at the open the day
    after the announcement and sold at the removal day's open lost 39.8% on average (41.9%
    more than BTC over the same days); 18 of 21 announcements fell, P(mean < 0) 100%. That
    comes after a 31% fall on the announcement day itself and a 16% lag behind BTC over the
    30 days before. There was no rebound to buy: the pre-registered verdict is EXIT RULE (sell
    at once), not REBOUND. For a long-only account this is a safety rule for any strategy
    holding small coins, not an edge; only a short could earn the fall (P5). 30 of 110
    announced coins couldn't be measured, most because their USDT pair had already gone.
    A hypothetical perp short (pre-registered, 2x with liquidations) was INSUFFICIENT: of
    the 80 coins, 50 had no USDT-M perp and 16 had a perp that stopped trading before the
    spot removal, so only 12 coins in 6 announcements could be shorted to the end (10
    announcements needed). Those 12 averaged -7.8% net at 2x (P > 0: 29%): shorts paid
    1.2% in funding, and 3 of 12 were liquidated, including HIFI's +1,357% squeeze during
    its window in 2025-09. The fall is real, but on Binance it was mostly not shortable,
    and where it was, a crowded short got squeezed.
12. **Trend-vol-target hasn't been shown outside crypto.** Run unchanged on gold, EUR and
    GBP (2026-11-16), it lost to holding gold at the same exposure and lost money on both
    currencies. Its edge is shown only on BTC, ETH and SOL, which trended hard in 2020-25;
    time-series momentum's long record in commodities and currencies didn't show up here in
    five years of daily bars.
13. **Searching freely, then confirming on unsearched coins, found one rule that held up
    (the exploration experiment, 2026-11-16).** About 230 daily rules were searched on 181
    exploration coins (not trials, not evidence); two graduated, and each was run once on
    the 180 confirmation coins nobody had looked at. Holding an altcoin only while BTC is
    above its 50-day average and the coin is up over 30 days, sized to 50% volatility,
    beat holding on 149 of 180 coins (83%) and won 427 of 771 walk-forward windows (55%):
    PASS. Buying a 30% weekly crash for 3 days beat holding on 62% of coins but won only
    36% of windows: FAIL. Caveats: most altcoins lost about 90% in 2020-25, so beating
    them on Sharpe is a low bar, and 55% of windows is a narrow margin; the rule leans on
    BTC's trend, as trend-vol-target does. A pass is not a pursue: it still needs its own
    scorecard, a rule for which coins to hold, and a holdout test.
    Run unchanged on ETH and SOL (2026-11-16; heavily searched coins, so not a
    confirmation), it beat holding at the same exposure and trend-vol-target on both
    (Sharpe 1.33 and 1.72) with drawdowns near -33%, and passed walk-forward and
    robustness; it fails only luck against the main bar, and both coins' holdout years
    are already spent. Pursued to paper trading (Claude's call, delegated by Luke).
14. **Neither funding nor taker flow picks next week's winners among liquid coins
    (2026-11-16, after an outside review proposed market-structure signals).** On the
    exploration half plus BTC, ETH and SOL, 234 Sunday closes (2020-09 to 2025-10, a median
    of 19 liquid coins a week), with past week and size as controls: buyer-led taker flow
    had a slope of +0.17% a week per SD (P 86%, 90% needed) and its top fifth beat the
    average coin by 0.52% a week, but as money that top fifth lost 38% after costs
    (drawdown -92%) because the average liquid altcoin lost 57%; most of its edge was the
    past week's rise. Low funding (the uncrowded side) did worse, not better: slope -0.26%
    a week per SD (P(> 0) 9%), and its top fifth lost 87% after costs; the crowded side
    lost 53%. Long-only, both are only coin pickers, and only inside a rule that already
    decides when to hold altcoins at all; the BTC regime rule is the candidate.
15. **A BTC-regime momentum rotation passed a holdout year on coins it had never seen
    (2026-11-16).** Exploration round 2 searched 1,760 rotation settings on BTC, ETH, SOL
    and large exploration-half coins (not evidence): the BTC 50-day filter did most of the
    work, and under it 90-day momentum picks beat random picks. Two graduates, each weekly
    while BTC closes 3% above its 50-day average and volatility-sized, were run once on
    the unspent holdout year of BTC plus the largest confirmation-half coins, chosen by
    volume alone. Holding the top 3 of 8 finished flat while BTC fell 29% (BTC at its 18%
    exposure: -4.7%), worst drawdown -11%: PASS. Holding only the top 1 of 4 lost 22.6%
    (BTC at its exposure -5.7%): FAIL; one coin was too concentrated. One falling year and
    about 50 weekly decisions: support for forward paper trading, not proof.
    G1's full scorecard on its own coins (2018-25) fails only luck and walk-forward (5 of
    11 windows, its out-of-sample Sharpe equal to in-sample): trend-vol-target's standard,
    with a pass on unseen coins added.
    **Survivorship (disclosed 2026-11-16, after an outside review):** G1's 8 coins are
    today's large coins, picked in 2026. Its 2018-25 backtest never holds a coin before
    it lists, but it only contains coins that went on to succeed (SOL and DOT didn't exist
    in 2018; large coins of 2018 that faded aren't in it), so those numbers flatter it. The
    holdout year is clean of this: that basket was fixed from volume before 2025-11.

16. **The pursued strategies are mostly one bet: long crypto while it trends up
    (2026-11-16, `kestrel overlap`).** Daily returns of the six pursued runs (trend-vol-target
    on BTC, ETH, SOL; btc-regime-trend on ETH, SOL; G1), 2020-08-13 to 2025-10-31 (1,907
    days), read from saved runs (no trials). Correlation follows the coin, not the
    strategy: trend-vol-target and btc-regime-trend correlate 0.82 on ETH and 0.83 on SOL,
    0.35-0.69 across coins; G1 0.42-0.58 with each. BTC explains 64% of trend-vol-target
    BTC's daily variance, 39% on ETH, 8-23% for the rest (betas 0.18-0.45). By BTC's
    month, all six earn only in rising months (+0.30 to +0.40% a day) and lose in falling
    ones (-0.06 to -0.22% a day), except G1 (+0.01%); flat months are flat. On BTC's 206
    worst days (down over 3%) their link to BTC weakens (mostly in cash), but G1 and
    btc-regime-trend ETH move together more (0.73). An equal mix has a Sharpe of 1.79
    against 1.73 for the best alone; it rises without trend-vol-target ETH (1.87) or BTC
    (1.81). In-sample Sharpes of selected strategies, so optimistic; this decides nothing,
    but a second edge has to come from somewhere other than trend.

17. **Shorting the trend doesn't pay; collecting funding does (hypothetical, 2026-11-16,
    `kestrel short-study`).** Five frozen notes, each run once on 2020-01 to 2025-10
    (funding history starts 2020), costed as a 2:1 CFD (2x the spread band, 5% a year
    financing) with a Binance perp reported. Adding a short side to every pursued trend
    rule made it worse: btc-regime-trend's mirror short on ETH and SOL (Sharpe 1.30 and 1.35
    against 1.47 and 1.64 long-only; short legs +13% and +6%, P 72% and 68%), G1 shorting
    its 3 weakest coins (1.13 against 1.66; short leg -49%) and symmetric trend-vol-target
    (0.82-0.97 against 1.23-1.45; short legs -35% to -46%). Each beat its long-only rule only
    in 2022, the one long bear year, and lost to it in the others: crypto's rebounds take
    back what the shorts make. Long/short momentum among liquid coins (top 3 against bottom
    3, weekly, near market-neutral: beta -0.05) made +39% in six years (Sharpe 0.44, P 84%,
    95% needed), all from the long leg (+119%; shorts -50%): FAIL. **Cash-and-carry passed
    every test**: holding BTC, ETH and SOL against their perps while the last week's funding
    was positive earned +6.6% a year on equity, positive in 5 of 6 years (2022 -5.9%, when
    funding turned negative), drawdown -6.6%, 53 trades, 14 margin calls. It is a
    collection of leveraged longs' funding, not a price bet. Caveats: the spot-perp basis
    isn't modelled (perp prices aren't stored), so the drawdown is a floor; Schmeling,
    Schrimpf and Todorov (BIS 2023) find high carry predicts crashes; at 330 USDT each hedge
    is about 73 USDT, which may be under a perp's minimum order (unchecked); and it needs a
    real perp, wholesale-only in Australia today. 8 trials (846 in all; luck bar 2.30).

18. **A coin's first perp listing marks a local top (a study, 2026-11-18, `kestrel
    event-study perp-listing`).** 102 coins of the exploration half (plus BTC, ETH, SOL)
    whose Binance USDT-M perp first settled funding from 2020-01 on, with 60+ days of spot
    before it. In the 30 days before the listing they rose +100% on average against the
    other coins; in the 30 days after (from day 1's open) they lagged the other coins by
    -15.2% on average (P(< 0) 100%; 75% of events below zero), every year from -2.7% (2022,
    6 events) to -23.4% (2021), and worse than all 200 placebo draws of the same coins on
    random days (placebo median -1.3%): EXIT RULE by the note. Robustness, deciding
    nothing: against the median other coin -5.5% (median event -9.8%, 68% below zero),
    against BTC -7.9% (median -17.5%); the coin's own return averaged +1.5% (median -8.3%),
    so the rule is about relative weakness, not a guaranteed fall. For an altcoin
    portfolio: don't buy a coin, or hold it, through its first month of perps. Who pays,
    as the note argued: the perp lets pessimists in after a run (Hale et al. 2018 on
    Bitcoin's CME launch). The first run was void (findings, Mistakes).
    As a trade it fails (note shorting-new-perp-listings-hedged-with-btc, hypothetical,
    2026-11-18): shorting each new perp for 30 days against an equal BTC long, 3 at a time,
    made +11% in six years (Sharpe 0.25), mean trade +2.3% on its slot (P 80%, 95% needed),
    positive in 3 of 6 years, drawdown -56%. Three things ate the edge: 15 squeezes closed
    shorts out at +50% in a day, new perps' negative funding cost 18% of equity (crowded
    shorts pay), and 29 of 102 events found the book full. Unhedged, the short lost 68%.
    DROP: the effect is real as a reason not to hold a coin, not as a short.

19. **Large token unlocks don't show a drift we can use (a study, 2026-11-21, `kestrel
    event-study token-unlocks`).** DefiLlama's public unlock schedules (375 protocols),
    mapped to Binance coins by a strict ticker rule (any ticker shared by two CoinGecko
    ids dropped), left 122 unlocks of at least 2% of the unlocked supply on 12
    exploration-half coins, 2020-25. In the 30 days before the unlock they did +0.4%
    against the other coins (P(< 0) 47%; 63% of events below zero): KILL. The same coins on
    random days did worse (placebo median -4.5%): these coins lag in general, and the
    unlocks add nothing. Deciding nothing: -3.1% in the last two weeks; insider unlocks
    (team, investors) -7.1% but only 7 events; unlocks large for the coin's daily volume
    -2.1% against +2.6% for small ones. The published "90% of unlocks fall" (Keyrock) is
    mostly about coins that fall anyway. Caveats: 12 coins (the ticker rule was strict);
    schedules as documented today.

20. **An altcoin portfolio on the BTC regime, with the exit rules, is worse than holding a
    little BTC (2026-11-21, note altcoin-portfolio-on-the-btc-regime-with-exit).** G1's
    weekly rule on a point-in-time universe (exploration-half coins with 20M USDT a day
    and a year of history, a median of 14 a week), top 3 by 90-day return while BTC is 3%
    above its 50-day average, selling on a delisting announcement or a new perp.
    2019-01 to 2025-10 (2019 in cash by construction: a year of history first): +101%,
    Sharpe 0.53, drawdown -33%, 17% exposure, 433 trades, costs 7.8x covered. The note's
    edge test, against the large-basket control on the same coins (+39%, Sharpe 0.44,
    drawdown -85%), passes narrowly, and all six neighbours (top 2/4, 60/120 days, 2%/4%)
    beat it too (0.46-0.70). But BTC held at the same 17% exposure made +113% (Sharpe
    1.10); walk-forward beat holding in 3 of 9 windows; 2-year starts 32%; luck 0%. Not
    every test but luck, so no holdout test by the note. Picking altcoins under the BTC
    regime adds turnover and alt risk for less than a small BTC position gives. 16 trials
    (863 in all; luck bar 2.28).

21. **Tori Trades' trendline method doesn't beat holding at the same exposure (2026-11-21,
    note tori-trades-trendline-method-long-only; Luke's request, a rejected family,
    disclosed).** Long only, mechanical: buy a close above a falling line through swing
    highs touched 3+ times; stop at the low the break started from; no target, exit on a
    close below the new rising line. BTC, ETH, SOL 4h, 2020-25: +26%, +45%, +65% (Sharpe
    0.41, 0.57, 0.82), drawdowns -18% to -25%, 212-247 trades, +0.17R to +0.40R a trade
    after costs; but in the market only 6-10% of the time, and the coin held at that same
    exposure did better on Sharpe every time (1.07, 1.12, 1.24). Fails test 1 on all three:
    drop by the note. Her exit (no target, a trailing line) did better than our earlier
    trendline tests' fixed 3R targets (those lost money), but not enough to beat simply
    holding a little of the coin. Grids skipped for a strategy failing test 1 (Luke's
    standing rule). 3 trials.

22. **Three non-trend signals don't pick better weeks once past weeks are controlled for
    (2026-11-22, `kestrel signal-study`; notes does-us-buying-on-coinbase-lead-prices,
    does-a-high-variance-premium-lead-prices, does-dollar-liquidity-lead-crypto).** Chosen to
    be independent of the trend bet (findings 16), each pre-registered with a control: the
    spread must be positive both after a rising and after a falling past week. BTC and ETH
    pooled, Sunday closes, one run each:
    - US buying on Coinbase (its 7-day premium over Binance, USDT-adjusted, above its 180-day
      median), 2021-11 to 2025-10: spread +0.67% a week, P 79% (90% needed); +1.42% after a
      falling week, -0.35% after a rising one: KILL. A rebound effect, not a demand signal.
    - A high variance premium (Deribit DVOL less 30-day realised volatility, the same rule),
      2021-09 to 2025-10: +0.73%, P 81%; +1.45% after falls, -0.20% after rises: KILL, the
      dip-buying family in disguise, as the note warned.
    - Dollar net liquidity growing over 4 weeks (Fed assets less the Treasury account and
      reverse repo), 2018-01 to 2025-10: -0.71%, P 17%, negative after rises and falls alike:
      KILL; weeks after liquidity grew were worse. Matches the New York Fed's finding that
      Bitcoin doesn't respond to rate surprises.
    Deciding nothing, by its note: the Coinbase premium from 2018 with USDT taken as a dollar
    passed (spread +1.32%, P 96%, positive after rises and falls). It can't count: it was
    labelled beside the result before the run, and its extra years (2018 to early 2021) are
    when USDT itself swung, so there the "premium" is partly fear of USDT. Pursuing it would
    need a new note, disclosed as chosen after a look, judged forward only.

23. **The regime preset is already the right model, and faster regimes warn early but mostly
    falsely (2026-11-22, research/regimes/; descriptions, not trials).** Variants of the HMM
    were compared by out-of-sample likelihood, walking forward month by month on BTC and ETH
    before the holdout, each scored on the same days and the same shared inputs. Scored on
    return and volatility together, 5 states beat the preset's 3 by 0.26-0.37 nats a day;
    volume, distance from the 1-year high and (for ETH) BTC's inputs all made it worse; a
    shorter window helped BTC and hurt ETH. Scored on returns alone, no variant beat the
    preset by more than 0.002 nats a day and on ETH all were worse: the extra states only
    track slow-moving 20-day volatility more finely. The preset (3 states, 4 years) stays.
    Faster models (the same shape on 4h and 1h bars, 20-bar volatility, a 1-year window),
    2021-01 to 2025-10: the daily model had 11-12 volatile spells of about three weeks. A
    4h model was volatile 27% of the time in about 115 spells of 3.5 days; it was volatile in
    the week before 82-100% of daily onsets (about 50% would be chance at that rate),
    starting a median 40-44 hours earlier, but 72-80% of its spells were never confirmed by a
    daily close within a week. The 1h model flickers (about 430 spells, 20 hours each;
    calling 100% of onsets is near chance, about 85%). A real early warning at 4h, three times
    in four a false one; trading on it would need its own note.
24. **Stepping out on the 4h model's warnings made trend-vol-target worse on every coin
    (2026-11-23, note `trend-vol-target-out-in-the-4h-volatile-regime`; 6 trials, 872 in all,
    luck bar 2.27).** The daily filter (finding 8) failed because it came too late; the 4h
    model warns ~40 hours earlier, so it was given one try, pre-registered to pass on 2 of 3
    coins. Filter on vs off, same days: BTC Sharpe 0.41 vs 0.64 (2020-12 to 2025-10), ETH
    0.63 vs 0.72, SOL 0.12 vs 0.78 (2021-08 to 2025-10); returns +43% vs +104%, +100% vs
    +152%, -2% vs +138%. Drawdown was barely shallower on BTC (-46.8% vs -48.0%) and SOL (-35.6% vs -36.4%),
    deeper on ETH (-42% vs -38%). It traded no more often but turned over 1.3-1.7x as much
    (it sells whole positions); costs rose 26% on BTC and 43% on ETH, and on SOL the
    break-even cost fell below the actual one (18 vs 22 bps). The false alarms sell good days: being out
    when the 4h model is volatile misses rebounds as well as falls. Regime timing does not
    help this rule at either speed; its own trend votes and volatility sizing already do
    the job.

25. **Forex trend lost money after costs, and the costs are structural (2026-11-23, note
    `forex-trend-across-the-10-pairs`, the first forex trial; forex pool 1 trial, 875 across
    all pools).** Textbook 12-month time-series momentum (Moskowitz, Ooi and Pedersen 2012)
    across the 10 pairs, each sized to 3% volatility, capped at 3x gross, 2006-02 to 2022-12,
    500 AUD: -30.2% (CAGR -2.1%), Sharpe -0.07 (95% CI -0.55 to 0.40), max drawdown -58%,
    underwater for 14 of the 17 years, Sharpe above zero in 2 of 8 two-year windows. It
    fails every test its note set. Before costs it made about +2.3% a year (Sharpe 0.16,
    checked by hand against the engine), in line with reports that currency momentum faded
    after 2008. Costs took more than that: spreads 106 AUD and financing -176 AUD, chiefly
    the broker's markup, about 1% a year on a book averaging 2.8x gross, so roughly 2.8% of
    equity a year before any carry. The general lesson for forex at retail CFD terms: a
    strategy must earn more than its gross exposure times the markup, every year, before it
    earns anything; leverage multiplies that drag, not just the returns. Turnover was 46x
    equity a year (daily volatility rescaling through a 2% band per pair).

26. **Forex carry collected its interest and lost far more to the 2008 crash (2026-11-23,
    note `forex-carry-across-the-10-pairs`; forex pool 2 trials, luck bar 0.11; 876 across
    all pools).** Hold each pair towards its higher yield where the published rate
    difference beats the 1% markup, 3% volatility per pair, monthly, 2006-02 to 2022-12, 500
    AUD: -50.2% (CAGR -4.0%), Sharpe -0.37 (P(true Sharpe > 0) 6%), max drawdown -60%,
    skew -1.0 and kurtosis 30, 2 of 8 two-year windows. It fails every test its note set.
    The mechanism worked: financing earned +103 AUD and spreads cost 5. Prices took ~350:
    +5% in 2006, -13% in 2007 and -47% in 2008 as carry trades unwound together, then
    near-zero rates left a small book (0.4-1x gross) drifting a few percent either way to
    2022. That is the published crash risk of carry (Brunnermeier, Nagel and Pedersen
    2008), taken at its worst point and never earned back at retail terms. Its daily
    returns correlated -0.11 with the rejected trend run: a different bet, equally unpaid.
    Two textbook forex premia, run once each at retail CFD costs, both lost from 2006.

27. **After a Coinbase listing, nothing tradable is left (2026-11-23, note
    `does-a-coinbase-listing-move-a-coin-on-binance`; a raw-effect study, not a trial).**
    Every Binance coin outside the locked half that Coinbase listed after it had 60 days on
    Binance, 2019 to 2025-10: 72 events on 58 listing days. Against the other coins, day 1
    to day 31: mean -1.7%, P(< 0) 63%, 72% of events below zero, and 34% of placebo means
    as low: KILL (two-sided, 95% needed either way). The move comes before the listing
    (day -30 to day 1: +25.6% against the other coins, reported, deciding nothing), as the
    published studies found (Li, Luo, Wang and Wei 2025; Laucht's cross-listing study):
    by the time a Binance trader can see the listing, the effect is spent. Most events
    lag, but a few big winners pull the mean back towards zero; by year it swings from
    +15% (2020, 6 events) to -27% (2023, 2), too few each to read. Not an exit rule either,
    unlike a coin's first perp listing (-15%).
28. **The trend rules' timing beats their own weights at random times on ETH and SOL, not
    quite on BTC (2026-11-26, `kestrel random-timing`; a control, not a trial, information
    only).** Each paper-traded one-coin strategy against 200 copies of its own weights
    rotated in time (same exposure, holding lengths, trades and costs; only the alignment
    with the market lost), on its backtest period before the holdout:

    | Strategy | Market | Sharpe after costs | Copies' median, 95th pct | Beats |
    |---|---|---|---|---|
    | btc-regime-trend | ETH | 1.33 | 0.58, 1.10 | 100% |
    | btc-regime-trend | SOL | 1.72 | 0.69, 1.35 | 100% |
    | trend-vol-target | SOL | 1.52 | 0.95, 1.43 | 98% |
    | trend-vol-target | ETH | 1.24 | 0.75, 1.18 | 97% |
    | trend-vol-target | BTC | 1.23 | 0.76, 1.28 | 94% |
    | stablecoin-vol-hold | ETH | 0.87 | 0.45, 0.93 | 90% |
    | stablecoin-vol-hold | BTC | 0.87 | 0.57, 1.05 | 78% |

    So the timing itself carries information, most clearly for the BTC regime rule, which
    is stricter than test 1 (the copies pay the strategy's own costs; holding doesn't). It
    doesn't undo the luck test: that counts every trial ever run, this asks one question of
    one strategy. Seven markets tested at 95% each, so one pass in seven could be chance.
    A rotation also moves the volatility sizing off the days it was measured on, so "timing"
    here includes sizing. stablecoin-vol-hold's timing can't be told from random, which fits
    its `watch` decision. btc-rotation-8 (a basket) isn't covered.
29. **The BTC regime rule's two trend filters stand in for each other: either one is
    enough, neither alone earns its place (2026-11-26, note
    `which-part-of-the-btc-regime-rule-carries-it`; 8 trials, information only, no decision
    changes).** btc-regime-trend with each part switched off in turn (`btc-regime-ablation`;
    all on is the rule exactly), on its own periods (ETH 2020-01, SOL 2020-08, to 2025-10),
    after costs:

    | Variant | ETH Sharpe | Max DD | Exposure | Trades | Beats random timing | SOL Sharpe | Max DD | Exposure | Trades | Beats random timing |
    |---|---|---|---|---|---|---|---|---|---|---|
    | Full rule (existing runs) | 1.33 | -35% | 34% | 360 | 100% | 1.72 | -32% | 23% | 307 | 100% |
    | (a) no BTC filter | 1.34 | -33% | 39% | 423 | 100% | 1.68 | -33% | 27% | 362 | 99% |
    | (b) no coin trend | 1.44 | -38% | 41% | 388 | 99% | 1.64 | -46% | 30% | 399 | 100% |
    | (c) fully in, no vol sizing | 1.39 | -47% | 45% | 140 | 100% | 1.80 | -48% | 42% | 104 | 100% |
    | (d) neither filter (vol-hold) | 1.06 | -65% | 69% | 526 | 85% | 1.19 | -76% | 52% | 576 | 43% |
    | Holding (test 1) | 1.12 | | | | | 1.24 | | | | |

    By the note's rule (a part earns its place when removing it lowers the Sharpe by more
    than 0.1), no single part does, on either coin: every one-part change moves the Sharpe
    by 0.11 or less, and taking out the coin's trend *raises* it on ETH. Taking out both
    filters costs 0.27 (ETH) and 0.53 (SOL) and leaves the timing no better than random.
    So the rule's edge is being out of the market while trends are down, and either trend
    measure does that; what the pair adds over one is shallower drawdowns (SOL's -46% with
    the BTC filter alone, -32% with both). The hypothesis (the BTC filter carries most of
    it) is not supported; by its own falsification test (on both coins, removing the coin
    trend costs more than removing the BTC filter) it is not falsified either: true on SOL,
    not on ETH. The volatility sizing came out as expected: Sharpe within 0.1 either way,
    drawdown about 13 to 16 points deeper fully in. vol-hold stays near holding, as on BTC
    (findings 2). Differences this size are well inside a five-year Sharpe's sampling error,
    and all of it is pre-holdout data that was searched (SOL and ETH) and already
    deflated-Sharpe-failing; the paper accounts keep the full rule. A simpler one-filter
    version would be a new note on fresh data, never a swap made from this table.
30. **An independent rebuild of the BTC regime rule matches ours except in each coin's
    first 19 days (2026-11-26; a check of the code, not a trial).** A fresh agent got only
    the confirmation note's rule wording and daily bars for three exploration-half coins
    (1INCH, AAVE, AION, the last delisted in 2023) and BTC. It never saw our code or any
    result, and wrote its own version in plain Python. Its target weights against ours, bar
    by bar: AION matches on all 1,105 bars (largest difference 2e-15). 1INCH and AAVE
    match on every bar but 19 each, all at the start: the rebuild holds from a coin's 31st
    bar, ours from its 50th. The cause is ours: BTC's 50-day average is computed over the
    BTC closes attached to the coin's own bars, so it waits for 50 days of the *coin's*
    history, while the wording ("btc_close is above its 50-day average"; BTC has years of
    history) allows the 31st. Ours is the stricter of the two (more days in cash, never a
    lookahead), and AION matched only because its coin trend was off on those days anyway.
    What it touches: each coin's first 19 days in the confirmation run and in the
    backtests that start at a coin's listing (SOL from 2020-08), and the first 19 days of
    backtests whose data starts at their start date (ETH 2020-01). Not the paper accounts,
    which read years of history. The rebuild listed 23 places the wording left a choice;
    on every other one exercised here (a simple average including today, strict
    comparisons, the close exactly 30 days earlier, sample volatility of 30 log returns
    times sqrt(365), cash on zero volatility) the two agree. One choice not exercised:
    across a gap in a coin's history the rebuild holds cash, while ours counts bars, not
    days; none of the three coins has a gap. The code is the frozen implementation and
    stays as it is; the wording and the code now differ in a recorded way.
31. **One-coin backtests compute straight across a gap in a coin's history, and say
    nothing (2026-11-26; an independent rebuild of trend-vol-target; a check of the code,
    not a trial).** A second fresh agent rebuilt trend-vol-target from its first note's
    wording on three exploration-half coins, one clean (ATOM) and two with gaps it wasn't
    told about: STRAX (8 days missing in 2024-03, after which the price is exactly a tenth
    of the last close, at 160 times the volume: a token swap) and CVC (154 days, delisted
    2022-12 and relisted 2023-05). It found both, split each coin at its gaps and computed
    nothing across one. Against ours: ATOM matches on all 2,378 bars (largest difference
    3e-16); STRAX differs on 22 bars and CVC on 51, all in the 120 days after the gap,
    all ours holding (on average 20% and 40%) where the rebuild was in cash. Ours counts
    bars, so after a gap its votes compare prices from the two sides of it. The panel
    used by universe and basket strategies already numbers unbroken histories and computes
    nothing across a gap (docs/rules.md); one-coin backtests, and `kestrel confirm`, read
    the raw bars and neither refuse nor report one. BTC, ETH and SOL daily bars have no
    gap, so no pursued result or paper account is touched (at any bar size).

    The confirmation run (Luke's OK to read gap dates and the price across each gap,
    never returns): 6 of its 180 coins had one. Four are token swaps or a reused symbol,
    not missing days: BNX (the price a hundredth after 5 days), COCOS (a thousand times,
    3 days), VIDT (about a tenth, 8 days) and LUNA (20,000 times: the original coin, then
    LUNA 2.0). FTT (310 days) and KEY (27) were relistings. Their numbers were computed
    across the gap, so they are void, but neither verdict can move: btc-regime-trend's
    PASS needed more than half on both tests, and with all 6 coins' wins counted as losses
    it is still 144 of 180 coins (80%) and 416 of 771 windows (54%); crash-rebound's FAIL
    (274 of 771 windows) can't reach half even if all 27 of their windows won.

    Fixed the same day (Luke): the one-coin engines refuse bars with a day or more missing
    and name the histories; `kestrel confirm` runs a coin with a gap on its latest
    unbroken history (the coin as it trades now) and lists it; an outage of hours (BTC and
    ETH lost two 4h bars on 2020-02-19) isn't a gap. Saved runs aren't rerun.
32. **Falls with forced perp selling bounce more than other falls, but not by enough to tell
    at 95%: KILL (2026-11-26, note do-falls-with-forced-perp-selling-bounce-more v2,
    `kestrel event-study oi-flush`; a study, not a trial).** From the deep research's top
    lead. 63 coins with Binance perps (open interest in contracts, from 2021-12-01, outside
    the locked half), to 2025-10. A flush is a spot fall on a day open interest dropped
    sharply (z below -2 against the coin's previous 90 days); each is compared with falls of
    the same size without one, both bought at the next open and held 5 days, after costs:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Excess over matched falls, 95% interval by date | +1.60% a flush, [-0.12%, +3.31%] | **Fail** |
    | 2. Beats the same coins on random days | +1.28% net against a 95th percentile of +0.26% | Pass |
    | 3. At least 30 distinct dates | 1,023 flushes on 452 dates | Pass |

    By the note's rule this is KILL, and the note says what that means: flush falls can't
    be told from ordinary falls at 95%, so on this evidence it is dip-buying under another
    name and dies with that family. The point estimate is positive and the interval only
    just reaches below zero; that is recorded, not used. Deciding nothing: BTC, ETH and SOL
    apart +1.69% (87 flushes); by year +0.86% (2022), +0.10% (2023), +3.27% (2024), +1.59%
    (2025); flushes on days BTC fell too +2.00% (811) against +0.09% for a coin alone (212),
    a pattern nobody predicted, so a lead for a new note at most, never a finding;
    trend-vol-target on the same coin was in cash on 33% of flush days. 4,237 coin-days
    (about 5%) had no open-interest close and were skipped. The run was repeated once after
    fixing an information-only counter (it had counted days before the archive began as
    missing: 48,494); the seeded tests and verdict were identical. The archive starts in
    2021-12, so more history can only come from time going forward. Note rejected (Luke,
    2026-11-26).

33. **Backtests now warm up on history before their start, and G1 beats its own coins held
    equally (2026-11-26; the strategy review's items b and c).** A backtest used to load no
    bars before its start, so a rule sat in cash while its lookback filled and holding was
    invested from day one (trend-vol-target on BTC 121 days; G1 427, while BTC fell 72%).
    Now the strategy reads up to 400 days before the start, read only: the account opens
    with its cash at the start and trades from the next open, as holding does. A coin
    listed later is scored, with holding, from when the lookback has filled (SOL from
    2020-12-09 for trend-vol-target, 2020-09-30 for the regime rule; G1 from 2018-08-17).
    A robustness grid scores every setting and holding over the same days.

    Re-scored, Sharpe (holding) old → new: trend-vol-target BTC 1.23 (1.07) → 1.24 (1.07),
    ETH 1.24 (1.12) → 1.29 (1.12), SOL 1.52 (1.24) → 1.58 (1.41); btc-regime-trend ETH 1.33
    (1.12) → 1.48 (1.12), SOL 1.72 (1.24) → 1.75 (1.28); G1 1.55 (BTC 0.74) → 1.57 (0.94);
    trend-trio 1.59 → 1.61 (1.07); stablecoin-vol-hold 0.87 → 0.85 on BTC (0.74) and ETH
    (0.68). Deflated 0-9% throughout. No scorecard verdict moves on any of the nine.
    Robustness, rerun for the five with open notes, stays ROBUST (19/19, 19/19, 15/16,
    15/16 and 22/22 neighbours beat holding over the grid's days). The five runs were saved
    again; the other three have rejected notes and were re-scored unsaved. Two reruns were
    first saved under the regime note's v2 (which says v1's runs stand), counting as two
    new trials; they were deleted within a minute. The count is unchanged by the reruns;
    the bar moved 2.28 → 2.29 as warmed Sharpes replaced old ones.

    G1 against its own coins (fixed in the to-do list before the run: each of its 8 coins
    1/8 of equity once a year old, rebalanced each Sunday, no signal; `own-8-basket`, one
    trial): over the same 2,633 days, Sharpe 1.57 against 1.08 after costs, a pass of test
    1 against the control docs/rules.md asks of a universe strategy. At G1's 29% exposure
    the basket made +298% against +3,608%; its drawdown -79% against -37%; daily
    correlation 0.64. Both share the coin list's survivorship (findings 15), so this says
    the regime and ranking add to holding these coins, not that they were knowable in 2018.
    G1 deflates to 2% at 881 trials (bar 2.29). Its frozen own-coins note
    (btc-regime-rotation-g1-on-its-own-coins) names BTC held as the benchmark, against
    docs/rules.md; the note stays as written, and its test 1 is now read against both.

    Follow-ups the same day: the decay check's reference backtest is warmed too; a new
    research strategy must declare its warm-up (37 older ones are listed as exempt, a list
    that only shrinks); and a backtest refuses an unchanged setup already saved under an
    older version of its note unless told it is a new trial (`--as-new-trial`).


34. **G1's rule still beats BTC and its own basket on coins picked at the time, but the
    hindsight list carried about half its margin (2026-11-26, note
    does-g1-s-rule-work-on-coins-picked-at-the-time, 2 trials).** G1's rule unchanged, but
    each Sunday it may hold only that week's 8 coins with the highest 30-day median volume
    and a year of history (45 different coins over the period), from every coin the engine
    may use, delisted ones included. Over the same 2,633 days from 2018-08-17, after costs:

    | Test (both needed) | Result | |
    |---|---|---|
    | A. Sharpe beats BTC held | 1.08 vs 0.94 (+702% vs +162% for BTC at its 25% exposure) | Pass |
    | B. Sharpe beats the same weekly top 8 held equally | 1.08 vs 0.65 (basket drawdown -86%) | Pass |

    By the note's rule the list did not make G1's backtest: the rule works on coins it
    could have picked then. Deciding nothing: G1 on its own coins scores 1.57 over the same
    days, so the hindsight list carried about half of its margin over BTC (0.63 of Sharpe
    against 0.14 here); worst drawdown -38%; in the market 169 of 376 weeks, mostly BTC,
    ETH and BNB (60, 58 and 58 weeks), SOL 46, LTC 38; daily correlation 0.84 with G1's
    own-coins run. Deflated 0.1% at 883 trials (bar 2.29): it passes neither luck nor
    anything out of sample, and G1's settings were searched on this data. The locked
    confirmation half (XRP, ADA, AVAX and others) was out of the candidates, as for every
    universe run.

35. **Every saved run re-scored with warm-up: six test 1 results flip to pass, no
    note's verdict moves (2026-11-26; a re-measurement, not trials).** All 166 saved
    strategy runs were re-run with the history before their start (findings 33), unsaved;
    the record keeps the originals, and the figures are kept outside the repository. None
    failed to reproduce. Median Sharpe change +0.03 (holding's 0.00); the biggest moves are
    short or late-starting runs, where the cold start was a large share of the period:
    trend-vol-target's one-year 2024-10 runs (BTC -0.35 → 1.12), the 52-week-high basket
    (0.11 → 0.78), BTC and gold (0.54 → 1.00), and the 5-minute methods (still deeply
    negative). Test 1 flips from fail to pass on six runs, never the other way:
    trend-vol-target on SOL 1h (1.47 vs 1.41) and SOL 4h over the year from 2024-10 (0.70
    vs 0.63), the 4h-volatile-regime note's runs on BTC, ETH and SOL (plain trend-vol-target
    over its later period), and the ablation's no-BTC-filter variant on ETH (1.21 vs
    1.12). None changes a note's own test: the regime filter still loses to plain
    trend-vol-target on every coin (BTC 0.69 vs 1.04, ETH 0.72 vs 0.99, SOL 0.66 vs 1.23),
    and every ablation variant moved by about the same amount (ETH about +0.15, SOL about
    +0.02), so the order behind findings 29 is unchanged. The near misses stay misses
    (52-week high 0.78 vs holding 1.07; BTC and gold 1.00 vs 1.01). With the warmed
    Sharpes in place of the saved ones the luck bar is unchanged (2.29 at 883 trials: runs
    are a small share of the trials, most of which are grid settings). The robustness grids
    saved before 2026-11-26 were not re-scored.

36. **The dollar does tend to fall on Fed meeting days, but not by enough to tell at 95%,
    and mostly before 2014: KILL (2026-11-26, note
    does-the-dollar-fall-against-other-currencies-on, `kestrel fx-study fomc-dollar`; a
    study, not a trial: the forex pool stays at 2).** Mueller, Tahbaz-Salehi and Vedolin
    (Journal of Finance 2017) found a short-dollar portfolio earns more on scheduled FOMC
    statement days. Our test: long EUR, GBP, AUD, NZD, JPY, CHF and CAD against USD, 1/7
    each, held over the daily bar holding each of 134 scheduled statements (2006-02 to
    2022-12, dates from the Fed's calendars), paying the whole spread and a night's
    financing with the 1% markup, in AUD:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Mean net per meeting, 95% interval above zero | +10.6 bps, [-0.7, +22.6] | **Fail** |
    | 2. Beats random days | above their 95th percentile (-0.5 bps) | Pass |
    | 3. Above zero after the paper's sample (2014-2022) | +2.6 bps | Pass |
    | 4. At least 5 of 7 legs positive | 6 of 7 (USDJPY -6.9 bps) | Pass |
    | Days ending 00:00 UTC: tests 1 and 2 | +9.5 bps, [-1.5, +21.1]; random days pass | **Fail** |

    By the note's rule this is KILL: the Fed-day return can't be told from zero at 95%.
    Deciding nothing: before spreads and financing +16.0 bps a meeting, close to the
    published size, so the effect is roughly where the paper put it but 134 meetings
    can't pin it down; it is carried by 2008-2010 (+64, +40 and +25 bps a year's meeting
    on average) and nearly gone after publication (+2.6 bps net from 2014; -44 bps in
    2014 alone); the high-yield legs earn more than the low-yield ones (AUD and NZD +13.9
    bps, JPY and CHF +2.2), as the paper found; at 8 meetings a year it would be about
    +0.8% of equity a year at 1x. The financing charge used the rate known a month before
    last (as the note says), where the forex engine charges the month's own rate: one night
    a meeting, a fraction of a basis point either way. Two textbook forex premia (findings
    25 and 26) and now a published event premium, each run once at retail CFD costs: none
    passes. Note rejected (Luke, 2026-11-26).

37. **Improving news tone doesn't lead crypto prices; if anything the weeks after it are
    worse: KILL (2026-11-27, note does-improving-news-tone-lead-prices-gdelt, `kestrel
    signal-study news-tone`; a study, not a trial).** GDELT's daily tone of news mentioning
    BTC and ETH, 2017-01 to 2025-10 (3,205 of 3,226 days each; 21 missing days reported, not
    filled), worked examples checked by Luke before the run. At each Sunday close the
    signal is on when the week's tone improved; the next 7 days, BTC and ETH pooled:

    | | Weeks | Mean next week |
    |---|---|---|
    | Tone improved | 437 | +0.14% |
    | Tone didn't | 373 | +0.68% |

    Spread -0.53%, P(spread > 0) 24%, against a 0.17% cost hurdle: KILL by the note's rule.
    The pre-registered control fails as well: the spread is negative after a rising past
    week (-0.75%) and after a falling one (-0.57%), so there is no news effect to separate
    from momentum or dip-buying. Improving tone came slightly more often after a rising
    week on BTC (58% of on-weeks against 47%), the price having moved first. Like the
    other outside-data signals here (attention, Coinbase premium, variance premium, net
    liquidity, funding), public sentiment arrives with the price, not ahead of it. The
    GDELT download ran on a 20-minute schedule from 2026-11-23 to 2026-11-26 (GDELT throttles
    this address) and was stopped before the run. Note rejected (Luke, 2026-11-29).

38. **Findings 32's lead doesn't hold on new coins: market-wide flushes bounce no more
    than ordinary falls, and no more than flushes on a coin alone: KILL (2026-11-28, note
    do-market-wide-liquidation-flushes-bounce-on, `kestrel event-study oi-flush-market`; a
    study, not a trial).** Findings 32 saw flushes on days BTC fell too bounce +2.00%
    against +0.09% for a coin alone, a pattern nobody predicted. This note tested it once,
    with findings 32's measurements unchanged, on 126 coins findings 32 never used (perps
    first listed 2021-12 to 2024-10), to 2025-10:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Market-wide excess over matched falls, 95% interval by date | +1.52% a flush, [-0.95%, +3.88%] | **Fail** |
    | 2. Above coin-alone flushes | +1.52% against +1.96% | **Fail** |
    | 3. Beats the same coins on random days | +0.65% net against a 95th percentile of +0.21% | Pass |
    | 4. At least 30 distinct dates | 834 market-wide flushes on 250 dates | Pass |

    By the note's rule this is KILL. The split that looked like a lead reversed on fresh
    coins: coin-alone flushes did better (+1.96%, 258 flushes, interval [-2.70%, +8.83%]),
    so findings 32's gap was noise in one sample. Test 3 passing says only that buying
    these coins after a market-wide fall beat random days, the dip-buying result already
    recorded, not anything forced selling adds. Deciding nothing: by year +0.32% (2022,
    30 flushes), -1.13% (2023, 93), +3.13% (2024, 414), +0.23% (2025, 297), so 2024 carries
    the mean; 139 of the 250 dates were also flush dates in findings 32 (the same market
    falls, on other coins); trend-vol-target on the same coin was in cash on 42% of these
    days; 2,617 coin-days had no open interest and were skipped, not filled. Two runs of one
    idea on two coin sets, both too weak to tell: on this archive (from 2021-12), forced perp
    selling gives no bounce that ordinary falls don't. Note rejected (Luke, 2026-11-29).

39. **Coins heavily used for their price earn less, not more, among large own-chain
    coins: KILL (2026-11-29, note do-coins-heavily-used-for-their-price-earn-more,
    `kestrel cross-study active-addresses`; a study, not a trial).** Cong, Karolyi, Tang and
    Zhao (Management Science 2024) price crypto with a value factor: active addresses over
    market cap. Our test, from the deep research's fourth lead: each month-end, ten coins
    that run their own chain (BTC, ETH, BNB, LTC, NEO, ETC, ZEC, DASH, DOGE, XTZ) ranked on
    30-day mean active addresses over market cap (Coin Metrics' free data), against the next
    month's return, month-ends 2019-01 to 2025-09:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Rank correlation with next month, Newey-West t above 2 | -0.081, t -1.78 | **Fail** |
    | 2. Beyond the past year's return (Fama-MacBeth) | -0.060, t -1.07 (67 months) | **Fail** |
    | 3. Top 3 long only after costs beat all coins, mean and 4 of 7 years | +6.35% a month against +7.60%; 0 of 7 years | **Fail** |
    | 4. At least 60 months | 81 | Pass |

    By the note's rule this is KILL. The sign is the wrong way in five of seven years
    (2023 -0.41), and without BNB and NEO it is -0.14 with t -2.82: among these coins, more
    use for the price went with *lower* returns, the reverse of the paper's long-short
    result across thousands of coins. That is a pattern found by looking, so it is never a
    finding in its own right, and trading it would mean holding the least-used coins. The
    top 3 were rarely BTC or ETH (2 of 81 months): high usage for the price picked older
    chains, DASH (79 months), LTC (58), ZEC (56), ETC (25) and DOGE (22), which lagged. Deciding nothing: bottom 3 +5.60% a month; in the 34 months BTC fell the top 3
    lost -12.67% against BTC's -11.12% (correlation +0.51), so it offered no shelter;
    the value a day older (known D+2) gives the same answer (-0.085, t -1.84). Coverage was
    thinner than the coverage check counted, which read only each series' start: Coin
    Metrics' free BNB series ends 2019-04-22 and XTZ's 2022-04-29, so most months held 8 or
    9 coins (6 to 9; every month qualified by the note's rule, which takes a coin only
    when its data is there). One XTZ day was missing, not filled. Returns ran to each
    month's last close rather than the next month's first open (the same instant), so the
    final month never read the holdout's first bar. Note rejected (Luke, 2026-11-29).

40. **The calmest large coins beat the basket and roughly match BTC, because they mostly
    are BTC, ETH and BNB: fails the scorecard (2026-11-29, note
    do-the-calmest-large-coins-beat-the-rest, strategy low-vol-3; 30 trials).** The
    low-risk anomaly (Kaya and Mostowfi, Finance Research Letters 2022, unchecked): each
    month's last close, of the 20 most-traded coins (wrapped and staked copies excluded),
    hold the 3 with the lowest 60-day volatility equally. UNIVERSE 1d, 2018-01 to 2025-10,
    330 USDT: +1,195%, Sharpe 0.83, drawdown -75%, 189 trades, 96% invested.

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Edge: against the same 20 coins held equally (the note's test 1) | 0.83 against 0.25 | Pass |
    | 1. Edge: against BTC at the same exposure (the scorecard's grading) | 0.83 against 0.84 | **Fail** |
    | 2. Luck | deflated Sharpe 0% (914 trials) | **Fail** |
    | 3. Walk-forward | 3 of 11 windows beat holding | **Fail** |
    | 4. 2-year starts | 39% beat holding | **Fail** |
    | 5. Break-even cost | 1,319 bps against 24 | Pass |
    | 6. Trades | 189 | Pass |
    | 7. Drawdown at most 50% | -75% | **Fail** |
    | 8. Neighbours pass test 1 | 68% of 19 (80% needed) | **Fail** |
    | A. Against BTC and ETH half each, same days | 0.83 against 0.78 | Pass |
    | B. Ahead of BTC and ETH half each in 2-year starts | 30% of 69 | **Fail** |

    By the note's rule this fails: every test was needed. It is the trap the note named:
    BTC was held at all 93 month-ends, BNB and ETH at 68 each, LTC at 25, and BTC and ETH
    together averaged 58% of the book (both held at 73% of month-ends, under the note's
    80% line for calling it "large caps", but the result reads that way). Beating the top-20
    basket is beating altcoins, not finding an edge: the basket itself returned -29%. Its
    settings form a plateau (Sharpe 0.70 to 0.92 across 19 neighbours), and the walk-forward's
    out-of-sample Sharpe held (1.11), but it is the plateau of holding the largest coins.
    Deciding nothing: correlation 0.87 with BTC, 0.87 on BTC's bad days too, where the
    pursued strategies are 0.10 to 0.16, so it adds no shelter (-10.7% in BTC's 46 falling
    months against BTC's -11.9%); no held coin had a 60-day volatility under 20% a year (no
    missed peg). The controls (large-basket top 20, btc-eth-half) are saved runs, not trials.
    The crypto pool is 914 trials, luck bar Sharpe 2.26 (forex 2: 916 across pools). Note
    rejected and the strategy dropped (Luke, 2026-11-29).

41. **Holding BTC into Fed statements earns no more than holding it at random times: KILL
    (2026-11-30, note do-crypto-prices-rise-into-fed-statements, `kestrel event-study
    pre-fomc`; a study, not a trial).** In US stocks much of 1994-2011's return came in the
    day before FOMC statements (Lucca and Moench, Journal of Finance 2015), a drift that
    faded after 2015. Our test, the deep research's fifth lead: buy BTC at the 4h open 48
    hours before the bar holding each scheduled statement (14:00 New York) and sell at
    that bar's close, after costs; 65 statements, 2017-09 to 2025-10 (dates from the Fed's
    calendars, 2023-2025 added for this note):

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. BTC mean net per event, t above 2 | +0.66%, t +1.05 | **Fail** |
    | 2. Beats random 52-hour holds (95th percentile) | +0.66% against +1.19% | **Fail** |
    | 3. ETH mean net above zero | +1.24% | Pass |
    | 4. At least 50 events | 65 | Pass |

    By the note's rule this is KILL, the result it expected: 65 events at BTC's volatility
    can't tell +0.66% from zero, and random 52-hour holds over the same years reach more.
    Deciding nothing: before costs +0.83% an event, positive in 37 of 65; the run-up
    (+0.56%) and the statement bar (+0.30%) both small; one year carries the mean (2020:
    +7.23% over 7 statements, the rebound from March 2020), and five of nine years are
    negative (2018 -1.98%, 2024 -1.16%, 2025 -0.20%); 2017-2019 -0.53% against 2020-2025
    +1.15%. It joins the Fed-day dollar study (findings 36): two markets, two Fed-calendar
    premia, each positive in point estimate, neither distinguishable from noise at our
    sample sizes. 4h bars for 2017-08 to 2019-12 were ingested for this note before it
    was frozen (prices only). Note rejected (Luke, 2026-11-30).

42. **Economic momentum doesn't pick currencies on data as first published: KILL
    (2026-11-30, note does-economic-momentum-pick-currencies, `kestrel fx-study
    economic-momentum`; a study, not a trial).** Dahlquist and Hasseltoft (Journal of
    Financial Economics 2020) report a Sharpe of 0.70 for going long currencies whose
    inflation and activity have been rising over the past year and short those where they
    have been falling. Our test, the forex deep research's first lead: each month-end,
    rank the 8 currencies on the 12-month change in CPI inflation, in industrial production
    growth and (sign flipped) in unemployment, read only from the OECD's edition of the
    month before (its "Short-term economic statistics revisions": the data as published at
    the time, 204 editions ingested for this note); long the top 2, short the bottom 2 at
    0.5 each, held a month through the USD pairs; 203 months, 2006-01 to 2022-12:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Gross mean, Newey-West t at least 2 | -0.00% a month, t -0.01 | **Fail** |
    | 2. Net of spreads and the 1% markup | -0.20% a month | **Fail** |
    | 3. Alpha over carry and trend, t at least 2 | -0.03% a month, t -0.15 | **Fail** |
    | 4. Positive in both halves | +0.01%, then -0.01% | **Fail** |
    | 5. Tests 1 and 2 on 00:00 UTC days | gross -0.01% (t -0.03), net -0.19% | **Fail** |
    | 6. Positive with each currency left out | 5 of 8 (without USD -0.08%, EUR -0.15%) | **Fail** |

    By the note's rule this is KILL, and not a near miss: before costs it earned nothing
    at all over 17 years (Sharpe -0.00), and after the markup on 1.73x average pair gross it
    lost 2.3% a year. Deciding nothing: no component works alone (inflation +0.03% a month,
    t +0.18; activity +0.12%, t +0.74; unemployment -0.10%, t -0.62); the same rule on today's
    revised data does a little better (+0.14% a month, t +0.35), a small taste of the
    revision leakage the note guarded against, but still nothing; without CHF over the
    EUR/CHF floor +0.02%; in 2008-08 to 2008-12 -14.0% against -24.9% for the carry factor;
    correlations with the forex trend and carry runs +0.04 and +0.08, with trend-vol-target
    on BTC (2020-22) +0.16. Data reported: Japan's CPI missing for the last 4 decisions (the
    OECD stopped it in 2021-06), Swiss production missing for 51 months; no month skipped.
    Either the paper's effect lives in its exact definitions, other countries or its earlier
    years, or it doesn't survive data as first published; this study can't say which, and
    the paper's own definitions were never verified. The forex pool stays at 2 trials. Note
    rejected (Luke, 2026-11-30).

43. **Shorting coins given Binance's Monitoring Tag: KILL, narrowly, on both tests
    (2026-11-30, note shorting-coins-given-binance-s-monitoring-tag, `kestrel short-study
    monitoring-tag`; hypothetical, a study, not a trial).** Binance tags projects it judges
    to be deteriorating, and from then a user must pass a risk quiz to trade them. Our test,
    from the delisting deep research: short each newly tagged coin's USDT-M perp from the
    next UTC day's open for 30 days, at 2x with liquidations, funding and twice the costs;
    the frozen note's events, built from Binance's announcement titles before any price was
    read: 13 announcements, 97 coins, 2023-07 to 2025-07 (the note's text says 14
    announcements; its own list has 13 dates, the 14th, WAN, having been excluded for
    reaching the holdout). 38 coins could be shorted (49 had a perp in Binance's archive,
    11 of those didn't trade on day 1):

    | Test | Result | |
    |---|---|---|
    | 1. At least 10 announcements with a shorted coin | 13 | Pass |
    | 2. Net at 2x above zero, P at least 90% | +9.5% an announcement, P 86.5% | **Fail** |
    | 3. Tagged coins below volume-matched untagged coins (spot), P at least 90% | -6.2%, P 89.6% | **Fail** |

    By the note's rule this is KILL. It is the closest call in the record: the direction is
    the one predicted on both tests, and both bootstrap probabilities fell just under the
    bar (the run's report rounds test 3's 89.6% to "90%"; the saved value is 0.8964). It
    is also lumpy: one announcement (2025-04-03: BSW, FLM, PERP and others) lost 65.7% at
    2x, through liquidations and -19.9% of funding paid by crowded shorts. Deciding nothing:
    9 of 38 shorts liquidated at 2x (worst rise +294%), 5 at 1x; per coin the short made
    +4.1% before funding and paid 4.0% in funding; at 1x +8.5%, as a 2:1 CFD at an assumed
    5% financing +11.3%; without the launch batch +9.1% and a gap of -6.8%. Most of the
    move came before a next-day entry: spot fell 12.0% on average on the announcement day
    itself. And the tag is a strong warning: 33 of the shortable coins were later announced
    for delisting before the holdout. For the long-only account that is the usable part: a
    tagged coin is one to leave, which our strategies already do by holding large coins. 46
    of 97 tagged coins had no perp at all, so a short was rarely available anyway. Note rejected
    (Luke, 2026-11-30).

44. **Fully in, window by window: no better than the full rule out of sample; its extra
    return is extra exposure in one window (2026-12-01; 4 trials, information only, run
    at Luke's request under note paper-trading-the-btc-regime-rule-fully-in-on, whose
    forward test is unchanged).** `kestrel walk-forward` with one fixed setting each
    (nothing chosen: 24-month training, 6-month test windows), the ablation's variant (c)
    (`vol_sizing=0`) against the full rule (`vol_sizing=1`), on the same periods as
    findings 29 (ETH 2020-01, SOL 2020-08, to 2025-10), after costs:

    | | ETH fully in | ETH full rule | SOL fully in | SOL full rule |
    |---|---|---|---|---|
    | Out-of-sample Sharpe (test windows joined) | 0.51 | 0.51 | 1.44 | 1.55 |
    | Return over the test windows | +56% | +50% | +794% | +371% |
    | Windows beating holding's Sharpe | 3 of 7 | 3 of 7 | 4 of 6 | 5 of 6 |
    | Holding (Sharpe, return) | 0.19, -32% | | 0.97, +307% | |

    The Sharpe is the same on ETH and lower on SOL, so sizing by volatility gives nothing
    away on a risk basis. Fully in's larger SOL return comes almost all from one window
    (2023-08 to 2024-02: +339% against +149%, holding +309%); it lost more in the bad
    windows (ETH 2022-07 to 2023-01: -19.1% against -13.2%; SOL 2023-02 to 2023-08: -10.5%
    against +1.2%). This is findings 29 again, window by window: the same in-or-out
    decisions, more money on each, so more return and deeper falls at about the same
    Sharpe. The windows are compared with holding at full size; a Sharpe doesn't change
    with exposure, so that comparison is fair for Sharpe, not for return. It is the same
    searched data the variant was picked from, so it can't support the variant, only show
    where its gain came from. Crypto pool 918 trials, luck bar 2.26; 922 across all pools.

45. **Crowded shorts do predict squeezes, but buying them doesn't pay: KILL (2026-12-01,
    note do-crowded-shorts-predict-squeezes, `kestrel event-study crowded-shorts`; a study,
    not a trial).** A crowded-short day: a coin's perp funding averaged -0.05% or less per 8
    hours over 3 days while its open interest rose at least 10% in a week. Spot bought at
    the next open and sold 7 days later, after costs, against the same day's 5 unflagged
    coins nearest in 7-day return; 137 coins with funding and open interest, 2021-12 to
    2025-10 (91 events not scorable: volume floor, gaps):

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. At least 30 event dates | 360 events on 301 dates | Pass |
    | 2. Squeeze (+30% within 7 days) at least 1.5x the controls', interval above 1 | 16.9% against 10.3%: 1.64x, [1.26, 2.12] | Pass |
    | 3. Net excess over the controls, 95% interval above zero | -1.57% an event, [-3.67%, +0.70%] | **Fail** |
    | 4. Events' own mean net above zero | -1.84% | **Fail** |

    By the note's rule this is KILL, in the note's own words "predicts squeezes but
    doesn't pay". The crowding signal is real as a predictor: squeezes are 1.6 times as
    common (at +50%, 6.7% against 3.0%), and every year shows more of them than the
    controls do. But the squeezes don't make up for the rest: the median event lost 4.3%,
    10% lost more than 20%, and the median excess was -3.7%. The shorts are mostly right,
    as in equities and as findings 14 found. Statistics are by date, as the note set;
    weighting each event equally instead gives a net of +0.17% and an excess of -0.29%,
    still nothing. The gap between the two is one pattern: dates with one event lost
    (251 dates: net -3.59%, excess -2.71%) and dates with three or more crowded coins at
    once gained (8 dates, 25 events: net +30.9%), which nobody predicted, so a lead at most,
    never a finding. The best event, ALPACA from 2025-04-19 (+583%), was a delisting
    squeeze; without it the equal-weighted net is -1.45%. Deciding nothing: by year the
    excess was +2.87% (2022), -4.69% (2023), -3.46% (2024), +3.23% (2025); with Binance's
    Monitoring Tag in force, 21 events, net +22.4% (ALPACA among them); perp over spot volume
    was only stored for 13 events, too few to read; trend-vol-target was in the market on
    69% of event days and btc-regime-trend on 28%.

46. **Crowded shorts against a rising market do worse, not better: KILL (2026-12-01, note
    do-crowded-shorts-squeeze-when-the-market-trends, `kestrel event-study
    crowded-shorts-regime`; a study, not a trial; a cheap kill test on findings 45's seen
    events).** Findings 45's 360 events and controls (reproduced exactly), split by BTC's
    filter at the event day's close (BTC above its 50-day average, btc-regime-trend's):

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. At least 30 filter-on dates | 136 events on 123 dates | Pass |
    | 2. Filter-on excess over the controls, 95% interval above zero | -3.35% an event, [-7.06%, +1.01%] | **Fail** |
    | 3. Filter-on mean net above zero | -3.59% | **Fail** |
    | 4. Filter on beats filter off, P at least 90% | -3.02% (off: -0.33%), P 10.2% | **Fail** |

    By the note's rule this is KILL, and the sign is the other way round: crowded shorts in a
    rising market were the worst events. Their median lost 6.5% in the week, and they crashed
    (-30% within 7 days) 13.2% of the time against 5.1% for their controls, while squeezing
    only a little more (17.6% against 12.8%). When the whole market is rising and shorts still
    pile into one coin, they seem to know something about that coin: the opposite of the
    "fighting the tide" story. With the filter off the events were close to their controls
    (-0.33%). Split B (dates with 3 or more events, Luke's lead) was INSUFFICIENT as the note
    expected: 8 dates, excess +21.6% [-6.0%, +68.1%], net +31.6%; without its best event
    +7.9% by event, median +9.0%; dates with 1 or 2 events lost (excess -2.20%, [-4.04%,
    -0.28%]). The lead stays a lead, for fresh data only. Deciding nothing: weighting each
    event equally, filter on +0.12% net and -1.01% excess, filter off +0.21% and +0.15%.

47. **Many crowded shorts on one day: the new dates contradict the lead, and the old ones
    were one date (2026-12-01, note do-many-crowded-shorts-on-one-day-squeeze, part 1,
    `kestrel event-study crowded-shorts-many`; information only, a study, not a trial).**
    Findings 45's events on every perp with funding and open interest (191 coins: findings
    45's 137 plus 55 whose funding was downloaded for this, counted before any price was
    read), dates with 3 or more matched events:

    | | Dates | Events | Excess over controls (by date) | Net |
    |---|---|---|---|---|
    | All many-dates | 13 | 42 | +7.50% [-6.66%, +31.16%] | +14.71% |
    | New (not among findings 46's 8) | 5 | 16 | -6.07% [-13.21%, -0.47%] | -3.30% |

    INSUFFICIENT (13 dates, 30 needed), as the note expected. The direction check fixed by
    the note says **contradicted**: the only fresh dates lost against their controls, 4 of 5
    below zero, none touching +30%. And the seen dates' +31.6% was one date: 2025-04-19
    (AGLD, ALPACA, ANKR, TAO), excess +134.7%, ALPACA's delisting squeeze; of the other 7
    seen dates, 5 had a negative excess. (The seen dates' figures here differ slightly from
    findings 46's because the controls are now drawn from 191 coins.) Deciding nothing: 3
    of 13 dates had BTC's filter on; by event the median net was +3.0% and +3.9% without the
    best event. Part 2, the forward watch in the note, was closed unbuilt by Luke on this
    result (2026-12-01). This note and findings 45's and 46's rejected (Luke, 2026-12-01).

48. **Straddles lose in the volatile regime, more than on other weeks: options already
    price it, and then some: KILL (2026-12-01, note do-straddles-pay-in-the-volatile-regime,
    `kestrel option-study vol-straddle`; hypothetical, we have no route to options; a
    study, not a trial).** A 7-day at-the-money straddle on BTC and ETH bought each Sunday
    close, priced by Black-Scholes at Deribit's DVOL plus 1 point, with Deribit's fees, held
    to expiry; 234 Sundays, 2021-05 to 2025-10:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. At least 30 signal Sundays (the coin's regime volatile) | 53 Sundays, 65 straddles | Pass |
    | 2. Signal straddles pay, 95% interval above zero | -27.4% of the premium, [-43.1%, -10.9%] | **Fail** |
    | 3. Beat other Sundays, P at least 90% | other -13.5%; P 7.9% | **Fail** |

    By the note's rule this is KILL. The regime does predict bigger moves (realised
    volatility 69% a year on signal weeks against 57% on others), but option prices rise
    further (DVOL 89 against 67), so a buyer pays more for the volatility than in calm weeks.
    Across all Sundays a straddle buyer lost 15.5% of the premium a week (median -35.2%; 42%
    lost more than half): implied volatility (DVOL 70) above what followed (59), the variance
    risk premium, as the note's outside evidence said. The 4h model's warnings were worse
    still (-32.5%). Deciding nothing: at DVOL x 1.1, -33.9% on signal weeks; without the
    1-point ask, -26.4%; without the best Sunday, -30.9%; BTC -29.6%, ETH -30.0%. The other
    side of this trade, selling straddles in the volatile regime, earned what buyers lost;
    that is the variance risk premium, paid for carrying crash risk, and would need options
    and a short-volatility note: a lead, never a finding. Note rejected (Luke, 2026-12-01).

49. **The BTC regime rule fails its holdout year on ten untouched coins: no better than
    holding at its exposure, and behind trend-vol-target (2026-12-01, note
    does-the-btc-regime-rule-pass-a-holdout-year-on, `kestrel holdout-coins`; the rule's one
    look at these coins' holdout year, never a trial).** The ten most-traded unspent coins by
    October 2025 volume, fixed before any holdout price was read; the rule unchanged; scored
    2025-11-01 to 2026-10-31 after costs, against holding each coin and trend-vol-target:

    | Coin | Rule | Sharpe | Worst DD | Exposure | Holding | Holding at its exposure | trend-vol-target | A | B |
    |---|---|---|---|---|---|---|---|---|---|
    | BNB | +8.9% | 0.51 | -21% | 36% | -35.4% | -12.6% | -17.4% | pass | pass |
    | DOGE | -14.0% | -0.42 | -20% | 24% | -59.4% | -16.0% | -8.7% | pass | fail |
    | ZEC | +51.6% | 1.24 | -22% | 17% | +209.3% | +36.9% | +97.7% | fail | fail |
    | ENA | +5.9% | 0.33 | -29% | 15% | -51.8% | -3.4% | +6.0% | pass | fail |
    | LINK | -13.5% | -0.27 | -37% | 34% | -32.3% | -7.9% | +3.0% | fail | fail |
    | PEPE | -3.4% | 0.05 | -22% | 22% | -23.9% | +2.2% | -0.9% | fail | fail |
    | TAO | -15.4% | -0.37 | -34% | 18% | -50.7% | -6.6% | -20.7% | fail | pass |
    | LTC | +0.5% | 0.16 | -25% | 32% | -41.5% | -12.6% | +3.1% | pass | fail |
    | CAKE | +17.4% | 0.66 | -21% | 31% | -20.3% | -2.7% | +4.7% | pass | pass |
    | PENGU | -21.4% | -0.53 | -32% | 18% | -59.9% | -8.9% | -20.0% | fail | fail |

    | Test (both needed) | Result | |
    |---|---|---|
    | A. Beats holding by the holdout edge rule, drawdown within 50%, on 6 of 10 | 5 of 10 | **Fail** |
    | B. Beats trend-vol-target's return on 6 of 10 | 3 of 10 | **Fail** |

    By the note's rule this FAILS. It stepped aside as designed: every drawdown stayed
    within 37% while holding fell 20-60% on nine coins, and as an equal-weight book it made
    +1.7% against -16.6% for the ten held. But that is about what holding a fifth to a third as much gives
    (holding at its exposure, test A, matched or beat it on half the coins), and trend-vol-target,
    which also steps aside, did better (+4.7% as a book, ahead on 7 of 10). On ZEC, the one
    coin that rose (+209%), it was in for only 17% of the year: +51.6%, a Sharpe below
    holding's. Without BNB, DOGE, LINK and LTC (G1's coins), A 2 of 6 and B 2 of 6. This is
    the cleanest test the rule could get (findings 13's confirmation ended at 2025-10), and
    on it the rule showed no edge beyond stepping aside, in a year that favoured stepping
    aside. What follows for brt-eth, brt-sol and the fully-in pair is Luke's decision.

50. **Before Binance, trend-vol-target kept pace with Bitcoin per unit of risk, by a hair,
    and beat Ether clearly: PASS on BTC (2026-12-01, note
    does-trend-vol-target-hold-up-on-bitcoin-before; Coinbase daily candles, never read by
    any rule here; 2 trials).** trend-vol-target unchanged, scored from the day its 120-day
    lookback filled to 2017-08-16 (the day before Binance's first bar), after today's costs:

    | | BTC (2015-11-17 to 2017-08-16) | ETH (2016-09-20 to 2017-08-16) |
    |---|---|---|
    | Return | +500% (holding at its 68% exposure +525%) | +347% (at its 31% exposure +193%) |
    | Sharpe vs holding (test 1) | 2.554 vs 2.547: pass | 3.66 vs 3.13: pass |
    | Worst drawdown (test 7) | -24% (holding -36%): pass | -22% (holding -61%): pass |
    | Break-even cost (test 5) | 2,220 bps vs 18 paid: pass | 3,516 vs 18: pass |
    | 6-month windows beating holding | 3 of 4 (the last 3.5 months) | 2 of 2 |
    | Trades | 163 | 106 |

    By the note's rule BTC passes all three tests, so this PASSES; ETH decides nothing. Read
    plainly, BTC passed test 1 by 0.008 of Sharpe and made less than holding at its exposure
    (+500% against +525%): in a two-year rise it kept up per unit of risk, no more, as the
    note expected of a bull market. At Coinbase's fee then (0.25% a side; unsaved runs, not
    trials) BTC's Sharpe falls to 2.49, below holding: at the time it would have failed.
    ETH's margin is wider, but in 11 months of one rally (it was in the market 31% of the
    time and its drawdown was a third of holding's). With the 2018-crash test (note
    trend-following-through-the-2018-crash-unseen, BTC and ETH 2017-08 to 2018-12: drawdown
    held, Sharpe and return failed), the earlier history
    says the rule cuts drawdowns in both directions of the market and roughly matches
    holding's risk-adjusted return in rises; its edge over holding, where it has one, is
    thin. Deciding nothing: deflated Sharpe 63% (BTC) and 94% (ETH) against zero, though
    holding scores about as high over the same rally; the crypto pool is now 920 trials,
    luck bar Sharpe 2.29 (924 across all pools). ETH ran on its latest unbroken history,
    from 2016-05-23 (Coinbase has no candles for 2016-05-21 and -22), as the note said.

51. **The Monitoring Tag short fails on new tags; the tagged coins' lag is real, the short
    isn't: KILL (2026-12-01, note shorting-the-monitoring-tag-on-new-tags, `kestrel
    short-study monitoring-tag-2`; a revival of findings 43's note, hypothetical, a study,
    not a trial).** Findings 43's rule unchanged, on the 14 tag announcements made after it
    (70 coins, 2025-10-09 to 2026-10-09; 55 shorted, 57 with a perp), most in the holdout
    year, read once through a logged run (203 coins' holdout-year prices, listed in
    data/holdout/):

    | Test | Result | |
    |---|---|---|
    | 1. At least 10 announcements with a shorted coin | 13 | Pass |
    | 2. Net at 2x above zero, P at least 90% | -8.61% an announcement, P 7% | **Fail** |
    | 3. Tagged coins below volume-matched untagged coins (spot), P at least 90% | -6.27%, P 88.8% | **Fail** |

    By the note's rule this is KILL, and the family stays rejected: "too weak to tell" has
    had its one revival. The short lost this time: 17 of 55 liquidated at 2x (worst rise
    +432%), 3.1% paid in funding per coin, and much of the fall came on day 0, before entry
    (-11.5% on average). A defect, found in this run and fixed: the controls could include
    tokenized stocks (AAPLB, AVGOB, IRENB, LITEB, MSFTB, SOXSB, WDCB, listed from June 2026),
    which the universe excludes. Without them test 3 reads -5.89%, P 87.5%; the verdict
    doesn't move (test 2 fails alone), and findings 43 is unaffected (no tokenized stock
    existed then; it reproduces exactly: +9.54%, P 86.5%; -6.24%, P 89.6%). Deciding
    nothing: pooled with findings 43 (26 counted announcements), the short nets +0.47%
    (P 54%), nothing, but the tagged coins lag their controls by 6.06% over the month,
    P(< 0) 95.5%: the same size in both samples, now clear. For a long-only account that is
    an exit rule, not an edge (working hypothesis, point 4); 34 of the 55 shorted coins have
    since been announced for delisting. The new tags are logged daily from 2026-12-01
    (`kestrel ingest-tags`). Note rejected (Luke, 2026-12-01).

52. **VWAP's side of the day doesn't say which way volatile spells go, not robustly: KILL
    (2026-12-03, note does-vwap-tell-which-way-volatile-spells-go, `kestrel volatile-study
    --signal vwap`; a study, not a trial).** From the Zarattini-Aziz VWAP paper (SSRN
    4631351), keeping only its direction: the daily close above or below the day's VWAP
    (from hourly bars, 00:00 UTC), on BTC and ETH, findings 9's frame (next 7 days,
    non-overlapping, 0.22% hurdle), on two kinds of volatile day:

    | | (A) Daily volatile regime (decides) | (B) 4h model's warning |
    |---|---|---|
    | Weeks after up / down | -1.03% (38) / +0.41% (37) | +2.20% (119) / -0.24% (96) |
    | 1. Direction (spread, P) | -1.43%, P 21%: KILL | +2.45%, P 95%: TREND |
    | 2. Up side pays | -1.03%: **Fail** | +2.20%, P 98%; other days' up weeks +0.78%: pass |
    | 3. Beyond MACD (where they disagree) | 62 weeks, -1.10%, P 13%: **Fail** | 173 weeks, -0.01%, P 49%: **Fail** |
    | MACD on the same weeks | +3.70%, P 98% (findings 9 reproduced exactly) | -0.05%, P 49% |

    By the note's rule this is KILL on (A), which decides, and (B) fails test 3 too. On the
    daily regime VWAP points the wrong way (not significantly), where MACD's direction
    held. On the 4h warning it looks better: the up side paid and MACD showed nothing on
    the same weeks. But the beyond-MACD test, sampled on its own as the note fixed, finds
    nothing; inside test 1's sample the same comparison reads +1.65% over 97 weeks (a check
    run after the result, information only). So the 4h result depends on which
    non-overlapping weeks are drawn: fragile, a lead at most. Deciding nothing: by coin on
    (B), BTC +0.70% (P 66%), ETH +4.23% (P 97%), SOL (4h only) +6.87% (P 96%), so BTC carries
    none of it; VWAP and MACD agreed on 53-55% of volatile weeks. This matches the
    replication the note cited: VWAP's intraday signal was mostly an artefact of costs and
    the years tested. The working hypothesis stands: volatility signals say size, and a
    direction signal on top (MACD, stablecoins, VWAP) hasn't given a long-only edge. Note
    rejected (Luke, 2026-12-03).

53. **Sizing trend-vol-target by downside volatility helps in-sample and hurts on the one
    unseen run: FAIL (2026-12-03, note sizing-trend-vol-target-by-downside-volatility,
    strategy trend-downside-vol; 4 trials).** From the direction deep research: Bitcoin's
    volatility rises more on up-moves, so total volatility sizes down in rallies;
    downside volatility (the root mean square of negative daily log returns, times
    sqrt(2)) should not. Each run against trend-vol-target on the same market, period,
    warm-up and costs (trend-vol-target rerun unsaved, so not a new trial):

    | Run | Downside version | trend-vol-target | Holding (its Sharpe) |
    |---|---|---|---|
    | BTC 2020-01 to 2025-10 | **1.264** (DD -47%) | 1.237 (-48%) | 1.067 |
    | ETH 2020-01 to 2025-10 | **1.328** (-40%) | 1.287 (-38%) | 1.119 |
    | SOL 2020-08 to 2025-10 | **1.713** (-45%) | 1.576 (-42%) | 1.408 |
    | BTC on Coinbase 2015-11 to 2017-08 (unseen by this variant) | 2.441 (-27%) | **2.554** (-24%) | **2.547** |

    By the note's rule this FAILS: it beat trend-vol-target on 3 of 4 runs but not the
    Coinbase one the note required, and on Coinbase it fell below holding at its exposure
    (test 2). Better on the three heavily searched markets, worse on the one it hadn't
    seen: the shape a fitted improvement takes. Its drawdowns were deeper on ETH and SOL,
    as expected when rallies stop trimming the position. Crypto pool 924 trials, luck bar
    Sharpe 2.30; 928 across all pools. Note rejected (Luke, 2026-12-03).

54. **Market-wide negative funding: the paper's effect is on our data, but not beyond
    ordinary falls at 95%: KILL, narrowly (2026-12-03, note
    does-market-wide-negative-funding-mark-a-bottom, `kestrel direction-study
    negative-funding`; a study, not a trial).** BTC days whose mean funding was in the
    bottom tenth of the previous 180 days (first day of a run, 7+ days apart), 2020-07 to
    2025-10, against days with ordinary funding and a 3-day return within 25% of the
    event's: every bottom-tenth day was followed by +0.40% over 24 hours (282 days;
    the paper reported +0.506%), so the headline reproduces.

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. At least 30 events | 35 | Pass |
    | 2. Next-day excess over matched falls, 95% interval above zero | +0.86%, [-0.08%, +1.94%] | **Fail** |
    | 3. Next day above a 0.17% round trip | +0.92% | Pass |

    By the note's rule this is KILL: the interval reaches just below zero. It is the
    reversals family's closest call: the 7-day excess was +2.49% (information), but ETH
    the same way went the other way (37 events, next day -0.69%, excess -0.72%, 7-day
    -1.64%). The note named this a new who-pays story inside a rejected family, so the
    family stays rejected; a second look needs time going forward. Note rejected (Luke,
    2026-12-03).

55. **Absorbed taker buying: too few weeks to tell: INSUFFICIENT (2026-12-03, note
    does-absorbed-taker-buying-lead-the-next-week, `kestrel direction-study
    absorbed-buying`; a study, not a trial).** BTC and ETH Sunday closes, 2017-08 to
    2020-08 (the history findings 14 didn't read), flat or down weeks whose taker-buy
    share was in the top fifth of the previous 52 weeks: only 6 such weeks (30 needed),
    against 89 other flat or down weeks. Next week +2.36% against -0.26% (P 82%); BTC 1
    week, ETH 5. High taker-buy weeks are rarely down weeks, which the note's estimate of
    the sample missed. Across all 212 weeks the next week rose +0.13% per SD of taker
    share (information). Nothing decided; a second look needs more coins or time. The note
    stays open for more data (Luke, 2026-12-03). Version 2 (the same rule and window on 11 more
    exploration-half coins, each paying its own spread: BNB, EOS, LTC, LINK, NEO, ETC, ONT,
    FET, IOTA, ZRX, ONG) found 26 event weeks, still under 30: INSUFFICIENT again. And the
    new coins pointed the other way: their 20 events averaged -4.75% the next week against
    +2.36% for v1's 6; pooled, -3.16% against -1.02% for the other flat or down weeks (P 30%),
    against a mean round trip of 0.39%. Across all 839 weeks the next week rose +0.89% per SD
    of taker share (information: the share itself leans up, the absorbed-down-week case
    doesn't). By the note's rule it stays open; what the added data says is that v1's sign
    was the small sample. Taken as enough, v2 fails tests 2 and 3; the note was rejected
    (Luke, 2026-12-03).

56. **After a volatility warning, a coin above its VWAP with MACD up beat what BTC explains,
    by the frozen test; higher-beta coins did not trend more; and the pass is fragile:
    PROCEED, with caveats (2026-12-03, note do-higher-beta-coins-trend-more-after-volatility,
    `kestrel direction-study beta-continuation`; a study, not a trial).** Findings 52's
    ETH/SOL lead, asked on 15 coins never used this way (BNB, DOGE, LINK, LTC, DOT, GALA,
    ATOM, AAVE, ETC, FET, ICP, SAND, HBAR, CAKE, GRT), each with its own fitted 4h model;
    an event is a 4h warning, the close above the day's VWAP and MACD up; outcome the next
    week less beta times BTC's (beta over 90 days), 2021 to 2025-10:

    | Test | Result | |
    |---|---|---|
    | 1. At least 50 event dates | 372 dates, 622 events | Pass |
    | 2. Abnormal week above zero, P >= 90% | +1.64%, P 97% | Pass |
    | 3. Raw week above a 0.22% round trip, P >= 90% | +2.77%, P 99% | Pass |
    | 4. The abnormal week rises with beta | -8.67% per unit of beta, P 0% | **NO** |

    By the note's rule this is PROCEED, and the answer to Luke's question is NO: the higher
    a coin's beta, the less it beat BTC's explained move, so the ETH/SOL split was not a
    beta effect. On non-warning days the same signal did worse than BTC explains (-0.96%,
    671 dates), and without the MACD condition the edge halved (+0.80%).
    Checks run after the result (information, not part of the verdict) say the pass is
    fragile. Neighbouring events share most of their week, which resampling by date treats
    as independent: resampled by calendar week (177 weeks) the abnormal mean is +0.48%,
    P 66%, 95% interval [-1.55%, +2.76%]; by month, P 33%. The median event's abnormal week
    was -1.54%, and without the top and bottom 5% of events -0.18%: a few large weeks carry
    the mean. By year +6.6% (2021), -1.4% (2022), +0.5% (2023), +2.5% (2024), -4.1% (2025).
    And the 15 coins were chosen by volume over 2021-25, the same years tested; coins that
    rally draw volume, so the raw returns are flattered (as G1's list was). Lesson for the
    method: with overlapping weekly outcomes, a date bootstrap overstates confidence;
    findings 54's near-miss used the same method. A strategy note from this would need
    week- or month-block statistics and data nobody has seen. Closed as validated (Luke,
    2026-12-03): a lead, not a strategy.

57. **The volatility-warning continuation basket beats its coins and BTC on Sharpe, but 2021
    made it, and it fails luck, walk-forward, start dates and the drawdown limit: FAIL 4 of
    8 (2026-12-03, note volatility-warning-continuation-basket-on-15, `vol-continuation-15`;
    9 trials, 6 distinct settings).** Findings 56's study as a trading rule: up to 3 of its
    15 coins, a third each, held 7 days after a 4h warning with the close above VWAP and MACD
    up. 2021-01 to 2025-10, 330 USDT, each coin's own costs:

    | Test | Result | |
    |---|---|---|
    | 1. Edge | Sharpe 1.16 vs 0.76 (BTC held; the 15 coins held equally also 0.76, `own-15-basket`, at 83% exposure and -72% drawdown) | Pass |
    | 2. Luck | Deflated 0% (932 trials) | FAIL |
    | 3. Walk-forward | Beat holding in 1 of 5 windows; the last (2025 H1) -58.7% | FAIL |
    | 4. Start dates | 43% of 35 two-year windows | FAIL |
    | 5. Costs | Break-even 140 bps vs 33 (4.2x) | Pass |
    | 6. Trades | 986 | Pass |
    | 7. Drawdown | -61% | FAIL |
    | 8. Neighbours | hold 4, 5, 9, 11 days: all beat holding; ROBUST | Pass |

    By year: +1,240% (2021), -42%, +148%, +63%, -46% (2025; the 15 coins held equally +448%,
    -67%, +107%, +70%, -37%). Without 2021, +25% against BTC's +47%. 45% average exposure,
    42x turnover a year, costs 1,614 USDT on a 330 start. Overlap (information): daily
    correlation 0.42-0.51 with trend-vol-target and G1, 0.25 with trend-vol-target SOL; BTC
    beta 0.56. Disclosed: the robustness tool moved hold_days to 4, 5, 9 and 11 rather than the
    note's 5 and 10, and the walk-forward grid was 5, 7, 10, so 6 distinct settings were
    trials, not the note's 3. The note's own rule rejects it only if test 1 fails (it didn't)
    or its holdout year fails; the holdout year on the 10 unread coins (`vol-continuation-10`
    against `own-10-basket`) has not been run. Read with findings 56: the study's edge and
    this backtest's both rest on 2021, and the last year in each lost. Rejected without its
    holdout run (Luke, 2026-12-03), so those 10 coins' holdout year stays unread.

58. **The four pursued strategies in one account: the highest Sharpe in Kestrel (1.68), a
    -38% drawdown, and only just better than G1 alone; it earns a combined paper account by
    its note's rule (2026-12-03, note pursued-strategies-combined-in-one-account,
    `pursued-mix`, 1 trial).** Trend-vol-target on BTC, ETH and SOL and G1, a quarter of
    equity each, netted per coin daily; 2020-01 to 2025-10, 330 USDT, each coin's costs:

    | Test | Result | |
    |---|---|---|
    | 1. Edge | Sharpe 1.68 vs 1.07 for BTC held (+1,186% vs +271% at its 38% exposure); G1's 8 coins held equally 1.17 (-79% drawdown) | Pass |
    | 2. Luck | Deflated 7% (933 trials) | FAIL |
    | 3. Walk-forward | Nothing to choose, so the tool can't run; by hand, the mix's Sharpe beat BTC held in 4 of 8 six-month windows from 2022 (and own-8-basket in 4 of 8): not most | FAIL |
    | 4. Start dates | 72% of 47 two-year windows | Pass |
    | 5. Costs | Break-even 411 bps vs 19 (21.5x) | Pass |
    | 6. Trades | 1,447 (0 refused at the minimum) | Pass |
    | 7. Drawdown | -38% | Pass |
    | 8. Neighbours | No settings of its own | n/a |
    | Added: beats the best single sleeve | 1.68 vs G1 1.65 (trend-vol-target ETH 1.29, BTC 1.24, SOL 1.58 from 2020-12) | Pass, by 0.03 |

    Each sleeve was re-run alone, unsaved, with today's code over the same period. What the
    mix buys is the ride more than the Sharpe: volatility 28.5% a year, worst month -11%,
    drawdown -38% against G1's -37% and trend-vol-target BTC's -48%, and without 2021 still
    +362% (BTC +280%). Disclosed: the components were chosen from 930 trials and every one
    has spent its holdout, so this is in-sample; G1's weights are re-targeted daily here
    rather than drifting between Sundays; SOL's sleeve sits in cash until its warm-up fills.
    By the note's rule (test 1 and the added test pass) it earns a combined paper account
    beside the separate ones; opened 2026-12-03 as testnet account pmix (Luke).

59. **A bigger account would not have changed any basket verdict: at 5,000 USDT every Sharpe
    is the same to two decimals and 0 of 8 verdicts move (2026-12-03, note
    does-the-5-usdt-minimum-distort-the-basket, `kestrel min-order-study`; a study, not a
    trial).** Luke asked whether more capital would let failed ideas work. Costs here are
    percentages, so the only thing account size changes is which orders fall under Binance's
    5 USDT minimum. Eight basket strategies and the comparisons they were judged against,
    re-run with today's code at their own cash and at 5,000 USDT, unsaved:

    | Pair | Sharpe at 330 / 5,000 | Comparison | Refused orders at 330 / 5,000 | Beats it |
    |---|---|---|---|---|
    | trend-basket, top 10 | 0.70 / 0.70 | large-basket top 10, 0.55 | 14 / 0 | yes, both |
    | high-anchor | 0.78 / 0.78 | large-basket top 20, 0.36 | 10 / 9 | yes, both |
    | low-vol-3 | 0.83 / 0.83 | large-basket top 20, 0.25 | 10 / 2 | yes, both |
    | xs-momentum, top 3 | 0.34 / 0.34 | BTC held, 1.07 | 22 / 5 | no, both |
    | eth-btc-value | 0.55 / 0.55 | btc-eth-half, 0.70 | 34 / 0 | no, both |
    | vol-continuation-15 | 1.16 / 1.16 | own-15-basket, 0.76 | 18 / 23 | yes, both |
    | G1 (pursued) | 1.57 / 1.57 | own-8-basket, 1.08 / 1.07 | 0 / 0 | yes, both |
    | trend-trio (watch, 990) | 1.61 / 1.61 | trio-hold, 1.31 | 0 / 0 | yes, both |

    The refused orders were small sells of drift (a few USDT), so leaving them undone barely
    moved anything; the orders still refused at 5,000 are dust (rounding remainders worth
    0.00 USDT, checked on vol-continuation-15), which no account size would fill. The baskets that "beat" their comparison here failed on other
    tests (drawdowns, BTC held, luck, walk-forward), which size doesn't touch. Today's code
    refuses far fewer orders than the saved runs did (high-anchor 214 then, 10 now; the
    warm-up, findings 33, removed most), so findings 5's "13.6% of orders below the minimum"
    no longer describes the engine. Answer: account size is not a reason to revisit any of
    these; it would only matter for designs holding more coins than 3, a new setting each.

60. **The four btc-regime paper accounts each beat holding at their exposure in the holdout
    year on ETH and SOL, but this was a second look at a spent year (2026-12-04, notes
    holdout-year-for-btc-regime-trend-on-eth, -sol, holdout-year-btc-regime-fully-in-eth,
    -sol; information only, no trials, no decision changed).** Luke asked for every paper
    account to have a holdout record. ETH and SOL's year had been read for trend-vol-target
    (2026-11-15) and its fall was known, so this can't count as a fresh test, and the
    untouched-coin test (findings 49, 5 of 10 coins) remains the one that judges the rule.
    btc-regime-trend: ETH -2.0% (Sharpe 0.09) against -13.6% for ETH at its 35% exposure;
    SOL -1.7% (0.09) against -14.6% at 30%. Fully in (no volatility sizing, the brf
    accounts): ETH -0.1% (0.16) against -15.2% at 39%; SOL -3.8% (0.05) against -16.6% at
    34%. Worst drawdowns -23% to -34%, against -60% and -67% for holding. Like trend-vol-
    target on the same coins, the rule mostly earned its gap by being out of a falling
    market. Across all ten paper strategies, 300 USDT split equally on 2025-11-01 would have
    ended near 285 USDT (-5.0%, the stablecoin ETH account's -28% the biggest loss); without
    the two stablecoin accounts, near 295 (-1.8%). Holding ETH lost 41% and SOL 49%.

61. **A what-if, not a result: 300 USDT split equally across the ten paper strategies on
    2024-12-01 would have been near 307 USDT on 2026-10-31 (+2%), or 316 (+5%) without the two
    stablecoin accounts, against near 170 (-43%) for the same coins held in full (2026-12-04,
    Luke's question; no new data read, no trials).** Each strategy's saved backtest from
    2024-12-01 to 2025-10-31 is chained with its recorded holdout year (findings 60 and the
    holdout table):

    | Account | Dec 2024 to Oct 2025 | Holdout year | Total | Coin held in full |
    |---|---|---|---|---|
    | trend-vol-target BTC | -6.4% | -2.4% | -8.6% | -19.5% |
    | trend-vol-target ETH | +19.7% | -7.1% | +11.2% | -39.1% |
    | trend-vol-target SOL | -18.0% | +2.6% | -15.9% | -59.8% |
    | G1 | -7.5% | +0.0% | -7.5% | -19.5% (BTC) |
    | stablecoin-vol-hold BTC | +12.6% | -7.7% | +3.9% | -19.5% |
    | stablecoin-vol-hold ETH | +8.0% | -28.2% | -22.4% | -39.1% |
    | btc-regime-trend ETH | +41.0% | -2.0% | +38.2% | -39.1% |
    | btc-regime-trend SOL | -10.0% | -1.7% | -11.5% | -59.8% |
    | btc-regime fully in ETH | +58.0% | -0.1% | +57.9% | -39.1% |
    | btc-regime fully in SOL | -18.4% | -3.8% | -21.5% | -59.8% |

    It flatters: the two btc-regime ETH accounts carry almost all of the gain, and their first
    eleven months are in-sample (the backtests the rule was chosen on); G1's holdout year
    traded BTC and 7 unseen coins, not its paper account's 8; the month from 2026-11-01 is
    left out rather than read outside a note. In the rising part (BTC +14%), trend-vol-target
    and G1 on BTC lost money, the cost of being partly out. Every strategy but stablecoin ETH
    beat its coin held in full, mostly by being out of the falls; exposure-matched holding,
    the pass test, is the tighter comparison.

62. **Residual momentum made G1 no better: Sharpe 1.48 against 1.57 for plain G1 on the same
    coins and period, and no gentler in BTC's falls (2026-12-04, note
    residual-momentum-in-g1-s-rule, Part A; run 20261203-232833-f5702a; 24 trials, crypto pool
    958, luck bar Sharpe 2.30; 960 across pools).** G1's rule with one change, the ranking:
    each coin's 90-day residual return beyond BTC's beta (a year's regression, Blitz, Huij and
    Martens 2011), over the residuals' volatility. 2018-08 to 2025-10, 330 USDT:

    | | Sharpe | Return | Max drawdown | Exposure | Trades |
    |---|---|---|---|---|---|
    | Residual momentum | 1.48 | +2,819% | -38% | 29% | 451 |
    | G1, 90-day return (re-run, unsaved) | 1.57 | +3,608% | -37% | 29% | 456 |
    | Own 8 coins held equally | 1.08 | +3,512% | -79% | 81% | 292 |

    The note's added test A1 (at least plain G1's Sharpe) fails, so by its rule Part A fails
    and no holdout year was read; the 7 unread coins stay unread. The crash claim fails as
    well: on the 129 days BTC fell more than 5%, it lost 1.81% a day on average against G1's
    1.78%. The scorecard: FAIL 2 of 8 (luck 1%; walk-forward beat holding in 5 of 11
    windows, though out-of-sample Sharpe was 1.60); edge (1.48 against 1.08 for its coins
    held), start dates (62%), costs (break-even 498 bps against 24), trades, drawdown and
    robustness (every one of 22 neighbours beats holding; median 1.47) pass. Turnover was
    the same as G1's (12.9x equity a year against 12.7x). Why it adds nothing here: with 8
    large coins whose returns are mostly BTC's, removing BTC's part leaves a small, noisy
    residual; G1's edge comes from its regime gate (out of the market when BTC falls), which
    both versions share. The robustness grid moved every parameter, so the trial count (24)
    is above the note's estimate (10-20).

63. **Cash-and-carry still passes on OKX's retail terms, but with less to spare: +5.0% a
    year against +6.6%, and 2022 lost 11% (2026-12-05, note cash-and-carry-on-okx-s-retail-perps,
    Part 1; hypothetical; 1 trial, crypto pool 959).** A licensed retail route to shorting
    now exists: OKX Australia Financial Pty Ltd (AFSL 379035) issues USDT perps to assessed
    retail clients at up to 2x, over the counter (PDS dated 2026-04-29). The rule of findings
    17, unchanged, priced on OKX's own spot and swap daily candles (so the basis is modelled
    for the first time), with OKX's funding (its archive starts 2021-09 and has a gap from
    2021-10 to mid 2022-01; Binance's fills every missing settlement hour: 66% of the
    settlements earned are OKX's own), OKX's taker fees (10 bps spot, 5 bps swap) and the
    1.45x margin call on the swap's own high. 2020-01 to 2025-10, 303 weeks:

    | | A year | P(mean week > 0) | Drawdown | 2022 | Trades | Margin calls |
    |---|---|---|---|---|---|---|
    | On OKX's terms | +5.0% | 99% | -11.4% | -11.1% | 68 | 13 |
    | Same, Binance's funding throughout | +6.4% | | -6.7% | | | |
    | Findings 17 (Binance funding, no basis) | +6.6% | 100% | -6.6% | -5.9% | 53 | 14 |

    By year: 2020 +9.9%, 2021 +21.2%, 2022 -11.1%, 2023 +1.9%, 2024 +8.7%, 2025 +1.1%. Where
    it came from (summed weekly): funding +36.3%, basis -0.1%, costs -7.3%. The basis, the
    original's unknown, turned out to be negligible; the gap to the original is OKX's
    funding (lower than Binance's, and more often negative in 2022) and its higher spot fee.
    Weeks held: BTC 88%, ETH 82%, SOL 56% (SOL's OKX swap lists 2021-01-22; 10 wanted weeks
    unpriced). The Binance-funding run (+6.4%) reproduces the original (+6.6%), so the
    simulator matches it. All five of the original's tests pass, the stablecoin one by a
    point (5.0% against 4%); since 2023 it has made +1.9%, +8.7% and +1.1%, near or under a
    stablecoin. By the note, Part 2 (the holdout year, unread) is allowed; the year is known
    to have fallen, which is when carry has done worst. A finding about OKX's archive: each
    monthly file is dated at midnight UTC+8, the previous day in UTC; reading the month from
    the date dropped one month in nine until it was read from the file name instead.

64. **Cash-and-carry fails its holdout year on OKX: +0.2% against a 4% stablecoin (2026-12-05,
    note cash-and-carry-on-okx-s-retail-perps, Part 2; read once, not a trial).** The same
    rule on OKX's terms, 2025-11-03 to 2026-10-26 (51 weeks), every funding settlement OKX's
    own (1,094 of about 1,095 a coin): +0.2% on equity, P(mean week > 0) 77%, drawdown -0.6%,
    17 trades, no margin calls. It was hedged most weeks (BTC 88%, ETH 75%, SOL 57%), but
    funding earned only +1.5% of equity in the year and costs took 1.3%: the leveraged longs
    who pay carry were scarce in a falling year, so the 7-day filter found barely positive
    funding and the hedge collected almost nothing. The drawdown test passes (-0.6% against
    a limit of -22.9%); the 4% test fails, so Part 2 fails. (The note's Binance-funding
    comparison is empty for this year: Binance funding is stored only to the holdout.) The
    record since 2023 now reads +1.9%, +8.7%, +1.1% and +0.2% on OKX's terms: a stablecoin
    has done about as well with no counterparty, margin or derivatives account.

65. **The perp-listing short can't be tested on the holdout year: Binance no longer lists a
    perp after a coin's spot run, so the event no longer happens (2026-12-05, note
    the-perp-listing-short-on-the-holdout-year; a revival for "too weak to tell"; INSUFFICIENT;
    holdout read once, 1 trial, crypto pool 960).** The revival's one change was more data:
    the perps first listed from 2025-11 to 2026-10. Binance's archive (every funding symbol
    ever, delisted ones included) has 937 USDT-M perps; 36 were new on coins with spot bars
    outside the confirmation half, and every one of them launched on or before its spot
    listing (11 the same day, 25 before spot existed). None had the 60 days of spot before
    it that the event needs, so there were 0 new events against the 10 the note required,
    and nothing is decided. The pooled run reproduces the original exactly (102 events, 73
    trades, 29 skipped for a full book, 15 close-outs, funding -18.1%, mean trade +2.31%, P
    80%; +11.4% to 2026-11, Sharpe 0.23, drawdown -56.3%), a check on the code. What it says
    about the idea: findings 18's who-pays story (pessimists can't short a small coin until
    its perp arrives after a run) described a listing pattern Binance has stopped using; the
    effect, if real, has no events going forward, so the short can't be traded and the exit
    rule ("don't hold a coin through its first month of perps") applies only to older
    listings. The family's one revival of this mode is spent.

66. **Currency value earned about what the literature says, but not enough to tell from
    luck: KILL (2026-12-05, note does-real-exchange-rate-value-pick-currencies, `kestrel
    fx-study fx-value`; a study, not a trial).** Picked for independence from the crypto
    trend bet (Luke, 2026-12-05); the forex deep research's fourth candidate, expected to
    die. Each month-end, the 8 currencies ranked on the 5-year change in their real exchange
    rate against USD (spot from our OANDA closes, CPI as first published: 188 OECD editions
    refetched with six years of history each); long the 2 cheapest, short the 2 dearest at
    0.5 each, held a month through the USD pairs, the economic-momentum study's costs and
    factors; 187 months, 2007-05 to 2022-12:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Gross mean, Newey-West t at least 2 | +0.31% a month, t +1.46 | **Fail** |
    | 2. Net of spreads and the 1% markup | +0.15% a month | Pass |
    | 3. Alpha over carry and trend, t at least 2 | +0.34% a month, t +1.72 | **Fail** |
    | 4. Positive in both halves and from 2010 | +0.27%, +0.36%; from 2010 +0.17% | Pass |
    | 5. Positive without its best year (2008) | +0.21% | Pass |
    | 6. Tests 1 and 2 on 00:00 UTC days | gross +0.16% (t +0.83), net -0.00% | **Fail** |
    | 7. Positive with each currency left out | 8 of 8 (+0.19% to +0.38%) | Pass |

    By the note's rule this is KILL, and the closest any forex idea has come: the sign held
    everywhere it was asked to (both halves, after 2010, without 2008, without any one
    currency), but the size wasn't enough to tell from luck. Gross Sharpe 0.38 (+3.8% a year)
    sits inside the published 0.3-0.5 for simple value; the markup on 1.67x average pair
    gross took half, leaving +1.8% a year (Sharpe 0.18) with a -27% drawdown (AUD account
    -24%). The note said beforehand that a true Sharpe of 0.4 would reach t of about 1.6 in
    this sample; it reached 1.46. Its failure mode is *too weak to tell*. Disclosed, a
    deviation from the note: test 6's 00:00 UTC run covers only 2010-01 to 2022-11 (155
    months), not the same months, because our UTC daily candles start in 2005-01 and the
    signal needs closes 60 months earlier; the verdict doesn't rest on it (tests 1 and 3 fail
    on New York days). Deciding nothing: it was an insurance trade, as the risk reading says
    it shouldn't be: +22.9% in 2008-08 to 2008-12 while the carry factor lost 24.9%
    (correlation with carry -0.38, with trend -0.28, with economic momentum -0.06, with the
    forex carry run -0.49); by year 2008 +21.9% and 2009 +13.6%, then 2010 -6.2% and 2014
    -10.7%, and positive every year from 2015 (+0.6% to +9.3%). Revised CPI changes nothing
    (+0.33%, t 1.56); without CHF over the EUR/CHF floor +0.30%. Long JPY and GBP most, short
    AUD, NZD and USD most; turnover 8.1x a year. Overlap with the crypto trend bet:
    correlation +0.30 with trend-vol-target on BTC, but over only 35 shared months (2020-22).
    As money (the study's net months compounded, no new run): 330 USDT became 403 over
    15.6 years (+1.3% a year), 92 of 187 months up; 2008 +19.9%, 2014 -12.1%, from 2015
    between -1.5% and +6.8% a year. Japan's CPI missing for the last 4 decisions, New Zealand's for 4. Note rejected (Luke,
    2026-12-05).

67. **Month-end hedge flows do move currencies into the 4pm fix, by a hair: PROCEED
    (2026-12-05, note do-month-end-hedge-flows-move-currencies-into, `kestrel fx-study
    month-end-fix`; a study, not a trial).** The first forex idea to pass a study. Picked for
    independence (Luke, 2026-12-05), from Melvin and Prins (2015): on each month's last
    weekday, a currency whose stock market beat the US's over the month falls in the hour
    before the London 4pm fix, as equity funds reset their hedges. Data: OANDA hourly bid/ask
    for the 7 USD pairs and 8 local-currency stock indices (Yahoo), 189 month-ends 2007-04 to
    2022-12, every currency-month present; a trade wherever the equity gap passed 2% (one
    hour, no financing, the full bid/ask paid):

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Slope after the 2015 reform, t at most -2 (clustered by month) | -0.0121, t -2.06 (665 currency-months) | Pass |
    | 2. Net per trade, 95% interval by month above zero | +3.7 bps, [+0.2, +7.0] (648 trades) | Pass |
    | 3. Both halves | +5.2 bps (2007-14), +2.2 bps (2015-22) | Pass |
    | 4. Without its best year (2022) | +2.6 bps | Pass |
    | 5. Each currency left out | 7 of 7 (+3.3 to +4.5 bps) | Pass |
    | 6. At least 60 trades | 648 | Pass |

    By the note's rule this is PROCEED: a strategy note may follow, with counted trials in the
    forex pool. Read it as thin: test 1 cleared by 0.06 of t and test 2's interval by 0.2 bps;
    the effect is about 12 bps of the currency per 10% of equity gap, close to the paper's 14.
    Deciding nothing: before the reform the slope was steeper (-0.0169, t -2.97), over the whole
    span -0.0146 (t -3.61); gross +5.9 bps a trade, of which the spread took 2.3; the next hour
    gave back 4.5 bps (a reversal, as the paper found: the price impact is temporary, which is
    what a liquidity provider is paid for); the second-last weekday's fix earned +1.5 bps (less;
    no sign of being front-run a day early); by year mostly positive, but 2021 -24.3 bps a
    trade (38 trades) and 2022 +14.9 (54), 2007 and 2012 flat. Checked after the result
    (information only): the dollar fell 2.4 bps on average over the month-end fix hour, and
    the trades that sold the dollar earned +4.7 bps (396, interval above zero) against +2.1
    for those that bought it (252, interval [-3.9, +9.2] bps): part of the edge is that
    unconditional month-end dollar weakness, which a strategy note should separate out. As
    money it is tiny, as the note said beforehand: one unit a trade summed to +0.24 a unit over
    15.8 years, about 1.5% of one unit a year (roughly A$7 a year on this account at 1x).
    Independent, as hoped: monthly P&L correlates +0.04 with forex trend, -0.12 with forex
    carry, +0.01 with trend-vol-target on BTC (35 months). The hourly data from 2023 is
    unread: a strategy's holdout is still clean.

68. **As an account the month-end fix flow beats the dollar's month-end drift and every
    test but luck: FAIL on the deflated Sharpe (2026-12-05, note
    trading-the-month-end-hedge-flow-into-the-4pm, `kestrel fx-study month-end-fix-account`,
    run 20261205-112527-2a74e2; 1 trial, forex pool 3, luck bar Sharpe 0.39; 965 across
    pools).** Findings 67's rule as an A$500 account, 3/7 of equity a trade, one hour at the
    London 4pm fix, the full bid/ask, P&L in AUD; 2007-04 to 2022-12:

    | Test (all needed) | Result | |
    |---|---|---|
    | 1a. Sharpe above zero after the spread | 0.53 (95% CI 0.03 to 1.03) | Pass |
    | 1b. Above the control (sell USD at every month-end fix, same trades) | 0.53 vs 0.03 | Pass |
    | 2. Deflated Sharpe at least 95% (forex pool) | 71% | **Fail** |
    | 3. Sharpe above zero in half the 2-year windows | 7 of 7 | Pass |
    | 4. Break-even spread at least 2x | 2.6x | Pass |
    | 5. 30+ trades, drawdown within -50% | 648 round trips, -5.6% | Pass |
    | 6. Net P&L positive on 5 of 7 currencies | 6 of 7 (EUR -3.05 AUD) | Pass |

    By the note's rule this FAILS, and the neighbours (1% and 3%) were not run. Its failure
    mode is *too weak to tell*. The doubt findings 67 raised is answered: the dollar's
    month-end drift on the same trades earned nothing (Sharpe 0.03), so the edge is the
    flow, not the drift. As money: A$500 became 553.46 over 15.7 years (+0.65% a year), on
    1.24% volatility; the spread took 33.52 AUD of a gross 87. Every year positive but 2007
    (flat) and 2021 (-21.82 AUD, the one large loss, then 2022 +18.70); longest underwater
    885 days. Why luck fails at Sharpe 0.53 against a bar of 0.39: the account is flat on all
    but 12 days a year, so daily returns have kurtosis 352, and the deflated Sharpe's
    correction for fat tails is large; that is the measure working, not a reason to set it
    aside. Disclosed: the report's "1296 trades" counts fills (in and out); the note's tests
    use the 648 round trips. Independent of everything held: monthly correlation +0.04 with
    forex trend, -0.12 with forex carry, +0.01 with trend-vol-target on BTC (35 months). The
    note's rule says reject; Luke kept it on watch (2026-12-05), pending more data, then
    rejected it and dropped the strategy when its revival failed (findings 69).

69. **On six more currencies the month-end fix flow isn't there: the revival FAILS, and the
    7-currency result now reads as luck or a G10-only effect (2026-12-05, note
    the-month-end-hedge-flow-on-13-currencies, `kestrel fx-study month-end-fix-wider`, run
    20261205-113955-2680bf; a revival for *too weak to tell*, one change: more currencies; 1
    trial, forex pool 4, luck bar Sharpe 0.43; 966 across pools).** The unchanged rule on
    NOK, SEK, SGD, ZAR, MXN and TRY, chosen by data coverage before any of their prices were
    read, added to findings 68's seven; 2007-04 to 2022-12:

    | Test (all needed) | Result | |
    |---|---|---|
    | A1. The 6 alone: slope negative, t at most -2 | -0.0006, t -0.23 (1,114 currency-months) | **Fail** |
    | A2. The 6 alone: net per trade above zero | -6.7 bps (637 trades) | **Fail** |
    | B1a. 13-currency account, Sharpe above zero | -0.27 | **Fail** |
    | B1b. Above its control | -0.27 vs -0.42 | Pass |
    | B2. Deflated Sharpe at least 95% | 0% | **Fail** |
    | B3. Half the 2-year windows | 3 of 7 | **Fail** |
    | B4. Break-even spread at least 2x | no profit | **Fail** |
    | B5. Trades, drawdown | 1,285, -6.5% | Pass |
    | B6. Positive on 9 of 13 currencies | 6 of 13 (all 6 new ones lost) | **Fail** |

    By the note's rule this FAILS on both parts. Part A is the clean test (data no rule had
    read), and it found no slope at all (findings 67's was -0.012 on the seven), so the
    flow didn't merely lose to wider spreads: it wasn't there before them. A$500 became
    479.01 (13 currencies at 3/13 a trade); the 6 alone lost (453.44, Sharpe -1.06); TRY
    lost most (-19.47 AUD, -17.11 without 2018 and 2021). Code check: the 7 alone at 3/7
    reproduce findings 68 exactly (553.46, Sharpe 0.53). Disclosed: SEK's daily index starts
    2008-11-20, not the note's 2008-10-31, so SEK traded from 2008-12 (20 months out). What
    it says: either the effect is specific to the G10 currencies that global equity funds
    hedge most, or the seven-currency result (deflated 71%) was luck; this data can't tell
    which, and the rules allow this mode's revival once, so it is spent. The note's rule says
    reject this note and the strategy note: both rejected and the strategy dropped (Luke,
    2026-12-05).

70. **A network ensemble's doubt says nothing about trend-vol-target's weeks: KILL, wrong
    sign (2026-12-06, note does-a-network-ensemble-s-doubt-flag-trend-vol, `kestrel
    doubt-study`; a study, not a trial; Luke's pick after a reading note advised against).**
    Five numpy networks (4 price inputs, 8 tanh units, seeds 0-4), refit monthly on the 730
    days before, rows only once their week had ended; doubt is their spread, ranked against
    the coin's own earlier doubt. Days trend-vol-target held BTC, ETH or SOL (default
    settings), 2019-12 to 2025-10 (SOL from 2022-12): 4,181 days in 69 months.

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. High-doubt weeks worse, interval below zero | +0.62% a week [-0.78%, +1.96%] | **Fail** |
    | 2. Worse on 2 of 3 coins | BTC +1.36%, ETH +0.11%, SOL +0.09%: none | **Fail** |
    | 3. Worse in both halves | -0.10% then +1.25% | **Fail** |
    | 4. Beyond volatility, doubt t <= -2 | coefficient -0.0001, t -0.00 (vol t -0.15) | **Fail** |

    By the note's rule this is a KILL, and not a weak one: the gap points the other way on
    every coin. Information lines say why: the doubt didn't track the ensemble's own errors
    (correlation of doubt with the mean forecast's absolute error +0.025), and the mean
    forecast had no skill (correlation with the outcome -0.016). An ensemble whose members
    disagree at random about a forecast that is itself noise can't flag anything; this is
    the reading note's main risk (a few thousand daily rows, far below the millions where
    published results come from), now measured. The power stated in the note (about 2% a
    week) was met: the interval's half-width is 1.4%. Code: walk-forward with no lookahead
    (tested on truncated history), ranks from earlier days only. Result in
    data/studies/ensemble-doubt.json. The note's rule says reject it: rejected (Luke,
    2026-12-06).

71. **A published intraday trend rule holds on 13 unseen years of the Nasdaq but FAILS 2 of 9:
    luck and drawdown (2026-12-07, note an-intraday-trend-rule-on-the-nasdaq-before-2020,
    `kestrel ix-backtest`; P7's first note; 9 trials, index pool luck bar Sharpe 0.77; 975 across
    pools).** A viewer's rule (5-minute breakout with a rising average, efficiency ratio and the
    noise band; 2x ATR stop, 3.5x ATR trail, flat at 15:55), its settings from a 3,750-setting
    search on 2020-25, run on OANDA CFD bid/ask. Reproduction (seen, 2020-24): +171.2R, 834
    trades, PF 1.48, 5 of 5 years: the published shape. Verdict, NAS100 2007-2019 (unseen):

    | Test (all needed) | Result | |
    |---|---|---|
    | 1. Sharpe above 0 and the always-long control | 0.93 vs 0.47 | Pass |
    | 2. Deflated Sharpe at least 95% | 74% (9 trials) | **Fail** |
    | 3. 2-year windows | 11 of 12 | Pass |
    | 4. Years positive (9 of 13) | 10 of 13 | Pass |
    | 5. Break-even spread 2x | 3.1x | Pass |
    | 6. Trades | 2,070 | Pass |
    | 7. Drawdown within -50% | -51.4% | **Fail** |
    | 8. Neighbours pass test 1 | 4 of 4 (+228R to +288R) | Pass |
    | 9. Beats 95% of 200 random directions | 200 of 200 (best +139.5R) | Pass |

    +252.7R, PF 1.26, about +19R a year against +34R in 2020-24: weaker, as a rule picked on
    recent years usually is, but present, a plateau, and no coin flip came near it. It fails
    the two tests a thin edge fails: luck, and a drawdown from its tails (without its best 5%
    of trades -284R; 2013 -43.6R; 1,432 days without a high). At 1% risk the 2012-13 run
    compounds to -51.4%; a smaller risk is a new note version, never a rescue of this one.
    Other indices (reported): Dow +149.7R (Sharpe 0.57 vs control 0.51), Russell +56.6R (0.22
    vs 0.36), S&P 500 -26.9R (its feed misses more candles: 2017 has 166 of 257 full
    sessions). The prediction (strongest where institutions trade most, weakest on the
    Russell) half holds: the Nasdaq leads, but the S&P 500 is worst. Failure mode: *too weak
    to tell*. The note's rule says FAIL; the status waits for Luke.

72. **The Nasdaq intraday rule on BTC and ETH: FAIL on all 8 runs; 5 minutes is eaten by costs,
    ETH hourly comes closest (2026-12-07, note the-nasdaq-intraday-trend-rule-on-btc-and-eth,
    `kestrel ci-backtest`; 8 trials, crypto pool luck bar Sharpe 2.31 from 968; 983 across
    pools).** Findings 71's rule, unchanged, on Binance spot 2020-01 to 2025-10 in the New York
    session (NYSE days), at its own 5 minutes and on hourly bars built at :30; long only (spot)
    and both sides (hypothetical shorting); 17 bp a round trip; notional capped at 1x equity.
    The cost gate, measured before the note froze, said 5 minutes costs 0.31R (BTC) and 0.25R
    (ETH) a trade, more than the Nasdaq's whole gross edge (0.19R); hourly 0.10R and 0.08R.

    | Run | Trades | Total R | PF | Sharpe vs holding | Windows | Max DD |
    |---|---|---|---|---|---|---|
    | BTC 5m long | 394 | +32.6R | 0.98 | 0.00 vs 1.07 | 2 of 8 | -23.3% |
    | ETH 5m long | 390 | +26.8R | 1.02 | 0.10 vs 1.12 | 2 of 8 | -27.1% |
    | BTC 1h long | 146 | +4.6R | 1.11 | 0.20 vs 1.07 | 3 of 8 | -7.2% |
    | **ETH 1h long** | 142 | **+27.6R** | **2.02** | **1.06 vs 1.12** | 5 of 8 | -5.2% |
    | BTC 5m both | 790 | -62.9R | 0.77 | -0.99 vs 1.07 | 2 of 8 | -55.3% |
    | ETH 5m both | 768 | -9.8R | 0.91 | -0.35 vs 1.12 | 2 of 8 | -43.1% |
    | BTC 1h both | 268 | +1.3R | 1.00 | 0.04 vs 1.07 | 3 of 8 | -12.2% |
    | ETH 1h both | 248 | +21.4R | 1.33 | 0.63 vs 1.12 | 2 of 8 | -10.5% |

    No run beats holding at the same exposure (test 1), so no neighbours ran; every deflated
    Sharpe is 0%. At 5 minutes the cost gate held: long-only ends near flat in money (BTC's R
    is positive only because the 1x cap shrinks its narrow-stop winners below 1% risk), both
    sides lose. ETH hourly long-only is the one shape: +0.19R a trade, t 2.55 alone, -5.2%
    drawdown; but the best of 8 (about 1 in 25), BTC hourly made nothing, and it trails
    holding ETH. The ETF-years prediction is mixed (ETH hourly stronger a year from 2024, BTC
    5m weaker).

    **A flaw in the note's own control (test 9).** The note placed each day's random entries on
    the days the rule itself traded. The rule trades only on days that break out, so a random
    long early on such a day buys a move the rule only detected later: the control borrows the
    rule's day choice and beats it (ETH hourly long: random median +53.6R against the rule's
    +27.6R; BTC 5m long +133.2R against +32.6R). Test 9 is recorded as run (FAIL, 0 of 200 on
    every long-only run) and says nothing either way. On the both-sides runs only the side
    is random, which cancels the day choice: ETH hourly's sides beat 193 of 200 (+21.4R
    against a median of -6.3R), the one clean positive. The two follow-up notes run the same day (ETH hourly on its unseen 2017-2019
    history; SOL hourly; findings 73) place random entries on random trading days instead.

    Failure modes: 5 minutes *edge eaten by costs* (as the gate said); hourly *below holding at
    the same exposure*, ETH hourly long-only also *too weak to tell*. The note's rule says FAIL;
    rejected (Luke, 2026-12-07). The Nasdaq note (findings 71) is unaffected: a different market.

73. **ETH hourly does not confirm: -5.0R on its unseen 2017-2019, and the same rule on SOL
    makes +0.8R (2026-12-07, notes the-intraday-trend-rule-on-eth-hourly-before and
    the-intraday-trend-rule-on-sol-hourly, `kestrel ci-backtest --note`; 1 trial each, crypto
    pool 970, luck bar Sharpe 2.31; 985 across pools).** The two follow-ups to findings 72's
    best run (ETH hourly long-only, +27.6R on 2020-2025, the best of 8), frozen before the ETH
    5-minute candles for 2017-08 to 2019-12 were downloaded (248,407 candles; 18 gaps over 5
    minutes, the longest 33.6 hours, reported and left as they are). Rule, engine and costs
    unchanged; test 1 also needs a Sharpe above zero; random entries on random trading days
    (findings 72's correction).

    | Run | Trades | Total R | PF | Sharpe vs holding | Random entries beaten | Confirmation |
    |---|---|---|---|---|---|---|
    | ETH 1h long, 2017-09 to 2019-12 | 35 | -5.0R | 0.44 | -1.12 vs 0.04 | 73 of 200 | does not confirm |
    | SOL 1h long, 2020-09 to 2025-10 | 97 | +0.8R | 1.02 | 0.05 vs 1.19 | 175 of 200 | does not confirm |

    Both FAIL test 1, so no neighbours ran. ETH lost in each of 2017, 2018 and 2019 (the
    prediction was weaker but positive); SOL made nothing, against holding SOL's Sharpe of
    1.19 (the prediction was at least ETH's +0.19R a trade; it made +0.01R). The corrected
    control behaves as a control should: random entries on random days lose a little (median
    -3.6R on ETH, -5.5R on SOL), where findings 72's same-day control made +53.6R on ETH,
    which confirms that control's flaw. Read together with findings 72: in crypto the rule's
    one promising run did not hold on unseen history or on an unseen coin, so ETH hourly's
    +27.6R looks like the best of 8 rather than an edge. Failure mode for the crypto family:
    *failed out of sample* (ETH hourly) and *edge eaten by costs* (5 minutes). Both notes
    rejected (Luke, 2026-12-07).

74. **Dealer gamma does not explain the Nasdaq rule: REFUTED, the wrong way round
    (2026-12-07, note dealer-gamma-and-the-nasdaq-intraday-rule, `kestrel ix-study gamma`; 4
    looks, index pool 13 trials).** Findings 71's saved trades, 2011-05 to 2019-12, split by
    the previous trading day's S&P 500 dealer gamma (SqueezeMetrics' GEX, downloaded after the
    note froze; negative on 7.1% of days, so the sign split held without the fallback). The
    prediction was that short-gamma days (dealers hedging with the move) carry the rule:

    | Index | Short-gamma days: trades, mean R | Other days | Difference [95%, months resampled] |
    |---|---|---|---|
    | NAS100 | 102, -0.247R (PF 0.61) | 1,300, +0.146R | **-0.393R** [-0.606, -0.158] |
    | SPX500 | 98, -0.353R | 1,226, -0.007R | -0.346R [-0.549, -0.142] |
    | US30 | 89, -0.147R | 1,212, +0.062R | -0.210R [-0.431, -0.008] |
    | US2000 | 111, -0.321R | 1,337, +0.036R | -0.358R [-0.563, -0.137] |

    On every index the rule loses on short-gamma days, significantly; both side predictions fail
    too (the S&P 500 is not positive there; the Russell's gap is no smaller). Negative GEX is
    rare and clusters in selloffs (2011, 2015, 2018), where the rule's breakouts reverse rather
    than run. By the gex's rank against its previous year (information), the lowest third
    is the best third on the Nasdaq, S&P 500 and Dow (+0.19R, +0.15R, +0.17R a trade), so
    the relation is not a simple line: low but positive gamma is good, negative is bad. That
    pattern was seen after the test and is a lead for a note at most, never a finding. The
    gamma story for why the Nasdaq works and the S&P 500 doesn't is closed; the S&P 500 is
    flat on ordinary days (-0.007R), so its loss is not a gamma effect. Process: the first
    download was stored as text and its checksum failed on reading (the file has CRLF line
    ends); before the study read it, the copy was deleted and the file downloaded again as
    bytes (same SHA-256 as recorded, 2f644d5e). REFUTED; the note rejected (Luke, 2026-12-07).

75. **The low-gamma-rank pattern does not hold on 2020-2024: REFUTED (2026-12-07, note
    low-dealer-gamma-and-the-nasdaq-rule-2020-2024, `kestrel ix-study gamma-rank`; 1 look,
    index pool 14 trials, 990 across all pools).** Findings 74's lead, written down after it
    was seen, then checked on trades it had not touched: findings 71's 834 Nasdaq trades,
    2020-2024 (all labelled, none left out), split by the previous trading day's gex ranked
    against its previous 252 trading days. The prediction was that the bottom third earns
    more a trade than the rest:

    | Rank third | Trades | Mean R | Total R |
    |---|---|---|---|
    | Low (the prediction) | 251 | +0.100R (PF 1.20) | +25.1R |
    | Middle | 249 | +0.409R | +101.7R |
    | High | 334 | +0.133R | +44.4R |

    Low against the rest: -0.151R a trade (95% from months resampled: -0.372 to +0.077), so
    REFUTED. On 2011-2019 the order was low, middle, high; on 2020-2024 the low third is the
    worst. Information: gex was negative on 13.9% of 2020-2024 days (7.1% before), and 117
    of the 251 low-rank trades fell on negative days (mean -0.089R), so in this period the
    bottom third is largely the short-gamma days findings 74 already found bad. The middle
    third's +0.409R is a pattern seen after the test, on the last research data this rule
    has; it is not a lead, since there is no unseen pre-holdout data left to check it on.
    The gamma rank does not explain where the Nasdaq rule earns; findings 74 and this close
    dealer gamma as an explanation for it. REFUTED; the note rejected (Luke, 2026-12-07).

76. **The Nasdaq rule's forward record starts (2026-12-07, note
    a-forward-record-of-the-nasdaq-intraday-rule, `kestrel ix-study forward`; no result yet).**
    Findings 71's rule, unchanged, on NAS100 sessions that opened after the note was frozen
    (02:24 UTC on 2026-12-07): no trading, and nothing fetched or computed before a checkpoint
    (docs/rules.md, forward records). Fixed before the first forward session: the first session
    2026-12-07; the collapse check at session 252 (2027-12-07) against a floor of Sharpe
    -0.74 (5th percentile of 2,000 one-year paths of findings 71's 2007-2019 daily R, median
    0.93, which matches that run's Sharpe); the verdict at session 756 (2029-12-07), one trial
    in the index pool: forward Sharpe above zero and above the always-long control's, and
    2007-2019 joined with the forward years clearing the luck bar. Expected after publication:
    a Sharpe near 0.45; at that, three years have about a 10% chance of a significant result,
    so the record mostly guards against a collapse. None of these numbers moves.

77. **GARCH(1,1) and EWMA forecast volatility better than the 30-day window on every coin,
    but not clearly enough to earn a note (2026-12-10, research/volatility/compare.py,
    `kestrel.volatility`; forecasts only, no trials).** Luke's request, from a video's list of
    trading maths. The rule was committed (45f9b7a) before the run: GARCH earns a note only if
    its 30-day QLIKE beats the rolling window's on all three coins with a Diebold-Mariano t
    below -2 on each (EWMA instead if it ties GARCH). Each forecaster is made at the close from
    returns up to then; GARCH is refitted monthly on all returns before it; every window ends
    before the holdout. 30-day horizon, QLIKE (lower is better) and DM t against rolling:

    | Coin (forecasts) | Rolling 30 days | EWMA 0.94 | GARCH(1,1) | GARCH vs rolling | EWMA vs rolling | GARCH vs EWMA |
    |---|---|---|---|---|---|---|
    | BTC (2,237, 2019-08 to 2025-10) | 0.501 | 0.415 | 0.332 | t -1.70 | t -3.37 | t -1.05 |
    | ETH (2,237, 2019-08 to 2025-10) | 0.378 | 0.309 | 0.284 | t -1.78 | t -2.97 | t -0.68 |
    | SOL (1,147, 2022-08 to 2025-10) | 0.586 | 0.480 | 0.344 | t -0.90 | t -1.72 | t -0.56 |

    Neither clears the rule: GARCH's t is above -2 on all three coins, EWMA's on SOL. The
    30-day window stays; no note. Every point estimate favours the alternatives, so this is
    *too weak to tell*, not "no". At 7 days the picture is the same (GARCH t -2.14, -1.94,
    -1.04). Two cautions for any later note: GARCH reverts to the long-run variance of its
    whole expanding sample (BTC 70%, ETH 90%, SOL 120% a year), so after 2022 it forecast
    above what came (mean log of forecast over realised variance +0.47 to +0.75, against
    about 0 for rolling), and sizing by it would mostly mean holding less, which the
    exposure-matched test sees through; and QLIKE punishes under-forecasting more, which
    rewards that lean. Fitted parameters are typical (persistence 0.96-0.98).

78. **Outside evidence: a published test of a well-known futures scalper's livestream finds no
    edge in his taught rule, his live trades as a rule, or order-flow triggers on the Nasdaq
    (2026-12-16, a YouTube review; read, not run here; no trials).** Information only, from the
    video's own numbers (Nasdaq futures, about 2020-01 to 2026-11; whether costs are in is not
    stated):

    | Rule tested in the video | Trades | Result | Robustness |
    |---|---|---|---|
    | As taught: break of the prior day's value area, pullback to a low-volume node, strong candle; stop behind the pullback, 2.5R target | 1,925 | +7.5R (about 0.004R a trade) | 72 variants; 2 of 72 pass the video's significance test. +49R since the livestream (June 2025), a run luck gives about 3% of the time; after it 3 of 4 variants made money, before it most lost |
    | His live trades as a rule: first 30 minutes break outside the value area, buy the breakout bar's high, 2R target, stop to break even at 1R | over 2,000 | -130R to -170R | All 72 variants lost; roughly flat since the livestream |
    | Order flow, aggressor: a 30-lot or larger market order in the trend's direction at the level (tick data, 09:00-11:00 New York, 2024-01 to 2026-11) | 1,027 | -200R | 19 of 20 random directions did better; the plain-candle version on the same days +27R |
    | Order flow, absorption: a large order against the trade and price does not move | 517 | -59R | 108 variants (size 20-40, stops, targets, distances): best +3R, none significant |

    What it means here. (1) Order flow fails on a second market with real exchange prints,
    matching our record: order-flow Model 2 had no edge before costs on ETH and SOL 5m
    (findings table, dropped 2026-11-16) and absorbed taker buying was too weak to tell twice
    (findings 55). That a coin beat it 19 times in 20 is not a lead: trading it backwards,
    chosen after the result, is a setting picked on the outcome. (2) Value-area and
    low-volume-node rules can't be built faithfully here: the OANDA index CFD candles carry no
    traded volume, so a volume profile would need paid futures data. (3) Disclosure: Nasdaq
    2020 to 2026-11 has now also been read by value-area, opening-breakout and order-flow
    rules, so for any rule of those shapes those years are seen (docs/rules.md already
    counts them seen for intraday trend rules); 2005-2019 is still unread by them. (4) A
    contrast, not a test: the video's live copy (fixed 2R target, out at break even after
    1R) lost on the Nasdaq over years where findings 71's rule (no target, an ATR trail)
    made +171R. Entries differ, so it proves nothing, but it fits findings 71: that rule
    lives on its tail (without its best 5% of trades, -284R), which a fixed target cuts off.
    (5) The video says one of the trader's other models held up on data it had never seen;
    if that is published with its rule, it may meet the entry bar for an index note judged
    on 2005-2019 (research/backlog.md).

## The holdout year (2025-11 to 2026-10)

Reserved on 2026-10-31, before any research, and read once on 2026-11-14 for the two watched
strategies, under rules frozen in advance (notes `holdout-weekly-momentum-eth`,
`holdout-trend-vol-target-btc`). Both coins fell, so each strategy's return was compared with
holding the same coin at the strategy's average exposure.

| Strategy | Return | Holding at same exposure | Worst drawdown | Holding's drawdown | Verdict |
|---|---|---|---|---|---|
| Trend-vol-target, BTC | -2.4% | -8.9% (33%) | -11% | -47% | Pass |
| Weekly momentum, ETH | -25.1% | -16.7% (43%) | -35% | -60% | Fail |
| Monthly rotation BTC/ETH/SOL, 180 days (read 2026-11-15) | -31.5% | -6.6% for BTC (25%) | -32% | -47% | Fail |
| Monthly rotation with a MACD filter (read 2026-11-15; one-sided) | -25.2% | -5.4% for BTC (21%) | -31% | -47% | Fail |
| Trend-vol-target, ETH (read 2026-11-15) | -7.1% | -12.2% (32%) | -16% | -60% | Pass |
| Trend-vol-target, SOL (read 2026-11-15) | +2.6% | -13.8% (28%) | -19% | -67% | Pass |
| BTC-regime rotation G1, top 3 of BTC + 7 unseen large coins (read 2026-11-16) | +0.0% | -4.7% for BTC (18%) | -11% | -47% | Pass |
| BTC-regime rotation G2, top 1 of BTC + 3 unseen large coins (read 2026-11-16) | -22.6% | -5.7% for BTC (22%) | -23% | -47% | Fail |
| Stablecoin hold sized by volatility, BTC (read 2026-11-22; watch, rejected note) | -7.7% | -14.7% (53%) | -20% | -47% | Pass |
| Stablecoin hold sized by volatility, ETH (read 2026-11-22; watch, rejected note) | -28.2% | -18.1% (46%) | -29% | -60% | Fail |
| BTC regime rule on 10 untouched coins (read 2026-12-01; findings 49) | +1.7% as an equal-weight book; beat holding at its exposure on 5 of 10, trend-vol-target on 3 of 10 | -16.6% for the ten held in full | -21% to -37% | -20% to -60% | Fail |
| BTC regime rule, ETH (read 2026-12-04, a second look at a spent year; findings 60) | -2.0% | -13.6% (35%) | -23% | -60% | Pass (information only) |
| BTC regime rule, SOL (read 2026-12-04, as above) | -1.7% | -14.6% (30%) | -31% | -67% | Pass (information only) |
| BTC regime rule fully in, ETH (read 2026-12-04, as above) | -0.1% | -15.2% (39%) | -26% | -60% | Pass (information only) |
| BTC regime rule fully in, SOL (read 2026-12-04, as above) | -3.8% | -16.6% (34%) | -34% | -67% | Pass (information only) |
| Cash-and-carry on OKX's retail perps (read 2026-12-05; hypothetical, findings 64) | +0.2% | 4% stablecoin bar | -0.6% | n/a | Fail |

On Sharpe the verdicts are the same (trend -0.06 vs -0.57 for holding; weekly -0.74 vs -0.57;
rotation -1.21 vs -0.57 for BTC). Rotation lost more than BTC held in full while only a
quarter invested: its months in the market were in ETH and SOL, which fell further.
The stablecoin pair (notes `holdout-stablecoin-vol-hold-btc`, `-eth`, Luke's request) was read
after its scorecard had failed, as evidence for its watch decision only, with the year already
known to have fallen; the note fixed a split as a split. It is paper-traded from 2026-11-21
(scs-btc, scs-eth). DefiLlama's stablecoin history is revised after the fact: a week after
download, 1,233 of its days differed (median 0.14%, largest 1.7%) and the 4-week growth flag
flipped on 34 of 3,253 days, so every stablecoin backtest leans on one reconstruction. The
paper runner appends new days and never rewrites saved ones.
One falling year is a small sample: the pass is support for paper trading, not proof of an
edge, and the holdout can't be used again for either strategy.

## Every hypothesis

Deflated Sharpes in this table are as of each test's date. The luck bar has risen since
(880 trials, Sharpe 2.28, on 2026-11-26), so each is lower today; see the luck bar above.

| Strategy | Market | Result | Decision |
|---|---|---|---|
| Trend following + volatility targeting | BTC 1d | Beat exposure-matched holding (Sharpe 1.21 vs 1.07); beat holding in only 2 of 7 walk-forward windows; deflated 28%; passed the holdout | Pursue (paper trading) |
| Trend following + volatility targeting (first test, 2026-11-12) | ETH 1d | Walk-forward Sharpe 0.28, a third of in-sample, under an older rule | Superseded: finished 2026-11-15 (below), pursue |
| Channel breakout | BTC, ETH 4h | Sharpe under half of holding; failed walk-forward on both | Drop |
| Structure pullback | BTC, ETH 4h | +0.06R a trade, P(> 0) 63% against 90% needed | Drop |
| Level retest | BTC, ETH 4h | Lost money; worse than buying the breakout | Drop |
| Rising trendline bounce | BTC, ETH 4h | P(> 0) 83% against 90%; worse than without the line | Drop |
| Falling trendline breakout | BTC, ETH 4h | Lost money; a plain breakout made money | Drop |
| Falling wedge breakout | BTC, ETH 4h | +0.17R a trade, P(> 0) 86% against 90% | Drop |
| Pivot reversal (no regime filter) | BTC, ETH 1h | No edge before costs; 0.15R of costs a trade | Drop |
| Monday range pullback | BTC, ETH 1h | The raw-effect study found Monday's range no different; never run | Drop |
| Cross-sectional momentum, top 5 | All coins 1d | -92% drawdown, Sharpe 0.69 vs 1.07 for BTC (v1 void: faulty spread model) | Drop |
| Fear & Greed contrarian | BTC, ETH 1d | +20% vs +1,087% holding BTC; -86% on ETH | Drop |
| Buy big down days | BTC, ETH 1d | +21% vs +42% for BTC at the same exposure; +19% vs +60% on ETH | Drop |
| Funding crowding filter on holding | BTC, ETH 1d | BTC Sharpe 1.07 vs 1.07; ETH 0.87 vs 1.12 | Drop |
| Funding crowding filter on trend | BTC, ETH 1d | BTC 1.27 vs 1.21 for 84% of the return; ETH worse | Drop |
| Trend across a 10-coin basket | Top 10 coins 1d | Drawdown -41% vs -85%, Sharpe 0.95 vs 1.07 for BTC | Drop |
| Volatility-managed holding | BTC, ETH 1d | Below the market at the same exposure on both | Drop |
| Nearness to the 52-week high | Top 20 coins 1d | -64% vs +10% for the same coins held equally | Drop |
| One-week momentum | ETH 1d | Full scorecard: passes all but luck. Beat exposure-matched holding (Sharpe 1.23 vs 1.12); walk-forward beat holding in 4 of 7 windows; deflated 29%; slightly below holding on unseen ETH 2017-19 (0.13 vs 0.15); failed the holdout | Drop |
| One-week momentum | BTC, SOL 1d | Below holding on both (BTC 0.94 vs 1.07, SOL 1.08 vs 1.24) | Drop |
| BTC/ETH rotation | BTC, ETH 1d | Sharpe 1.06 vs 1.07 for BTC, same drawdown | Drop |
| BTC-led weekly momentum | ETH, SOL 1d | Below holding on every window | Drop |
| Crash brake on weekly momentum | ETH 1d | Sharpe 1.21 vs 1.23 without it; drawdown -41.4% vs -41.6%; 16 of 29 trips sold a dip that recovered | Drop |
| Crash brake on trend-vol-target | BTC 1d | Sharpe 0.91 vs 1.21; return +272% vs +639%; drawdown -45.9% vs -48.3% | Drop |
| Regime filter on trend-vol-target | BTC 1d | Sharpe 0.64 vs 0.69 (2021-05 to 2025-10); the plain rule already holds 13% in volatile spells | Drop |
| 4h regime filter on trend-vol-target (a second try at the row above, disclosed) | BTC, ETH, SOL 1d, 2020-12/2021-08 to 2025-10 | Sharpe 0.41/0.63/0.12 vs 0.64/0.72/0.78 for the plain rule; fails its adoption test on all three | Rejected (Luke) |
| Forex trend, 12-month time-series momentum (textbook; first forex trial) | 10 forex pairs 1d, 2006-02 to 2022-12 | -30%, Sharpe -0.07, drawdown -58%, 2 of 8 two-year windows; +2.3%/yr before costs, eaten by spread and a ~2.8%/yr financing markup at 2.8x gross | Rejected (Luke) |
| Forex carry, towards the higher yield where it beats the 1% markup (second forex trial) | 10 forex pairs 1d, 2006-02 to 2022-12 | -50%, Sharpe -0.37, drawdown -60%; earned +103 AUD financing, lost ~350 on prices, mostly 2007-08 (-13%, -47%) | Rejected (Luke) |
| Study: MACD direction in volatile spells | BTC, ETH 1d | Spread +3.70% a week (up +1.63%, down -2.00%), P = 98%: TREND | Study passed |
| Study: rising attention (Wikipedia) | BTC, ETH 1d | Next week +0.65% after rising attention vs +0.74%; P 46%: KILL | Drop |
| Study: extreme fear | BTC, ETH 1d | Next week +0.27% after Extreme Fear vs +0.59%; P 39%: KILL | Drop |
| Ride volatile spells in MACD's direction | BTC, ETH 1d | Weekly hold: BTC Sharpe -0.13 vs 0.53 holding; ETH 0.42 vs 0.46; 0 and 1 of 5 walk-forward windows; 26 and 19 trades; robustness no edge / fragile. Daily switch no better | Drop |
| Monthly rotation with a MACD filter (Luke's idea, after the holdout) | BTC/ETH/SOL 1d 2018-25 | Sharpe 1.41 vs 0.74 for BTC; walk-forward 6 of 11 windows, out-of-sample 1.77; robust (every neighbour 1.26-1.49); passes 7 of 9 tests, fails drawdown (-50.7%, limit 50%) and luck (deflated 57%). Designed after seeing where the plain rotation failed, so hindsight can't be ruled out; failed its one-sided holdout (-25.2% vs -5.4% for BTC at its 21% exposure) | Drop |
| BTC and gold rotation | BTC/PAXG 1d 2020-08 to 2025-10 | Sharpe 0.54 vs 1.01 for BTC; 19 trades; walk-forward 3 of 6 | Drop |
| ETH/BTC relative value (hold the cheap one, else half each) | BTC/ETH 1d 2018-25 | Sharpe 0.74 vs 0.70 for half each (its added test, barely) and 0.74 for BTC; drawdown -87.5%; walk-forward 5 of 11; paid 140 USDT in costs against 7 for half each; deflated 5% | Drop |
| Cost re-check at BNB fees (7.5 bps a side) | Trend-vol-target BTC; rotation | Verdicts unchanged: trend Sharpe 1.21 -> 1.23 (deflated 38%, walk-forward 2 of 7); rotation plain 1.25, MACD 1.41. Costs were never what held them back | - |
| Study: stablecoin supply growth | BTC, ETH 1d 2018-25 | Next week +0.78% after 4-week supply growth vs -0.38% after shrinkage; spread +1.17%, P 91% (bar 90%): PROCEED. Little overlap with momentum (past week rose 54% vs 45-50%). Caveats: P only just clears the bar; pooled BTC and ETH weeks are not independent; DefiLlama's history is a reconstruction | Study passed |
| Hold while stablecoin supply grows | BTC, ETH 1d 2018-25 | Beat holding at the same exposure on both coins (Sharpe 0.81 vs 0.74 BTC, 0.75 vs 0.68 ETH; in the market 74% of the time) but fails five tests: walk-forward 4 and 5 of 11, start dates, 27 trades (30 needed), drawdown -66% and -80%, deflated 4-6% | Watch |
| Monthly rotation with a stablecoin filter | BTC/ETH/SOL 1d 2018-25 | Sharpe 1.19 (below the plain rotation's 1.25) vs 0.74 for BTC; drawdown -59%; walk-forward 3 of 11; deflated 32% | Drop |
| Study: volatile spells split by stablecoin growth | BTC, ETH 1d | In volatile spells the weeks after growth averaged -0.75% vs +0.71% after shrinkage (53 and 22 weeks; P 21%): KILL. The opposite sign to the idea, though not significant; on other days growth still led (+0.82% spread, P 80%) | Drop |
| Trend-vol-target with a stablecoin vote | BTC 1d 2020-25 | Sharpe 1.22 vs 1.23 for the plain strategy (its added test) and 1.07 for BTC; walk-forward 2 of 7; deflated 37%. The vote adds nothing | Drop |
| Stablecoin hold sized by volatility | BTC, ETH 1d 2018-25 | Better than the plain hold: Sharpe 0.87 vs 0.74 (BTC) and 0.87 vs 0.68 (ETH); drawdowns -57% and -51% (limit 50%); walk-forward 5 and 6 of 11; deflated 9% and 8% | Watch (with the stablecoin hold) |
| Trend-vol-target, finished on ETH and SOL (2026-11-15) | ETH 1d 2020-25; SOL 1d 2020-08 to 2025-10 | Both match BTC's standard (fail only luck and out of sample). ETH: Sharpe 1.24 vs 1.12, +896% vs +573% at the same exposure, drawdown -38%, deflated 33%, walk-forward 2 of 7. SOL: Sharpe 1.52 vs 1.24, +1,211% vs +553%, drawdown -42%, deflated 59% (the best in Kestrel), walk-forward 2 of 6. The same rule beats holding on all three major coins | Both passed their holdouts: pursue (Luke) |
| Trend-vol-target on BTC, ETH and SOL together (a third each) | 3 coins 1d 2020-25, 990 USDT | Sharpe 1.59 vs 1.31 for holding a third of each (its added test: pass) and 1.07 for BTC; +1,021%; drawdown -42% vs -85% for the held thirds; in the market 39% of the time; break-even 376 bps vs 18; robust. Fails luck (deflated 59%) and out of sample (2 of 7 windows), like each coin alone. The highest Sharpe in Kestrel | Watch |
| Cost gate: 1m/5m change of character + fair value gap (YouTube S2/S3) | BTC, ETH, SOL 1m and 5m | Stops only, no outcomes (not a trial). Median stop 6-19 bp on 1m and 15-45 bp on 5m, so a 22 bp round trip costs 0.5-3.9R a trade; break-even win rate at 4R 30-97% instead of 20%. FAILS on 17 of 18 (coin x bar size x all hours / NY open); SOL 5m at the NY open MARGINAL (0.49R) | Not built (Luke's call) |
| Cost gate: 1m/5m order flow Model 2, failed breakdown back to the point of control (YouTube batch 2 C) | BTC, ETH, SOL; 5m 2020-25, 1m 2024-11 to 2025-10 | Stops only (not a trial); delta from each bar's taker-buy volume. 1m FAILS on 5 of 6 (median 0.45-1.30R of a 17 bp round trip). 5m (680-884 setups a coin at all hours): BTC FAILS (0.53R), ETH and SOL MARGINAL (0.36R, 0.26R), SOL at the New York open CARRIES (0.18R, 45 setups). The setup's own target (the point of control) sits a median 0.9-1.7R away, so even the carrying cases need about 50-62% wins to break even | Tested anyway (Luke); failed, below |
| YouTube batches 2-3, run 2026-11-15 (eight frozen notes, 22 settings, 280 trials with robustness) | | Every one FAILS the scorecard; all fail luck (deflated 0-43%) | Notes rejected (Luke) |
| Turn of the month | BTC 1d 2018-25 | Sharpe 0.37 (last 0/first 1) and 0.68 (5/3) vs 0.74 holding; walk-forward 5 and 4 of 11 | Drop |
| Bollinger pullback, coin basket | Coins 1d 2020-25 | Sharpe 0.54 / 0.82 / 0.32 (3% limit / 7% / BTC filter) vs 1.07 for BTC; walk-forward beat BTC in 2, 1 and 0 of 7 windows | Drop |
| Squeeze breakout | BTC, ETH 1d 2018-25 | Sharpe 0.61 vs 0.74 and 0.18 vs 0.68; 22 and 16 trades; walk-forward 0 of 11 on both | Drop |
| Monthly rotation BTC/ETH/SOL | 1d 2018-25 | Sharpe 1.13 / 1.25 / 1.26 (365/180/90 days) vs 0.74 for BTC, but drawdown -59% (limit 50%) and deflated 30-43%; walk-forward beat BTC in 3 of 11 windows on every lookback (the gains came from holding ETH and SOL in 2021) | Drop |
| RSI dip-buying | BTC, ETH 1d 2018-25 | Six settings, Sharpe 0.04-0.52 vs 0.74 (BTC) and 0.68 (ETH); walk-forward 0-3 of 11 | Drop |
| Basket breakouts | Coins 1d 2020-25 | Sharpe 0.85 (Bollinger) and 0.89 (20% off the low) vs 1.07 for BTC; drawdowns -77% and -62%; walk-forward 1 and 0 of 7 windows | Drop |
| Cross-sectional momentum top 3, 1-3 months | Coins 1d 2020-25 | Sharpe 0.38 vs 1.07; drawdown -95%; break-even cost 0; walk-forward 0 of 7 windows, out-of-sample Sharpe -0.28 | Drop |
| Candle pattern + MACD turn | BTC, ETH 4h 2020-25 | +0.05R and +0.17R a trade; beat 70% and 88% of random-entry paths (95% needed); Sharpe 0.17 vs 1.07 and 0.56 vs 1.12 | Drop |
| Study: Binance delisting announcement to removal | 80 delisted coins 1d, 21 announcements 2022-10 to 2025-09 | Day 1's open to the removal day's open: -39.8% on average (-41.9% vs BTC), P(< 0) 100%, after -31% on the announcement day; no rebound. EXIT RULE: sell held coins at once | Study passed (exit rule); an exit-rule note waits for an altcoin portfolio |
| Study: shorting the delisting window with perps (hypothetical) | 12 coins with a perp that traded to removal, 6 announcements 2024-02 to 2025-09 | Net at 2x after funding and 2x costs -7.8% (P > 0: 29%); 3 of 12 liquidated (HIFI +1,357%); funding -1.2%; 16 of 28 perps stopped before the spot removal. INSUFFICIENT (10 announcements needed) | No reason to hurry into derivatives for this |
| Order flow Model 2 (YouTube batch 2 C) | ETH, SOL 5m 2020-25 | ETH -81% (Sharpe -3.67, 790 trades, 30% won, -0.68R a trade); SOL -80% (-3.42, 637 trades, -0.73R); negative before costs on both; walk-forward 0 of 7 and 0 of 6; ETH no better than random entries (beat 19% of paths) | Drop (Luke) |
| CHoCH + FVG at the New York open (YouTube batch 1 S2) | SOL 5m 2020-08 to 2025-10 | -40%, Sharpe -0.92, 308 trades, 21% won, -0.55R a trade (about +0.04R before 0.59R of costs); walk-forward 1 of 6; no better than random entries (beat 79% of paths, 95% needed) | Drop (Luke) |
| Set and Forget, mechanical zones (YouTube batch 1 S1) | BTC, ETH 1H 2020-25 | BTC +0.6% (Sharpe 0.04) vs +12% held at the same exposure, 62 trades, +0.02R; ETH -6.2% (-0.18) vs +15%, 59 trades, -0.09R; costs small (0.06-0.07R): no edge before them; walk-forward 0 of 7 and 1 of 7; BTC no better than random entries (beat 50% of paths) | Drop (Luke) |
| Trend-vol-target, unchanged, on gold and currencies (Luke) | PAXGUSDT 1d 2020-08 to 2025-10; EURUSDT 2020-25; GBPUSDT 2020-07 to 2023-12 | Fails on all three. Gold +40% (Sharpe 0.58) vs +56% for gold held at the same exposure (Sharpe 0.93), robust and walk-forward 1 of 6, 0 of 35 start windows; costs were 75 of its 206 USDT before costs, mostly an assumed volume-band spread likely too high for gold, but even near-zero spread would only tie holding. EUR -20% (Sharpe -0.68) and GBP -21% (-0.88), negative before costs. On these markets the 50% volatility target always caps at 100%, so it is the trend votes alone | Drop (Luke) |
| Exploration graduate: BTC regime + coin trend, volatility-sized | 180 confirmation-half altcoins 1d, first bar to 2025-10 | Searched on the other 181 coins; run once here: beat holding's Sharpe on 149 of 180 coins (83%), 427 of 771 walk-forward windows (55%), median Sharpe 0.57. PASS (both above half) | Validated; pursued on ETH and SOL (below) |
| Study: low funding as a next-week coin picker | Exploration half + BTC/ETH/SOL 1d, 234 weeks 2020-09 to 2025-10 | Slope -0.26% a week per SD (P(> 0) 9%); top fifth -0.16% a week vs the average coin; as money -87% after costs (drawdown -98%), the crowded fifth -53%: KILL (the opposite sign to the idea) | Drop (Luke) |
| Study: buyer-led taker flow as a next-week coin picker | Same | Slope +0.17% a week per SD (P 86%, 90% needed); top fifth +0.52% a week vs the average coin (P 96%) but as money -38% after costs (drawdown -92%) against -57% for the average coin and +102% for BTC: KILL | Drop (Luke) |
| Exploration graduate: altcoin crash rebound (-30% in 7 days, hold 3) | 180 confirmation-half altcoins 1d | Beat holding on 111 of 180 coins (62%) but only 274 of 771 walk-forward windows (36%), median Sharpe 0.44. FAIL | Drop (Luke) |
| BTC regime + coin trend on ETH and SOL (Luke's question; not a confirmation) | ETH 1d 2020-25; SOL 1d 2020-08 to 2025-10 | Unchanged rule. ETH Sharpe 1.33 vs 1.12 held, +1,094% vs +398% at the same exposure, drawdown -35%; SOL 1.72 vs 1.24, +1,759% vs +380%, drawdown -32%; both above trend-vol-target on the same coins (1.24, 1.52). Pass edge, start dates (76%, 100%), costs (19x, 29x), trades, drawdown, walk-forward (4 of 7, 4 of 6) and robustness (94% of neighbours on both); fail only luck against the main bar (deflated 1%, 8%). Both coins' holdouts are already spent (trend-vol-target) | Pursue (Claude, delegated by Luke): paper trading |
| Exploration graduate G1: BTC-regime rotation, top 3 of 8 large coins | Own coins 2018-25 (engine); holdout year 2025-11 to 2026-10 on BTC + XRP, SUI, TRX, ADA, AVAX, UNI, ARB | Own coins (note btc-regime-rotation-g1-on-its-own-coins): Sharpe 1.55 vs BTC 0.74, +4,048% vs +149% at the same exposure, drawdown -37%, start dates 70%, costs 23x, robust (100% of 22 neighbours); fails luck (deflated 1%) and walk-forward (5 of 11, out-of-sample Sharpe 1.33 = in-sample). Holdout on unseen coins: +0.0% vs -29.2% for BTC held and -4.7% at its 18% exposure, drawdown -11%: PASS | Pursue (Luke): forward paper |
| Exploration graduate G2: BTC-regime rotation, top 1 of 4 large coins | Own coins 2018-25; holdout year on BTC + XRP, SUI, TRX | Own coins: Sharpe 1.51 vs 0.74, drawdown -36%. Holdout: -22.6% vs -5.7% for BTC at its 22% exposure: FAIL | Drop (Luke) |
| Short side: btc-regime-trend's mirror (hypothetical) | ETH, SOL 1d 2020-01 to 2025-10 | Sharpe 1.30 and 1.35 vs 1.47 and 1.64 long-only; short legs +13% (P 72%) and +6% (P 68%); beat long-only in 1 of 6 years each (2022). DROP by its note | Rejected (Luke) |
| Short side: G1 shorting its 3 weakest coins while BTC is 3% below its 50-day (hypothetical) | G1's 8 coins 1d 2020-01 to 2025-10 | Sharpe 1.13 vs 1.66; short leg -49% (loses before costs); drawdown -54%. DROP | Rejected (Luke) |
| Trend-vol-target long and short, (up - down votes) / 3 (hypothetical) | BTC, ETH, SOL 1d 2020-01 to 2025-10 | Sharpe 0.82, 0.84, 0.97 vs 1.23, 1.28, 1.45 long-only; short legs -46%, -35%, -38%. DROP | Rejected (Luke) |
| Long/short momentum, top 3 vs bottom 3 by 90 days, weekly (hypothetical) | Liquid exploration-half coins + BTC/ETH/SOL with a perp, 2020-01 to 2025-10 | +39%, Sharpe 0.44, mean week +0.13% (P 84%, 95% needed), beta -0.05, positive in 3 of 6 years; long leg +119%, short leg -50%. DROP | Rejected (Luke) |
| Cash-and-carry: spot long, perp short while 7-day funding is positive (hypothetical) | BTC, ETH, SOL 2020-01 to 2025-10 | +6.6% a year on equity, P 100%, 5 of 6 years positive, drawdown -6.6% (basis not modelled), 53 trades, 14 margin calls: NEEDS-SHORTING (passes every test; needs a real perp) | Needs shorting (Luke); dropped 2026-12-05 after its OKX holdout year (findings 64) |
| Cash-and-carry on OKX's retail perps, Part 1 (hypothetical) | BTC, ETH, SOL on OKX 2020-01 to 2025-10 | +5.0% a year, P 99%, drawdown -11.4%, 2022 -11.1%, 68 trades, 13 margin calls; basis -0.1%, funding 66% OKX's own | Part 1 PASS (findings 63); Part 2 FAILED, +0.2% in the holdout year (findings 64); rejected, cash-and-carry dropped (Luke, 2026-12-05) |
| The perp-listing short on the holdout year (revival, hypothetical) | Original 102 events + the holdout year's new perps | 0 new events: all 36 new perps launched on or before their spot listing; pooled run reproduces the original (+11.4%, Sharpe 0.23, drawdown -56%) | INSUFFICIENT (findings 65); rejected (Luke, 2026-12-05) |
| Study: a coin's first perp listing | 102 exploration-half coins (+ BTC/ETH/SOL), perps first listed 2020-01 to 2025-09 | 30 days after vs the other coins: -15.2% (P(< 0) 100%, 75% below zero), below all 200 placebo draws (median -1.3%); +100% in the 30 days before. Median-coin benchmark -5.5%, BTC -7.9%: EXIT RULE | Validated (Luke); a rule for the altcoin portfolio |
| Short new perp listings for 30 days, hedged with BTC (hypothetical) | Same 102 events, 3 slots, 2020-01 to 2025-10 | +11%, Sharpe 0.25, mean trade +2.3% (P 80%), 3 of 6 years positive, drawdown -56%; 15 squeeze close-outs, funding -18% of equity, 29 events skipped; unhedged -68%. DROP | Rejected (Luke) |
| Study: large token unlocks (2%+ of unlocked supply) | 122 unlocks on 12 exploration-half coins, 2020-25 (DefiLlama schedules) | 30 days before vs the other coins: +0.4% (P(< 0) 47%); the same coins on random days -4.5%: KILL. Insiders -7.1% (7 events), large-for-volume -2.1% vs +2.6% | Rejected (Luke) |
| Altcoin portfolio: G1's rule on a point-in-time universe, with delisting and new-perp exits | Exploration-half coins 1d, 2019-01 to 2025-10 (2019 cash) | +101%, Sharpe 0.53 vs 0.44 for the large-basket control (pass) but 1.10 for BTC at the same 17% exposure; neighbours 0.46-0.70; walk-forward 3 of 9; 2-year starts 32%; drawdown -33%; luck 0% | Drop (Luke) |
| Tori Trades trendline method, long only (Luke's request; chart pattern, disclosed) | BTC, ETH, SOL 4h, 2020-25 | +26/+45/+65%, Sharpe 0.41/0.57/0.82 vs 1.07/1.12/1.24 for the coin at the same 6-10% exposure; +0.17R to +0.40R a trade; drawdowns -18% to -25%. Fails test 1 on all three | Drop (Luke) |
| Study: US buying on Coinbase (USDT-adjusted premium above normal) | BTC, ETH 1d 2021-25 | Spread +0.67% a week, P 79%; +1.42% after falling weeks, -0.35% after rising ones (control fails) | KILL; rejected (Luke) |
| Study: high variance premium (DVOL less realised) | BTC, ETH 1d 2021-25 | Spread +0.73%, P 81%; +1.45% after falls, -0.20% after rises (control fails) | KILL; rejected (Luke) |
| Study: dollar net liquidity growing | BTC, ETH 1d 2018-25 | Spread -0.71%, P 17%; negative after rises and falls | KILL; rejected (Luke) |
| Study: economic momentum in forex (OECD data as first published) | 8 currencies monthly, 2006-01 to 2022-12 | Long 2 / short 2: gross -0.00% a month (t -0.01), net -0.20%; alpha over carry and trend t -0.15; fails all 6 tests | KILL (findings 42); rejected (Luke) |
| Study: currency value (5-year real exchange rate, CPI as first published) | 8 currencies monthly, 2007-05 to 2022-12 | Long 2 cheapest / short 2 dearest: gross +0.31% a month (t 1.46), net +0.15%; alpha t 1.72; fails tests 1, 3 and 6 (UTC, from 2010 only) | KILL (findings 66); too weak to tell; rejected (Luke) |
| Study: month-end hedge flow into the London 4pm fix (Melvin-Prins) | 7 USD pairs, 189 month-ends 2007-04 to 2022-12, hourly | Fix-hour slope after 2015 -0.0121 (t -2.06); net +3.7 bps a trade [+0.2, +7.0] over 648 trades; passes all 6 tests, thinly | PROCEED (findings 67); note closed as validated, a finding not a strategy (Luke) |
| Month-end fix flow as an A$500 account (3/7 of equity a trade, one hour) | 7 USD pairs, 2007-04 to 2022-12 | Sharpe 0.53 vs 0.03 for the month-end dollar short; +10.7%, drawdown -5.6%; 7 of 7 two-year windows; deflated 71% | FAIL (findings 68), luck only; watch, then rejected and dropped after findings 69 (Luke) |
| Revival: the month-end fix flow on 13 currencies (+NOK, SEK, SGD, ZAR, MXN, TRY) | 13 USD pairs, 2007-04 to 2022-12 | The 6 new alone: slope -0.0006 (t -0.23), net -6.7 bps a trade; 13-currency account Sharpe -0.27, deflated 0% | FAIL (findings 69); rejected, dropped (Luke) |
| Study: a network ensemble's doubt and trend-vol-target's weeks (deep ensemble, numpy) | BTC, ETH, SOL 1d, days the rule held the coin, 2019-12 to 2025-10 | High-doubt weeks +0.62% [-0.78%, +1.96%] (wrong sign, all 3 coins); doubt t -0.00 beyond volatility; doubt vs own error +0.025, forecast skill -0.016 | KILL (findings 70); note rejected (Luke) |
| Intraday trend rule on index CFDs (a viewer's, 5-minute) | NAS100 2007-2019 (unseen); 2020-24 reproduced | +252.7R, PF 1.26, Sharpe 0.93 vs always-long 0.47; 11 of 12 windows; beats 200 of 200 random directions; deflated 74%, drawdown -51.4%. Dow +150R, Russell +57R, S&P 500 -27R | FAIL 2 of 9 (findings 71); awaiting Luke |
| The same rule on BTC and ETH, 5-minute and hourly (Binance spot, New York session) | BTC, ETH 2020-01 to 2025-10; long only and both sides | 5m eaten by costs (0.25-0.31R a trade); none beats holding at the same exposure; ETH 1h long +27.6R, PF 2.02, Sharpe 1.06 vs 1.12 (best of 8); test 9's control flawed (borrows the rule's days); ETH 1h direction beats 193 of 200 random sides | FAIL, all 8 (findings 72); rejected |
| Follow-ups: ETH hourly long-only on its unseen 2017-19; SOL hourly long-only | ETH 2017-09 to 2019-12; SOL 2020-09 to 2025-10 | ETH -5.0R over 35 trades (Sharpe -1.12); SOL +0.8R over 97 (0.05 vs holding 1.19); random entries on random days lose (median -3.6R, -5.5R) | FAIL, do not confirm (findings 73); both rejected |
| Dealer gamma and the Nasdaq rule: findings 71's trades split by the previous day's S&P 500 GEX sign (study) | NAS100, SPX500, US30, US2000, 2011-05 to 2019-12 | Short-gamma days: NAS100 -0.247R a trade vs +0.146R otherwise (difference -0.393R, 95% -0.606 to -0.158); every index the same way | REFUTED, the wrong way round (findings 74); rejected |
| Low dealer gamma by rank: findings 71's 2020-24 Nasdaq trades split by the gex's one-year rank (study) | NAS100, 2020-01 to 2024-12 | Bottom third +0.100R a trade vs +0.251R for the rest (difference -0.151R, 95% -0.372 to +0.077); the middle third best (+0.409R) | REFUTED (findings 75); rejected |
| Study: shorting the Monitoring Tag (hypothetical, perps) | 38 shortable of 97 tagged coins, 13 announcements, 2023-07 to 2025-07 | 30-day short at 2x: +9.5% an announcement (P 86.5%); tagged spot -6.2% vs volume-matched control (P 89.6%); 9 of 38 liquidated; day 0 already -12% | KILL, narrowly (findings 43); rejected (Luke) |
| BTC regime rule fully in, window by window (information) | ETH, SOL 1d | Out-of-sample Sharpe 0.51 (ETH, same as the full rule) and 1.44 (SOL, against 1.55); beats holding in 3 of 7 and 4 of 6 windows; SOL's extra return from one window | No decision; forward test (brf-eth, brf-sol) continues (findings 44) |
| Study: crowded shorts and squeezes | 137 coins with perps, 1d, 2021-12 to 2025-10 | 360 events on 301 dates: squeezes 1.64x as common as matched coins (pass), but net excess -1.57% an event [-3.67%, +0.70%] and mean net -1.84% | KILL: predicts squeezes but doesn't pay (findings 45); rejected (Luke) |
| Study: crowded shorts by BTC's regime (kill test on seen events) | Findings 45's 360 events | Filter on: excess -3.35% an event [-7.06%, +1.01%], net -3.59%, worse than filter off (-0.33%; P 10%); crashes 13.2% vs 5.1% for controls. 3+ events a date: 8 dates, INSUFFICIENT | KILL (findings 46); rejected (Luke) |
| Study: many crowded shorts on one day, part 1 (information) | 191 perps, 2021-12 to 2025-10 | 13 many-dates (INSUFFICIENT); the 5 new dates: excess -6.07% [-13.21%, -0.47%], net -3.30%: contradicted; the seen +31.6% was one date (2025-04-19, ALPACA's delisting squeeze) | Information only (findings 47); part 2 closed unbuilt; rejected (Luke) |
| Study: straddles in the volatile regime (hypothetical, options) | BTC, ETH 7-day ATM, Sundays 2021-05 to 2025-10, priced at DVOL + 1 point with Deribit fees | Signal weeks -27.4% of premium [-43.1%, -10.9%]; other weeks -13.5% (P 7.9%); all weeks -15.5%: DVOL 89 vs realised 69 in volatile weeks | KILL (findings 48); rejected (Luke) |
| Holdout year: BTC regime rule on 10 untouched coins | BNB, DOGE, ZEC, ENA, LINK, PEPE, TAO, LTC, CAKE, PENGU 1d, 2025-11 to 2026-10 | Beat holding at its exposure on 5 of 10 (6 needed), trend-vol-target on 3 of 10; book +1.7% vs -16.6% held, +4.7% for trend-vol-target | FAIL (findings 49); decision on brt and brf waits for Luke |
| Trend-vol-target before Binance (Coinbase candles) | BTC 1d 2015-11 to 2017-08; ETH 2016-09 to 2017-08 | BTC Sharpe 2.554 vs 2.547 held (+500% vs +525% at the same exposure), drawdown -24% vs -36%; ETH 3.66 vs 3.13; at the 2015-17 fee BTC falls below holding (2.49) | PASS on BTC, by a hair (findings 50) |
| Study: shorting the Monitoring Tag on new tags (revival, hypothetical) | 14 announcements, 70 coins, 2025-10 to 2026-10 | Net at 2x -8.61% (P 7%); tagged spot -6.27% vs control (P 88.8%; -5.89% without tokenized-stock controls); pooled with findings 43 the short nets +0.47% but the lag is -6.06%, P 95.5% | KILL (findings 51); rejected (Luke) |
| Study: VWAP's direction in volatile spells | BTC, ETH 1d 2021-25 (findings 9's frame) | Daily regime: spread -1.43% (P 21%), up weeks -1.03%; 4h warning: spread +2.45% (P 95%), up weeks +2.20%, but no edge beyond MACD where they disagree (-0.01%, P 49%) | KILL (findings 52); rejected (Luke) |
| Trend-vol-target sized by downside volatility | BTC, ETH, SOL 2020-25; BTC Coinbase 2015-17 | Sharpe 1.264/1.328/1.713 vs 1.237/1.287/1.576 in-sample; 2.441 vs 2.554 on unseen Coinbase BTC, below holding there | FAIL (findings 53); rejected (Luke) |
| Study: market-wide negative funding (BTC) | BTC 1d 2020-07 to 2025-10 | +0.40% next day after bottom-tenth funding (paper +0.506%); excess over matched falls +0.86% [-0.08%, +1.94%]; ETH the other way | KILL, narrowly (findings 54); rejected (Luke) |
| Study: absorbed taker buying | BTC, ETH weekly 2017-08 to 2020-08 | v1: 6 event weeks, +2.36% vs -0.26%; v2 (13 coins): 26 weeks, -3.16% vs -1.02% (P 30%) | INSUFFICIENT twice (findings 55); rejected (Luke, 2026-12-03) |
| Study: higher-beta continuation after volatility warnings | 15 unseen exploration-half coins, 1d 2021-25 | Abnormal week +1.64% (P 97% by date) and raw +2.77%: PROCEED; higher beta trended less (NO); by calendar week P 66%, median event -1.54%: fragile | PROCEED, with caveats; validated (Luke, 2026-12-03), a lead, not a strategy (findings 56) |
| Volatility-warning continuation basket (vol-continuation-15) | 15 alts, 1d 2021-25 | Sharpe 1.16 vs 0.76 held; deflated 0%, walk-forward 1/5, start dates 43%, drawdown -61%; 2021 +1,240%, 2025 -46% | FAIL 4 of 8; rejected (Luke, 2026-12-03), holdout year unread (findings 57) |
| Residual momentum in G1's rule (residual-rotation-8) | G1's 8 coins, 1d 2018-25 | Sharpe 1.48 vs 1.57 for plain G1 (added test failed), 1.08 for the coins held; deflated 1%, walk-forward 5/11; no gentler in BTC's falls | Part A failed; rejected and dropped (Luke, 2026-12-04), holdout unread (findings 62) |
| The pursued strategies in one account (pursued-mix) | BTC, ETH, SOL + G1's 8 coins, 1d 2020-25 | Sharpe 1.68 vs 1.07 BTC, 1.17 own-8-basket, 1.65 G1 alone; drawdown -38%; luck 7%, walk-forward 4 of 8 by hand | Paper: testnet account pmix from 2026-12-03 (Luke; findings 58) |
| Study: does the 5 USDT minimum distort the basket results | 8 basket pairs, re-run at own cash and 5,000 USDT | Every Sharpe unchanged to two decimals; 0 of 8 verdicts change | Account size isn't a reason to revisit them (findings 59) |

Each strategy was judged by its own note's pass test, written before it ran. From
2026-11-14 every strategy is judged on one scorecard instead.

## Rejected families

Under the revival rule (docs/rules.md, Luke 2026-11-26) a family is rejected by how its
members failed. A family counts as rejected when every decision in it is a drop (families
as the Research tab groups them, `frontend/src/researchView.ts`); trials are the distinct
settings counted in the crypto pool on 2026-11-26. A revival names one member, one mode
from this table and one change; each mode of a family may be revived once.

| Family | Notes, trials | How each member failed |
|---|---|---|
| Reversals and dips | 7 notes, 131 trials | *Below holding at the same exposure:* drop-reversal, fear-greed, rsi-dip, bollinger-pullback. *No edge before costs:* pivot-reversal; monday-pullback (the effect it needed wasn't in the data; never run). *Too weak to tell:* structure-pullback (+0.06R a trade, 63%). Related, outside the family's notes: forced-selling falls (study, too weak to tell, findings 32; on 126 unseen coins its market-wide split reversed, findings 38) and crash-rebound (exploration graduate, failed out of sample on the confirmation half). |
| Chart patterns and levels | 7 notes, 39 trials | *Too weak to tell:* wedge-breakout (+0.17R, 86% against 90% needed), trendline-bounce (83%). *No edge before costs* (entries no better than random with the same stops and targets): pattern-macd, set-and-forget. *Lost after costs, gross not recorded* (so not revivable as "eaten by costs"): level-retest, trendline-breakout. *Below holding at the same exposure:* tori-trendline, set-and-forget. |
| Breakouts | 3 notes, 142 trials | *Below holding at the same exposure:* channel-breakout (Sharpe under half of holding, failed walk-forward), squeeze-breakout (also 16-22 trades), basket-breakout (also drawdowns of -62% and -77%, over the limit). |
| Low risk | 1 note, 30 trials | *Below holding at the same exposure:* low-vol-3 (Sharpe 0.83 against 0.84 for BTC at the same exposure; it held BTC, ETH and BNB, findings 40). |
| Minute-chart methods | 2 notes, 6 trials | *No edge before costs:* order-flow (ETH and SOL 5m, negative before costs). *Edge eaten by costs:* choch-fvg (about +0.04R a trade before costs against 0.59R of costs). |
| Hypothetical shorting (rejected 2026-12-05, when cash-and-carry was dropped) | 11 notes, 12 trials (the Monitoring Tag and delisting shorts were studies, not trials) | *Below holding at the same exposure* (adding a short side made each rule worse but in 2022): the btc-regime-trend, G1 and trend-vol-target mirrors. *No edge before costs:* long/short momentum (the short leg lost 50%). *Too weak to tell:* the perp-listing short (+2.3% a trade, P 80%; its revival found no new events, findings 65); the Monitoring Tag short (revived once, failed, findings 51); the delisting short (too few events, and negative). *Failed out of sample:* cash-and-carry (passed 2020-25, +0.2% in its holdout year on OKX, findings 64). |

Not rejected, though every decision in it is a drop: **Momentum and rotation** (10 notes,
110 trials), because its BTC-regime rotation (G1) is pursued, listed under exploration
graduates. Its failures, for the record: crashed with the market (xs-momentum, high-anchor);
below holding at the same exposure (weekly-momentum on BTC and SOL, btc-led-weekly,
btc-eth-rotation, btc-gold-rotation, eth-btc-value); failed its holdout (weekly-momentum on
ETH); failed its scorecard (monthly-rotation, rotation-stablecoins). Signals from other data
is not rejected either: stablecoin-hold is on watch.

What the table allows, as examples: choch-fvg on slower bars (its gross edge was eaten by
costs); the wedge on more coins or 2017+ history (too weak to tell); not a new RSI-dip
setting (below holding at the same exposure, which neither lower costs nor new settings
fix), and not level-retest as "eaten by costs" until a gross edge is on record.

## Mistakes in the process, and what changed

- **A study read across a token swap** (2026-11-18). The event-study grid joined a coin's
  separate histories into one column, so the perp-listing study's first run measured
  DREP's 100:1 token swap (2021-04, after a one-day gap) as a +38,667% month in the
  benchmark, and reported -25.4% instead of -15.2%. Found by checking why 2021 read -78.6%.
  Fixed (no window crosses a break in a coin's history; tested), the run voided and rerun.
  Checked: the five shorting studies need a year of unbroken history and findings 14 never
  made DREP eligible, so neither was affected.

- **Duplicate bars in Binance's archive (found 2026-11-15).** The daily files for AXSUSDT
  2026-02 (the 10th) and UMAUSDT 2026-07 (the 15th) each held one day twice, identical in
  every column. The portfolio engine refused the coin basket until it was fixed; the extra
  copies were removed by hand and recorded here. No other daily file has duplicates. Both
  days are in the holdout, so no earlier result was affected.

- **Spread bands on short bars read bar volume as daily volume (found 2026-11-16).** A coin
  without its own config entry (anything but BTC and ETH) paid the band for the median
  volume of its last 30 *bars*; the bands are set for daily volume, so on 5m bars SOL
  read as a tiny coin and paid about 8 bps a side instead of its tier. Found because a
  SOL 5m run paid 49 bps a round trip against the note's 17. Fixed (shorter bars use the
  30 complete days before their own); the two SOL 5m runs were voided and rerun, both
  still failing. Four exploratory SOL trend runs on 4h and 1h (2026-11-12) were also
  overcharged; nothing on daily bars, BTC or ETH was affected.
- **A faulty spread model** made cross-sectional momentum v1's result meaningless. It was
  voided, the spread model replaced (estimated per coin from daily highs and lows, with a
  1 bp floor) and the strategy rerun as v2.
- **Pass tests drifted between notes**: some used P(profit), some drawdown, some start
  dates. Fixed with one scorecard for every strategy.
- **The goal and the rule disagreed.** The rule was "beat holding"; the strategies that
  looked best cut drawdowns instead. The fix was to compare against holding at the same
  exposure, which credits lower risk fairly without calling it skill.
- **One trial was run twice by accident** (trend basket). The results were identical and
  both stay in the trial count.
- **A type error was hidden** by piping the check command's output through `tail`. Fixed
  with `scripts/check.sh`, which stops at the first failure.
- **A wrong trial count** (72 rather than 172) was quoted during the 2026-11-14 review,
  from reading the study log in the wrong folder. Caught on the dashboard, which reads it
  correctly. It happened again on 2026-11-16 (629 and a luck bar of 2.12 rather than 751
  and 2.23): a script opened the run store one folder too deep and found no runs. Caught
  while building the Research tab; docs/rules.md now names the right call.
- **The paper runner didn't refresh markets a strategy reads (found 2026-11-16, before any
  account used one).** btc-regime-trend reads BTC's close; a run updated only the traded
  coin, so a day's missing BTC bar would have read as "unknown", meaning cash, and sold the
  position on missing data. Every input market is now refreshed, and a live run refuses to
  decide on a missing input.

- **A wording redaction before the repository went public (2026-11-24).** A personal
  compliance condition (an employer's trading-policy check) was cut from the wording of six
  frozen shorting notes and one decision reason. No rule, setting, threshold, test or
  result changed; the original wording is in the git history before that date.

## What these results can't tell you

- **Costs are modelled, not measured.** There is no order-book history, so the spread is an
  estimate and market impact follows a textbook square-root law. Paper trading (P4) will
  measure real fills.
- **One exchange, spot only, long only.** Binance perpetuals aren't available to Australian
  retail clients, so shorting and funding strategies are out of scope.
- **Mostly one market cycle.** 2020-25 contains one full bull and bear market in crypto.
  Results from 2017-19 were sometimes different, as weekly momentum showed.
- **Daily and 4-hour bars.** At 330 USDT, costs rule out anything faster.
- **The holdout is spent for BTC, ETH and SOL**, used for trend-vol-target (passed) and
  weekly momentum and the rotations (failed), and for XRP, SUI, TRX, ADA, AVAX, UNI and ARB,
  used by the two rotation graduates' confirmation (2026-11-16). It is unused for every
  other coin.
- **The holdout year has become a selection stage.** It was used once per strategy, but
  about ten strategies were tried on the same coins' one year, and the ones that passed
  were kept. Each test was honest; the set of survivors is still chosen by that year. It was
  also a falling year, and its test compares against holding at a constant exposure, so a
  rule that steps aside in falls starts ahead (an outside review, 2026-11-26).
- **Runs saved before 2026-11-26 started in cash while they warmed up.** A rule needed its
  lookback before it could hold anything, but holding was invested from day one:
  trend-vol-target on BTC first held on 2020-05-02, missing the March 2020 crash by
  construction, not by choice. Fixed on 2026-11-26 (findings 33: runs read history before
  their start); the live decisions' runs were re-scored and no verdict moved. Every other
  saved run was re-scored too (findings 35: no note's verdict moves), but the saved figures
  shown for them still carry it, as do robustness grids saved before that day.
- **The paper test can say little, and nothing yet about costs.** Each account's length
  was set so its own backtest Sharpe would just pass, so even a true edge passes only about
  half the time; testnet fills aren't the market's (the first round trip cost 107 bps
  against 8.5 modelled); and the eight accounts are closer to two or three bets than eight
  (findings 16 and the review: stablecoin-vol-hold correlates about 0.8 with trend-vol-target
  on the same coin).
- **G1's control shares its survivorship.** G1 now beats its own 8 coins held equally
  (findings 33), but both use today's large coins, so neither says those coins could have
  been picked in 2018.
- **Exploration results are not evidence.** Numbers in research/exploration/log.md were
  found by searching; only the confirmation run and later pre-registered tests count.
