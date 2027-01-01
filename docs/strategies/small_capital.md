# NIFTY options with Rs 10,000: test plan and result

**Status: none of the 14 rules passed. None is worth real money, at Rs 10,000 or at a larger capital.**

The plan below was committed before any of these rules was run on market data.

## Question

Is there a NIFTY option rule worth real money, and can it be traded with Rs 10,000 and a loss limit of Rs 1,000 a day?

## Common rules

- 1 lot of 65. December 2026 charges, 0.5 points of slippage per leg per side. Prices of the last trade,
  one minute after the signal.
- Group A only buys options. It picks the strike nearest the money whose premium is at most 145 points
  (Rs 9,425), on the nearest expiry. A trade is sold one minute after its open loss reaches Rs 1,000 (not A7,
  which is held overnight). No new trade starts on a day that has lost Rs 1,000.
- Group B has a sold leg and a bought leg that limits the loss. It needs margin, so Rs 10,000 is not enough.
  It is tested to find out whether more capital would buy a better rule.
- 15-minute direction: up if the last complete 15-minute close is above its 20-candle average and that is
  above the 50-candle average (exponential). Down is the mirror. Averages carry over from earlier days.
- W is the at-the-money straddle premium at entry.

## Rules

| Id | Name | Rule |
|---|---|---|
| A1 | 15 and 5 minutes, pullback | In the 15-minute direction, when a 5-minute candle closes back across its 20-candle average. Sell when a 5-minute candle closes on the wrong side of it, or at 15:00. Entries 09:30 to 14:30 |
| A2 | 15 and 5 minutes, breakout | As A1, but the entry is a 5-minute close beyond the last 12 candles of the same day |
| A3 | Indicator stack, small | The existing indicator stack with group A's limits |
| A4 | Indicator stack with 15-minute agreement | A3, only in the 15-minute direction |
| A5 | Fade, small | The existing fade of the 10-day trend with group A's limits |
| A6 | Entry and exit pair, 1-minute candles | The existing pair at 5-day to 3-month levels, on 1-minute instead of 5-minute candles |
| A7 | Overnight call | Buy a call at 15:15, sell at 09:20 the next trading day. Expiry after the next trading day |
| B1 | Overnight put spread | Sell the at-the-money put, buy the put 1.2% lower. Times and expiry as A7 |
| B2 | Weekly put spread | At the close of an expiry day, for the next expiry: sell the put 0.5 W below, buy 0.4% lower. Hold to settlement |
| B3 | Weekly iron condor | As B2: sell 0.75 W either side, buy 1% further out |
| B4 | Monthly put spread | As B2 on monthly expiries, 2% wide |
| B5 | Monthly iron condor | As B3 on monthly expiries, 2% wide |
| B6 | Fade as a debit spread | The fade signal: buy 150 points in the money, sell 150 out. 09:30 to 15:00 |
| B7 | Fade as a credit spread | The fade signal: sell the at-the-money option of the trend's side, buy 300 further out. 09:30 to 15:00 |

14 variants. 26 setups and filters were tested before, most of them on May 2021 to July 2026.

## Data and pass mark

| Rules | First test | Kept aside |
|---|---|---|
| A1 to A6, B6, B7 | 1-minute prices, 24 May 2021 to 2023 | 1-minute prices, 2024 to 2 July 2026 |
| A7, B1 | 1-minute prices, 24 May 2021 to 2 July 2026 | NSE daily files (close, then next open), Feb 2019 to 21 May 2021 and 3 July to 31 December 2026 |
| B2, B3 | NSE daily files, 24 May 2021 to 2 July 2026 | NSE daily files, as A7 |
| B4, B5 | As B2 | NSE daily files, 2010 to 21 May 2021 and 3 July to 31 December 2026 |

1. A rule goes on to the data kept aside only if the first test makes money after costs in total and in each half.
2. It passes if the data kept aside makes money with the 95% bootstrap interval above zero.
3. Only then is it a candidate for four weeks of paper trading.

The fade and the indicator stack were chosen after earlier tests on 2021 to 2026, so for A3 to A5, B6 and B7 the data
kept aside is not really unseen.

Reported for each rule: how often 1 lot was affordable, the worst losing run, and the chance that Rs 10,000 falls
to Rs 3,000 within a year (bootstrap of days).

NSE daily prices are scaled to an index of 25,000, so that old years carry today's contract size and charges.

## Result

Rs per trade for 1 lot, after all costs. The ranges are 95%.

First test:

