# Sneaky Pivot: test plan and result

**Status: rejected as a trade, logged as a signal for forward testing.** The plan was committed before the run.

## Where the rules come from

The request was a screenshot of a Hindi video. It shows yesterday's high and low, the next high and low
beyond them, and the words one chart, one timeframe, one entry model. It gives no entry, stop or target.
The rules below come from written versions of the strategy it names, which traces back to a video by The
Rumers about a US futures trader called Doug: [PyneSys](https://pynesys.io/myth-busting/sneaky-pivot-strategy-tested/)
and [a TradingView script](https://www.tradingview.com/script/Ogenmkcs-Sneaky-Pivot-4-Lines-3-Candles-HR/).
The original was later read as a transcript and matches the opening version. The Hindi video was not found.

PyneSys tested it on US markets from 2024 to 2026: +0.03 times the risk per trade before costs, and a loss
at a round-trip cost of 0.05%. It did no better than random directions at the 95% level.

## Rules tested

15-minute candles. The call side is given; the put side is the mirror at yesterday's high.

**Opening version** (as PyneSys coded it, moved to Indian hours)
1. The 09:15 candle's low reaches yesterday's low. If it also reaches yesterday's high, skip the day.
2. The 09:30 candle closes green.
3. Buy when the index trades above the 09:30 candle's high, between 09:45 and 10:00 only.
4. Stop: just below the lowest low of the two candles. Target: yesterday's high.

**Any-time version** (closer to the screenshot, where the dip comes later in the day)
1. A candle trades below yesterday's low and closes back above it.
2. The next candle makes no new low and closes above yesterday's low.
3. Buy when the index trades above that candle's high during the following candle, up to 14:30.
4. Stop: 0.05% below yesterday's low. Target: 0.02% before yesterday's high.

Both: one trade a day, no trade unless the entry lies between stop and target, close at 15:00. If a
minute touches both stop and target, it counts as the stop. The next high and low beyond yesterday's are
not used, because the sources treat them as optional and define them differently.

## Tests

- **Index:** NIFTY 50 and NIFTY BANK, 2015 to April 2026, in multiples of the risk, before costs.
- **Options:** buy the at-the-money option of the nearest weekly expiry one minute after the trigger, and
  sell one minute after the exit. NIFTY (lot 65, 0.5 points of slippage per side, May 2021 on) and
  SENSEX (lot 20, 1.5 points, August 2023 on), with December 2026 charges and the Rs 5,000 stop.

Pass mark: the option result per trade is above zero with a 95% interval above zero, and positive in both
halves. Two versions are tested, so a pass must also hold at 97.5% to be more than a candidate.

## Result

The option table is in `odta/skills/index-option-playbook/references/evidence.md`. No version passes.

| Index, multiples of risk, before costs | Trades | Average | 95% range |
|---|---|---|---|
| Opening, NIFTY 50 | 558 | 0.14 | 0.02 to 0.26 |
| Opening, NIFTY BANK | 545 | 0.07 | -0.05 to 0.19 |
| Any time, NIFTY 50 | 943 | 0.03 | -0.06 to 0.12 |
| Any time, NIFTY BANK | 996 | 0.05 | -0.04 to 0.14 |

- The opening version has a small gain on the NIFTY 50 index: about 4 points per trade. As a bought option it
  made Rs 91 before costs and lost Rs 38 after them.
- On both markets the calls made money and the puts lost, but that split was seen after the run, so it is not
  a rule.

The script is `strategy-ideas/sneaky_pivot.py` in the project files.
