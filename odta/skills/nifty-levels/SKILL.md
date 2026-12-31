---
name: nifty-levels
description: Support and resistance of NIFTY over the last 5 days and 1, 2 and 3 months. Load it to read or explain agents.levels in get_nifty_signal.
---

# NIFTY levels

`agents.levels` in get_nifty_signal has the result. Read it, and do not recalculate it.

| Level | Rule |
|---|---|
| 5-day | Lowest low and highest high of the last 5 completed trading days |
| 1, 2 and 3-month | The same, for days after the same calendar date 1, 2 or 3 months before the last completed day |
| Swing (`support`, `resistance` at the top level) | Today's five-minute low with 2 higher lows on each side that no later candle closed below, or yesterday's low. The mirror for resistance |

- The windows include the official close, which can be the high or low of a day.
- Today is not part of the 5-day and monthly windows.
- A low above the price is no support, and a high below it is no resistance.
- If windows share a price, it is one level with several names.
- null means that the candles do not go back far enough. Say so, and do not fill the gap.

A level alone is no reason to enter. Trades at these levels lost money in tests: see
`nifty-entry-exit-pair`.
