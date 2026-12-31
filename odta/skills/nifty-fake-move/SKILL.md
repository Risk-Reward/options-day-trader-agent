---
name: nifty-fake-move
description: A dip or spike of NIFTY past a 5-day or monthly level that comes back. Load it to read or explain agents.fake_move in get_nifty_signal.
---

# NIFTY fake move

`agents.fake_move` in get_nifty_signal has the last one today. Read it, and do not look for others.

A dip counts if all of these are true. A spike above resistance is the mirror, and points to a put.

1. The candle before it closed above a 5-day or 1, 2 or 3-month low.
2. The low goes 0.1 to 1.0 average ranges below that level. The average range is the mean high minus low of
   the 12 candles before. Less is a touch, and more is a real break.
3. A five-minute candle closes back above the level by the third candle, the break included.

It is not a prediction. After such a move at the day's own swing levels, price was further in the direction
of the recovery 30 minutes later in only 50% to 52% of cases. It passes to `nifty-entry-exit-pair`.
