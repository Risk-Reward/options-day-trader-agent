# NIFTY opening range breakout: backtest

## Plan, committed before the first run

| Step | Rule |
|---|---|
| Range | High and low of NIFTY spot, 09:15 to 09:30 |
| Entry | First 5-minute candle to close outside the range, 09:35 to 13:00. Above: buy a call. Below: buy a put |
| Trades | One per day |
| Exit | 5-minute close beyond the opposite side of the range, or 15:00 |
| Contract, stop, day limit | As in the [Bollinger test](nifty_bollinger_breakout.md): at the money, nearest weekly expiry but never on expiry day, Rs 2,500 premium stop, Rs 5,000 day limit |
| VIX filter | Trade only if the previous India VIX close was below its 20-day average, so that premiums are cheap |
| Breadth filter | Calls only if advances beat declines on the previous day, else puts only |

The settings are common textbook values, not fitted. Four variants are run: no filter, each filter
alone, and both. **Both filters together is the main variant**, and the others only explain it.

**Pass mark for paper trading**, for the main variant after costs (0.5 points slippage per side):

1. Net per trade is positive in both 2021 to 2023 and 2024 to 2026.
2. The t-statistic over the full period is above 2.

No rule is changed after seeing the result. The index and option data are the same as in the
Bollinger test, so this period is not entirely fresh, but no opening range rule was tried on it.
