---
name: nifty-market-state
description: Whether NIFTY is in a trend or a range. Load it to read or explain agents.market_state in get_nifty_signal.
---

# NIFTY market state

`agents.market_state` in get_nifty_signal has the result. Read it, and do not recalculate it.

z = the sum of the last 10 daily log returns / (their standard deviation x 3.162), from completed days.

| z | State |
|---|---|
| 1 or more | trend up |
| -1 or less | trend down |
| Between | range |

`today_percent` is the move from today's open.

It is information only and blocks nothing. Buying in the direction of this trend lost Rs 854 per trade in
tests, so never use it as a reason to enter. The setup `fade_itm_option` goes against it.