| Id | Trades | Before costs | After costs | Range | First half | Second half | Goes on |
|---|---|---|---|---|---|---|---|
| A1 15 and 5 minutes, pullback | 1,131 | 15 | -109 | -177 to -39 | -93 | -124 | No |
| A2 15 and 5 minutes, breakout | 769 | 19 | -105 | -216 to 21 | -37 | -173 | No |
| A3 Indicator stack, small | 307 | 314 | 188 | -57 to 444 | 315 | 62 | Yes |
| A4 Stack with 15-minute agreement | 201 | 404 | 278 | -18 to 589 | 491 | 68 | Yes |
| A5 Fade, small | 205 | -45 | -172 | -462 to 147 | -144 | -200 | No |
| A6 Pair, 1-minute candles | 315 | -7 | -132 | -207 to -44 | -82 | -182 | No |
| A7 Overnight call | 1,200 | 33 | -97 | -262 to 72 | -44 | -150 | No |
| B1 Overnight put spread | 1,201 | 61 | -191 | -287 to -94 | -155 | -227 | No |
| B2 Weekly put spread | 266 | -230 | -375 | -719 to -55 | -247 | -503 | No |
| B3 Weekly iron condor | 266 | -651 | -917 | -1,771 to -106 | -565 | -1,269 | No |
| B4 Monthly put spread | 60 | 182 | 19 | -3,132 to 3,100 | -489 | 527 | No |
| B5 Monthly iron condor | 59 | -506 | -802 | -4,426 to 2,746 | -2,903 | 1,229 | No |
| B6 Fade as a debit spread | 205 | 203 | -59 | -459 to 323 | -159 | 40 | No |
| B7 Fade as a credit spread | 205 | 224 | -18 | -317 to 278 | -85 | 47 | No |

Data kept aside, 2024 to 2 July 2026:

| Id | Trades | After costs | Range | Passed |
|---|---|---|---|---|
| A3 Indicator stack, small | 262 | 7 | -327 to 357 | No |
| A4 Stack with 15-minute agreement | 168 | -137 | -486 to 271 | No |

- **15 and 5 minutes together did not help.** Before costs A1 and A2 made about Rs 17 a trade, and a trade costs about Rs 125.
- **1-minute candles did not rescue the pair.** It lost Rs 132 a trade, against Rs 181 on 5-minute candles with a
  Rs 5,000 limit. The two figures cover different years and limits.
- The monthly spreads are unproven rather than ruled out: 60 trades are too few to see an edge under about Rs 3,000.
- No rule reached the older NSE data kept aside, so these 14 rules left 2010 to May 2021 and July to December 2026 unused.

## Rs 10,000

"Affordable" is the share of trades for which the option the rule would choose without group A's price cap cost at most Rs 9,900.
For A3 and A4 that is the at-the-money option. Losses of A3 and A4 cover both periods.

| Rule | Affordable, last 12 months of data | Worst losing run | Chance of falling to Rs 3,000 in a year | The same if the rule has no edge |
|---|---|---|---|---|
| A1 | 99% | Rs 9,858 | 99% | 74% |
| A2 | 99% | Rs 15,135 | 96% | 78% |
| A3 | 77% | Rs 16,923 | 64% | 78% |
| A4 | 83% | Rs 10,115 | 57% | 70% |
| A5 | 100% | Rs 13,872 | 86% | 69% |
| A6 | 98% | Rs 8,208 | 92% | 34% |
| A7 | 44% | Rs 39,349 | 91% | 87% |
| Expiry premium breakout, existing rule | 97% | Rs 33,467 | 75% | 80% |
| Fade, existing rule | 6% | Rs 34,564 | 71% | 85% |
| Indicator stack, existing rule | 0% | Rs 18,933 | 69% | 85% |

- Group B needs margin for the sold leg, which Rs 10,000 does not cover. The exact margin was not checked with a broker.
- For a 5% chance of losing 70% in a year, A4 would need about Rs 41,000 and A3 about Rs 54,000, if the future matched
  these tests. With no edge they would need about Rs 50,000 and Rs 68,000. More capital only makes the loss slower. It does
  not turn a rule without an edge into a profitable one.
- On a losing day A3 and A4 can lose more than Rs 1,000, because the sale comes a minute after the limit is reached. The
  worst day lost Rs 2,441.

## Run it

The scripts and trades are in `small-capital-test/` in the project files: `bc.py` and `daily.py` build the NSE daily
prices, `cache.py` the 1-minute prices, `intra.py` and `eod_rules.py` run the rules, and `risk.py` the last table.
