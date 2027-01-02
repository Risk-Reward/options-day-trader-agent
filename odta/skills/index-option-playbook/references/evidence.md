# Evidence

1 lot, December 2026 charges, 0.5 points of slippage per leg per side (1.5 on SENSEX), fills one minute
after the signal at the last traded price. Rs per trade after costs. Third-party 1-minute prices.

## Buy-only setups, same day

| Setup | NIFTY trades | NIFTY | 95% range | SENSEX trades | SENSEX | 95% range |
|---|---|---|---|---|---|---|
| Expiry afternoon straddle, 13:30 | 259 | -751 | -1,043 to -445 | 144 | -908 | -1,282 to -528 |
| Expiry index breakout, out of the money | 155 | -329 | -484 to -136 | 78 | -179 | -605 to 339 |
| Expiry premium breakout | 313 | 109 | -371 to 615 | 158 | 227 | -531 to 1,041 |
| Midday straddle, 11:20 to 13:25 | 970 | -319 | -394 to -244 | 533 | -429 | -553 to -307 |
| Follow the 10-day trend, in the money | 382 | -854 | -1,296 to -405 | 188 | -521 | -1,279 to 246 |
| Fade the 10-day trend, in the money | 382 | 345 | -163 to 864 | 179 | -958 | -1,703 to -174 |

NIFTY is 24 May 2021 to 2 July 2026. SENSEX is August 2023 to 2 July 2026.

- **Expiry premium breakout** lost money in the second half of both samples (Rs -86 and Rs -164). Its
  five best NIFTY trades supply more than the whole profit.
- **Fade the trend**: the index signal held on years not used to find it. From 2015 to 23 May 2021 the
  index moved 0.13% against the trend between 09:31 and 15:00 (561 days, 95% range 0.05% to 0.22%), in
  every year. The option trade still fails: its range includes zero on NIFTY, it lost on SENSEX, and
  2025 supplies three quarters of the NIFTY profit.

## Rules taken from video transcripts, same day

Rules, and which parts were derived: `docs/strategies/video_rules.md`.

| Setup | NIFTY trades | NIFTY | 95% range | SENSEX trades | SENSEX | 95% range |
|---|---|---|---|---|---|---|
| Rs 50 option after a 10-point rise | 326 | 26 | -150 to 199 | 219 | -42 | -122 to 38 |
| Rs 180 option at 09:30 | 731 | -54 | -164 to 55 | 484 | -135 | -198 to -74 |
| Expiry morning range breakout | 235 | -140 | -429 to 157 | 115 | 148 | -314 to 618 |
| Quiet expiry, straddle breakout | 101 | -220 | -437 to 29 | 47 | -115 | -380 to 147 |
| Indicator stack | 592 | 300 | -57 to 659 | 318 | 233 | -343 to 826 |
| Doji after a pullback, 3 minutes | 752 | -169 | -212 to -126 | 415 | -137 | -196 to -74 |

**Indicator stack** is the best result so far, and still not a pass. It made money in both halves on both
indices, but both ranges include zero, and five trades supply half of the NIFTY profit and more than all of
the SENSEX profit. Its worst trades lost Rs 7,868 and Rs 14,916, because the price can jump past the Rs 5,000
exit. On index prices from 2015 to 23 May 2021, before option costs, it made 0.03% per trade on NIFTY 50
(735 trades, -0.01% to 0.08%), so it failed that check. NIFTY BANK made 0.10% (698 trades, 0.04% to 0.17%).

## Entry and exit pair at support and resistance

NIFTY, 25 August 2021 to 2 July 2026. Rules: `docs/strategies/entry_exit_pair.md`.

| Setup | Trades | Rs per trade | 95% range | Won |
|---|---|---|---|---|
| Fake move at 5-day, 1, 2 and 3-month levels | 534 | -181 | -334 to -22 | 28% |
| The same, with today's swing levels too | 4,847 | -174 | -208 to -140 | 29% |
| First-hour trend at 10:30, from a published repository | 292 | -127 | -638 to 411 | 40% |

