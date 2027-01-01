# Entry and exit pair at support and resistance: test plan and result

**Status: failed. The pair is shown with its result and never bought.** The plan was committed before the run.

## Question

Pritam asked for entry and exit as one pair, based on the last 5 days and the support and resistance of
the last 1, 2 and 3 months. Does the pair of the skill `nifty-entry-exit-pair` make money after costs on real
NIFTY option prices, inside the agent's limits (buy only, one lot, flat by 15:00, out at a Rs 5,000 loss)?

## Rules

Five-minute NIFTY 50 candles, closed ones only. Put side is the mirror of the call side.

| Part | Rule |
|---|---|
| Levels | Lowest low and highest high of the last 5 completed days, and of the days after the same calendar date 1, 2 and 3 months before the last completed day |
| Swing levels | Today's lows (highs) with 2 higher lows (lower highs) on each side, not closed beyond. Yesterday's low and high until 09:40 |
| Average range | Mean high minus low of the last 12 closed candles |
| Trigger, call | Price is above support, dips 0.1 to 1.0 average ranges below it, and a candle closes back above it by the third candle, the break included |
| Entry | Close of that candle, filled one minute later. Last trigger 14:45 |
| Stop | 1 point below the lowest low of the dip |
| Target | Nearest level on the other side, of any window |
| Time exit | 15:00 |
| Option | At the money, nearest weekly expiry |
| Rejected | Target nearer than the stop, or expected gain (delta 0.5) below twice the cost, or planned loss above Rs 5,000 |
| Limits | One open pair at a time |

Two versions, because the skill allows all levels and the request names the longer ones:

- `pair_all`: support and resistance can be any level, today's swings included.
- `pair_windows`: the trigger must be at a 5-day or 1, 2 or 3-month level. The target can be any level.

One more candidate, from a published repository (abhayshakya1/NSE-derivatives-skills, rule R3_trend):

- `first_hour_trend`: at 10:30, if NIFTY is more than 0.4% from the 09:15 open and on the same side of the
  session's average price, buy the at-the-money option in that direction. Exit at 15:00 (15:15 there).

## Pass mark

As in `video_rules.md`: net result per trade above zero with a 95% bootstrap interval above zero, and positive in
both halves (2021 to 2023, 2024 to 2026). With 23 setups tested so far and three more here, a pass must
also hold at a 99% interval to be more than a candidate. No rule is changed after the run. SENSEX is
not a condition here, because the request is for NIFTY.

Second check on other years: the same triggers and exits on the NIFTY index from April 2015 to 23 May 2021, in
index points before costs.

Fills, charges and 0.5 points of slippage per side are those of the earlier tests.

## Result

NIFTY options, 25 August 2021 to 2 July 2026, Rs per trade for 1 lot after costs. The first three months only
build the levels.

| Version | Trades | Average | 95% range | 2021-23 | 2024-26 | Won | Worst | Before costs |
|---|---|---|---|---|---|---|---|---|
| pair_windows | 534 | -181 | -334 to -22 | -119 | -237 | 28% | -7,209 | -53 |
| pair_all | 4,847 | -174 | -208 to -140 | -180 | -167 | 29% | -7,209 | -47 |
| first_hour_trend | 292 | -127 | -638 to 411 | -76 | -181 | 40% | -6,105 | 3 |

Index only, April 2015 to 21 May 2021, average move per trade before costs:

| Version | Trades | Average | 95% range |
|---|---|---|---|
| pair_windows | 746 | -0.014% | -0.030% to 0.004% |
| pair_all | 6,106 | -0.004% | -0.009% to 0.001% |
| first_hour_trend | 402 | 0.116% | 0.028% to 0.204% |

- Both pair versions lost money after costs, with ranges wholly below zero. They have no edge before costs.
- first_hour_trend worked on the index before 2021 and not on options since. It fails.
- 6 pair_windows trades had no option price at entry, and 7 failed the cost or loss check.
- Because Pritam asked for the pair, the signals show `pair_windows` as `entry_exit_pair`, marked `tradable: false`.
  The live code gave the same 371 pairs as the test code on every second day.

- The live 5-day and monthly levels include the official close, in the candle that starts at 15:30. The table above
  does not. A second run with that candle (`--closing`) gave the same averages: in the test data it widens the
  range of only 2 of 1,254 days.

Script: `strategy-ideas/entry_exit_pair.py` in the project files.
