# Entry and exit pair at support and resistance: test plan and result

**Status: plan, written before the run.**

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
both halves (2021 to 2023, 2024 to 2026). With 26 setups tested so far and three more here, a pass must
also hold at a 99% interval to be more than a candidate. No rule is changed after the run. SENSEX is
not a condition here, because the request is for NIFTY.

Second check on other years: the same triggers and exits on the NIFTY index from April 2015 to 23 May 2021, in
index points before costs.

Fills, charges and 0.5 points of slippage per side are those of the earlier tests.
