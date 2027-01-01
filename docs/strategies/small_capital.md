# NIFTY options with Rs 10,000: test plan and result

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
