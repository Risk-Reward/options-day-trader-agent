# NIFTY opening range breakout: backtest

**Status: rejected. Not connected to the trading agent.** The main variant missed both parts of
the pass mark: it lost Rs 217 per trade in 2024 to 2026, and its t-statistic is -0.5.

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

## Result on traded option prices

24 May 2021 to 2 July 2026, 1 lot of 65, December 2026 charges, 0.5 points slippage per side.

| Main variant (both filters) | 2021 to 2023 | 2024 to 2026 | Full period |
|---|---|---|---|
| Trades | 204 | 206 | 410 |
| Net per trade | Rs 67 | Rs -217 | Rs -76 |
| 95% range | -264 to +397 | -759 to +325 | -394 to +242 |
| Total | Rs 13,584 | Rs -44,679 | Rs -31,094 |
| Win rate | 44% | 33% | 38% |
| t-statistic | 0.4 | -0.8 | -0.5 |
| Largest drawdown | Rs 50,669 | Rs 96,949 | Rs 96,949 |

| Variant, full period | Trades | Net per trade | t-statistic |
|---|---|---|---|
| No filter | 1,206 | Rs -205 | -2.0 |
| VIX filter only | 654 | Rs -204 | -1.6 |
| Breadth filter only | 756 | Rs -147 | -1.2 |
| Both, no slippage | 410 | Rs -11 | -0.1 |
| Both, 1 point slippage per side | 410 | Rs -141 | -0.9 |
| Both, without our stop and day limit | 410 | Rs -18 | -0.1 |

**Why:** with both filters the index moves 3.4 points our way per trade. The option gains 0.8 points
of premium, and charges and slippage cost 2.0. Without filters the premium falls by 1.1 points
even before costs.

33 trades in 2026 lost Rs 42,718, more than the whole loss. Leaving them out would be choosing
the period after seeing the result.

## Limits

- The limits of the [Bollinger test](nifty_bollinger_breakout.md) apply.
- The option files have no price for the chosen expiry on 9 days (28 and 29 Oct 2021, 14 to 17 Oct
  2025, 4, 5 and 8 June 2026). They affect the unfiltered variant, not the main one.
- The 95% ranges are wide, so a small edge is not ruled out. The test gives no support for one.

## Run it

`daily.csv` goes in the data folder described in the Bollinger report:

```bash
# VIX: https://huggingface.co/datasets/average-developer/stocks-INDIAVIX-1D-candles
# Stocks (nse/year=*): https://huggingface.co/datasets/tejhq/indian-markets
python -m odta.backtest.build_daily VIX_FOLDER EQUITY_FOLDER DATA_FOLDER/daily.csv
python -m odta.backtest DATA_FOLDER --strategy strategies/nifty_opening_range_breakout.yaml
```
