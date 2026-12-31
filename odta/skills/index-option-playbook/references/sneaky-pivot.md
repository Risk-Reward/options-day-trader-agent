# Sneaky Pivot

**Status: log only.** It failed the option test. Index idea: price dips through yesterday's low, turns, and
runs to yesterday's high. The put side is the mirror.

## What is known, and from where

| Part | Rule | Source |
|---|---|---|
| Lines | Yesterday's high and low, and the next high and low beyond them | Screenshot of the video |
| Shape | A dip below yesterday's low today, then a rise to yesterday's high | Screenshot of the video |
| Timeframe | 15 minutes | Original video |
| Trigger | Break of the turning candle's high | Original video |
| Stop | Below the low of the dip | Original video |
| Target | Yesterday's high, or the next high beyond it | Original video. The test used yesterday's high |
| Indian hours, 15:00 exit, option choice | See below | Derived for this agent |

The original is in English, by The Rumers. It also accepts a first candle that only comes close to the line, which
was not tested. The Hindi video was not found, so its own rules may differ.

## Signal

1. Before 09:30, read the index's high and low of the previous trading day from `index_ohlcv`.
2. After 09:30, get the 09:15 candle (15 minutes). Its low must reach yesterday's low for a call, or its
   high must reach yesterday's high for a put. If it reaches both or neither, there is no signal today.
3. After 09:45, get the 09:30 candle. It must close green for a call, or red for a put. Otherwise there is no
   signal today.
4. From 09:45 to 10:00 only, the signal fires when the index trades above the 09:30 candle's high (call) or
   below its low (put).
5. Stop: just beyond the lowest low (call) or highest high (put) of the two candles. Target: the other end
   of yesterday's range. If the entry is not between them, there is no signal.
6. Log the at-the-money option of the nearest weekly expiry. Log the exit at the stop, at the target, at
   15:00, or when the loss reaches Rs 5,000.

A dip and recovery later in the day, as the screenshot draws it, was also tested and did worse. Do not log it.
