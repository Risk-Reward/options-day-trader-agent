---
name: nifty-heavyweights
description: Whether the 7 heaviest Nifty stocks lean to calls or puts, next to Nifty's own reading. Load it to read or explain agents.heavyweights in get_nifty_signal.
---

# The 7 heaviest Nifty stocks

`agents.heavyweights` in get_nifty_signal has the result, read about every 5 minutes. `time` is the last
reading. Read it, and do not recalculate it. If it is missing, there is no current reading: say so.

Everything is the change since yesterday's close, over all live expiries:

| Part | +1 | +0.5 | 0 | -0.5 | -1 |
|---|---|---|---|---|---|
| Futures | long build-up | short covering | unchanged | long unwinding | short build-up |
| Options: OI added | clearly more in puts | | similar | | clearly more in calls |

The average of the two parts puts each stock in `group`: CALL from +0.5, PUT from -0.5, else NEUTRAL.
`average` weights the groups with the index: CALL above +0.25, PUT below -0.25, else NEUTRAL. `nifty` is the
same reading for Nifty itself, and `agree` says whether the two match. `average` is empty if a stock is missing.

`pcr` is the put-call ratio of all strikes and all expiries together. It has no vote, and it is not the ratio in
`agents.option_chain`, which covers one expiry.

`news` lists company filings only. Oil, war, central banks and other press news are not in it. After big news
the open interest can be out of date.

It is information only. Over 617 days the 7 stocks moved with Nifty on the same day 86% of the time, but the
next day was right 48% (CALL) and 52% (PUT) of the time. Never enter, skip or raise a confidence because of it.
