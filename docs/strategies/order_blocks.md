# Order blocks, liquidity and traps: test

**Status: no rule passed. Zone desk and the INDmoney chart show them as SKIP, and nothing buys from them.**

## Question

Paid charting sites show order blocks, liquidity levels and "liquidity traps" on Indian F&O shares. Pritam
wanted our own version. Do these marks, with fixed rules, win 55% or more of the trades and make money after costs?

## Rules

They are in `odta/zones/rules.py`. All sizes were set before the test and not changed after it.

- **Order block:** the last candle against the move before a close beyond a swing, with a move of at least 1.5
  average candle ranges. Entry at the first return to it in the direction of the trend. Stop just beyond it.
- **Trap:** price passes a swing or yesterday's high or low, and closes back within 3 candles. Entry at that close.
  Stop just beyond the extreme.
- **Target:** 1, 2 or 3 times the risk. All trades end the same day.
- **Strongest list:** the board's first 20 shares each way at 10:30, 11:30 or 12:30, held to 15:00.

## Result with a target of twice the risk, 15-minute candles

| Market | Rule | Trades | Won | Average after costs | 95% range |
|---|---|---|---|---|---|
| 224 F&O shares | order block | 8,562 | 25.3% | Rs -35 | -36 to -34 |
| 224 F&O shares | trap | 33,297 | 28.9% | Rs -29 | -30 to -28 |
| 224 F&O shares | strongest list | 5,609 | 35.2% | Rs -30 | -36 to -23 |
| NIFTY | order block | 1,652 | 34.4% | Rs -165 | -228 to -107 |
| NIFTY | trap | 7,208 | 36.9% | Rs -96 | -136 to -56 |

- **Shares:** Yahoo candles, 6 October 2026 to 1 January 2027 (60 days), per Rs 10,000, cost Rs 31.
- **NIFTY:** index candles, January 2015 to April 2026, per lot of an at-the-money option at half the index move
  (Rs 32.5 a point), cost Rs 120. Time decay is left out, so real options would do worse.
- **Other versions:** 5-minute candles and targets of 1 and 3 times the risk also lost. The highest win rate was
  47.4% (NIFTY trap, target equal to the risk, Rs -108). Daily candles of shares from 2017 to 2026, buys only,
  won 30% to 49% and lost Rs 33 to Rs 72 a trade.

## Limits

- Shares cover 60 days only, because Yahoo has no older 5-minute and 15-minute candles.
- F&O shares of today are used for the past too, so shares that left the list are missing.