The pairs lost Rs 53 and Rs 47 per trade before costs, so cheaper trading would not save them. On index prices
from April 2015 to 21 May 2021 they made nothing either. The first-hour trend did move on, by
0.12% per trade before costs in those years, but not from 2021 on.

## Small capital, premium up to 145 and a loss limit of Rs 1,000

NIFTY, 24 May 2021 to 2023 (the overnight call to 2 July 2026). Rules and the seven spread tests: `docs/strategies/small_capital.md`.

| Setup | Trades | Rs per trade | 95% range |
|---|---|---|---|
| 15-minute direction, 5-minute pullback entry | 1,131 | -109 | -177 to -39 |
| 15-minute direction, 5-minute breakout entry | 769 | -105 | -216 to 21 |
| Indicator stack | 307 | 188 | -57 to 444 |
| Indicator stack, 2024 to 2 July 2026 | 262 | 7 | -327 to 357 |
| Indicator stack with 15-minute agreement | 201 | 278 | -18 to 589 |
| The same, 2024 to 2 July 2026 | 168 | -137 | -486 to 271 |
| Fade the 10-day trend | 205 | -172 | -462 to 147 |
| Entry and exit pair, 1-minute candles | 315 | -132 | -207 to -44 |
| Call bought at 15:15, sold at 09:20 | 1,200 | -97 | -262 to 72 |

## Held for 5 to 10 days

Ten variants in `docs/strategies/multi_day.md`, none passed. The best was a move out of a quiet market, bought as an option of up to 145
points and held five days: Rs 726 a trade in 2021 to 2026 (54 trades, 95% range -1,216 to 2,987) and Rs 1,025 on older and newer years
(82 trades, -737 to 2,900). It wins 35% of the time. You cannot hold overnight, so you cannot trade it.

## J Law pullback, index only

Uptrend, then a pullback to the 20-day average. Move from 09:31, in % of the index, before any option
cost. January 2015 to April 2026. Rules: `docs/strategies/index_pullback.md`.

| Index | Held | Signals | Average | 95% range | Other uptrend days |
|---|---|---|---|---|---|
| NIFTY 50 | To 15:00 | 200 | -0.02 | -0.10 to 0.06 | -0.05 |
| NIFTY 50 | Five days | 202 | 0.36 | -0.01 to 0.72 | 0.17 |
| NIFTY BANK | To 15:00 | 230 | -0.01 | -0.10 to 0.09 | -0.02 |
| NIFTY BANK | Five days | 233 | 0.60 | 0.25 to 1.09 | 0.12 |

The gain comes from holding for days, which you cannot do. As a five-day option trade it also failed: 17
NIFTY BANK trades at the money made Rs 3,875 each (95% range -5,730 to 16,486), and 32 NIFTY 50 trades lost
Rs 964 each (-4,511 to 2,990). Every version had a trade that lost over Rs 15,000.

## Sneaky Pivot

| Version | Market | Trades | Rs per trade | 95% range |
|---|---|---|---|---|
| Opening | NIFTY | 250 | -38 | -487 to 419 |
| Opening | SENSEX | 133 | -202 | -835 to 442 |
| Any time of day | NIFTY | 434 | -396 | -635 to -147 |
| Any time of day | SENSEX | 245 | -425 | -743 to -97 |

On index prices before costs, the opening version made 0.14 times the risk per trade on NIFTY 50 (558 trades,
2015 to April 2026, 95% range 0.02 to 0.26). On NIFTY BANK its range includes zero. That gain is too small to
pay for an option. Rules and limits: `docs/strategies/sneaky_pivot.md`.

## Earlier tests

| Setup | Rs per trade | Where |
|---|---|---|
| Bollinger breakout, at the money | -52 | Pull request 2 |
| Opening range breakout with VIX and breadth filters | -76 | Pull request 2 |
| Straddle bought at 09:30, low volatility | -357 | Pull request 3 |
| Straddle bought for the week, low volatility | -1,478 | Pull request 3 |
| Iron fly, iron condor (intraday and weekly), calendar, debit spread | -58 to -1,192 | Pull request 3 |
| Open interest buildup entries | Lost money after costs | Option chart reader |
