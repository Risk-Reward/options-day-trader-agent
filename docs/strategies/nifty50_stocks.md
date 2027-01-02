# NIFTY 50 shares: test of the signals

**Status: no rule passed. Stock signals are shown as SKIP and nothing buys from them.**

## Question

Pritam asked for Indian stocks in the signals, with entries only above 75%. Later that day the limit became
55% or above, which no rule reaches either. The confidence is the share of trades
with a profit after costs in a test, and the average result must be positive too. Do the NIFTY rules, or a
known rule that wins often, reach that on shares with Rs 10,000 per trade?

## Method

- **Rules:** FADE, STACK, PIVOT and the entry and exit pair, as in `nifty_setups.py` and `nifty_team.py`, with
  no setting changed. Share prices are scaled to the level of the index, because the rules hold sizes in points. The
  share is bought or shorted, and the trade ends by 15:00.
- **Entry and exit pair:** the first one of each day only. It needs 3 months of levels and did worst, so it is not in the live signals.
- **Stop:** FADE and STACK have no index stop, because on NIFTY the option's loss limit does that. On shares the stop
  is one average day range (14 days) from the entry.
- **Costs on Rs 10,000:** Rs 31 for a same-day trade and Rs 72 for shares held overnight, with 0.02% slippage a side.
  INDmoney's brokerage is 0.1% an order (Rs 2 to Rs 20), so it is most of the cost.
- **Holding for days:** RSI(2) after a dip in a rising share, a published rule known to win often. Entry at the next
  open. Exit at the open after a close above the 5-day average, or after 20 days. The last version has a 1% target and
  a stop of 3 average day ranges instead.

## Result: same-day rules

Five-minute candles from Yahoo, 26 October to 31 December 2026 (46 days), Rs per trade of Rs 10,000 after costs. The
95% range comes from resampling whole days.

| Rule | Trades | Won | Average | 95% range | Before costs |
|---|---|---|---|---|---|
| PIVOT | 412 | 39.8% | -24 | -38 to -10 | +8 |
| FADE | 851 | 39.5% | -36 | -56 to -18 | -5 |
| STACK | 787 | 29.2% | -31 | -39 to -23 | 0 |
| Entry and exit pair | 576 | 21.9% | -26 | -30 to -21 | +6 |

- FADE on daily candles since 2006, from open to close: 79,316 trades, won 43%, Rs -31.
- Of 200 pairs of a rule and a share, two were above 75% with a profit: FADE on POWERGRID (3 trades) and PIVOT on
  ICICIBANK (8 trades). So many pairs give a few by chance. Pairs picked that way in the first half won 20% of
  their 25 trades in the second half.

## Result: held for days

Daily candles, 2006 to 2026, today's 50 shares.

| Rule | Trades | Won | Average | 95% range | Worst |
|---|---|---|---|---|---|
| RSI(2) below 10, 1% target, wide stop | 7,249 | 88.9% | -58 | -67 to -51 | -2,198 |
| RSI(2) below 10 | 6,337 | 54.6% | -22 | -36 to -9 | -5,456 |
| RSI(2) below 5 | 3,463 | 55.8% | -8 | -27 to +10 | -5,456 |

The 50 most traded shares of the year before, 2017 to 2024, gave nearly the same: -65, -24 and -9.

The first row is why the win rate is not enough: it wins 89% of the time and still loses money, because one loss is as
large as many wins. Before costs all three made Rs 13 to Rs 64 per trade, less than the Rs 72 that they cost.

## Limits

- 46 days of five-minute candles are one market phase. The live log adds to them.
- Today's 50 shares did well enough to be in the index, which flatters the rules that buy. The second list may have the
  same fault, because its source shows no share that stopped trading.
- Five-minute candles do not show the order of prices inside a candle. A stop and a target in one counts as a stop.
- Results ignore that Rs 10,000 cannot buy one MARUTI, ULTRACEMCO or BAJAJ-AUTO share.

Code and trades: `stock-test/` in the project files.
