# Strategy backlog

Ideas not yet scheduled, and where each stands. What has been tested, and what it found,
is in `findings.md`; decisions are in `decisions.toml`; the active to-do list is kept outside the repository.
Results recorded before Kestrel (Nov 2024 - Oct 2026) don't count: they came from scripts
with synthetic data, in-sample fitting, lookahead, sweeps on the test data, or missing
costs. Each idea is rebuilt as a pre-registered note and tested on real Binance data.

Status as of 2026-12-01 (reviewed after findings 42-48).

## Pivots from the record (2026-12-01)

A review of the paper-traded and the discredited strategies against everything found so far
(the working hypothesis is at the top of findings.md). The record's lesson is that new
data, not new ideas, is what's scarce: the pursued strategies are one bet (being out of
crypto while it trends down), and every attempt to add a second, predictive edge has
failed. So the first two pivots spend effort on cleaner evidence for what already works.
Ranked by what they could teach for what they cost:

| # | Pivot | Why, from the record | Data and cost |
|---|---|---|---|
| 1 | **The BTC regime rule's holdout year on large coins no one has touched.** A frozen note fixes the coins before any look (the most-traded at 2025-10-31 that aren't spent: not BTC, ETH, SOL or the 7 G1 used), then one run, judged against each coin held at the same exposure | Its confirmation half ended at 2025-10; ETH's and SOL's holdout years are spent. This is the only unread data where the pursued rule can fail cleanly. The year fell (BTC -29%), which flatters a rule that steps aside, so the note should also ask it to beat trend-vol-target on the same coins | Stored bars; one session; spends the holdout year for those coins |
| 2 | **More history for the pursued rules.** trend-vol-target on BTC before 2017 (Coinbase daily candles from 2015, never read by any rule); the BTC regime rule on ETH 2017-08 to 2019-12 | The rules prefer more history to more ideas. Disclosed: G1's exploration search saw ETH's 2018-19 with the same BTC filter, so ETH is only partly unseen; BTC 2015-16 is fully unseen | Coinbase OHLC ingest (the stored series is closes only); one note per rule |
| 3 | **A forward record for the instruments that passed.** Log cash-and-carry and a 7-day short straddle on BTC and ETH daily, hypothetically (no trading), from funding and DVOL as they publish | Being paid to carry a risk is the only thing that passed (findings 17, 48), and both need routes this account doesn't have. If a licensed route ever opens, a forward record beats a backtest | Daily funding and DVOL fetch; a few hours; needs-shorting by the rules |
| 4 | **Idle-cash yield at live time** (to-do, Later) | The one premium a long-only spot account can collect | Small (about 9 USDT a year per account) |
| 5 | **The Monitoring Tag short, from new tags only** | The closest call in the record (P 86.5% and 89.6% against 90%, findings 43); a revival needs events nobody has seen, which only time brings | Record new tag announcements forward; needs-shorting |

Ruled out by the record, so not worth a note now:

- **Exit layers for G1 or the BTC regime rule** (crowded shorts, the Monitoring Tag,
  delistings): on G1's 8 large coins, 13 crowded-short events in four years, 4 while BTC's
  filter was on; tags and delistings almost never reach large coins.
- **Better sizing** (forecast volatility from DVOL, fully in, fixed fractions): sizing moved
  the Sharpe by under 0.1 every way it was tried (findings 29, 44).
- **Regime filters on the trend rules**: they lost twice (findings 8, 24).
- **Direction from volatility signals, long-only**: the volatile regime, forced selling and
  crowded shorts predict size, not direction (findings 9, 32, 38, 45-48).
- **Buying squeezes or crowded coins, picking altcoins, macro and news timing**: each failed
  on its own terms (findings 10, 14, 19, 20, 22, 37, 39-41, 45-47).
- **stablecoin-vol-hold**: its timing can't be told from random (findings 28) and its halt
  odds are about 1 in 5 a year. It stays on watch until its review; whether to end it then
  is Luke's call, not a new test.

## Candidates

| Idea | What it needs | Spot-viable? |
|---|---|---|
| BTC's regime turning volatile before ETH's | Only 11 such moments on daily regimes 2021-25: too few. Revisit with hourly regimes for more events | Yes |
| Forward market-structure data | Binance's live liquidation and order-book streams recorded from now on, untouched by construction; needs an always-on machine (parked) | Data first |
| Funding momentum | Findings 14 found crowded (high-funding) coins did better than uncrowded ones, the opposite of the idea tested; findings 45-46 agree from the short side. As money the crowded fifth still lost 53% alone, so only as a picker inside a regime rule, and altcoin pickers have failed (findings 20) | Signal yes |
| A published index model with an out-of-sample record | Findings 78: the video reviewing a futures scalper says one of his other models held up on unseen data. If its rule and test are published: a note for the index pool, reproducing the published number first (2020-24), judged on 2005-2019. Not if it needs traded volume (the CFD data has none) | Index CFDs (P7) |

Tested since the last review (see findings.md): the altcoin portfolio on the BTC regime
(findings 20, dropped), the delisting exit rule (findings 11, a safety rule), news tone
(findings 37, KILL), token unlocks (findings 19, KILL), regime filters (findings 8, 24).

## Out of reach for this account

Shorting ideas are studied hypothetically (docs/rules.md, "Parked"); a result that
would be pursued is recorded as needs-shorting, not traded.

| Idea | Why |
|---|---|
| Funding carry (cash-and-carry), perp/spot basis, delisting and tag shorts | Need shorting; Binance perps aren't offered to Australian retail (P5 parked). Cash-and-carry passed every test (findings 17, needs-shorting); the delisting and tag shorts were mostly not shortable or eaten by funding (findings 11, 43) |
| Options volatility premium | Needs selling options. Straddle buyers lost about 15% of the premium a week, more in volatile weeks (findings 48), so sellers earned it, for carrying crash risk |
| Liquidation, order-book and lead-lag trading at minute horizons | Costs at 330 USDT rule out minute horizons (the cost gate and three failed 1-5 minute strategies) |

## Rules every test follows

- Spot, long only, costs always included (7.5 bps fee with the BNB discount, each coin's
  half-spread band, square-root impact); decide at a bar's close, fill at the next open.
- The note is frozen before the first run; every run is a counted trial; a setting chosen
  after seeing results is a new trial.
- The full scorecard (docs/rules.md); a study comes before a strategy when the effect itself
  is in doubt.
- The holdout (from 2025-11-01) is used once per strategy, for a finished strategy's final
  verdict; it is spent for BTC, ETH and SOL.
