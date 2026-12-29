# NIFTY Bollinger breakout: backtest

**Status: rejected as an option-buying strategy. Not connected to the trading agent.**
On traded option prices from May 2021 to July 2026 it lost Rs 52 per trade after costs.

Source of the rules: [The Best Intraday Breakout Rules for Nifty?](https://www.youtube.com/watch?v=UsunlbkXDZQ)
(Trading with Groww, 10 Dec 2026, Hindi). Settings: `strategies/nifty_bollinger_breakout.yaml`.

## Rules

| Step | Rule | From |
|---|---|---|
| Candle | NIFTY spot, 5 minutes, closed candles only | Video |
| Entry | Close above the upper band (20, 2): buy a call. Close below the lower band: buy a put | Video |
| Filter 1 | Candle body in the trade direction, more than half of high minus low | Video |
| Filter 2 | Signal candle closes after 11:20 and by 13:25 | Video |
| Exit | Close on the wrong side of the 50-candle average | Video |
| Contract | At the money, nearest weekly expiry, never on expiry day | Ours |
| Stop | Premium falls by Rs 2,500 / (lots x lot size), checked every minute | Ours |
| Day limit | No new entry once the day has lost Rs 5,000 | Ours |
| Square-off | 15:00 | Ours |

The video tests the index in points, before costs, on January 2020 to May 2026. It chose both
filters on that same period, and says so.

## Does the code match the video?

Index points per year, entries all day, exit at the official close:

| Year | No filter: video | No filter: here | Body filter: video | Body filter: here |
|---|---|---|---|---|
| 2020 | 2,199 | 1,803 | 2,913 | 3,038 |
| 2021 | 1,225 | 1,199 | 2,058 | 1,853 |
| 2022 | 2,069 | 2,215 | 2,816 | 3,005 |

Three-year totals differ by 5% and 1%. Trades per year are about 564 here and 566 in the video.

From 2023 on, a second data source gives 1,423 / 1,626 / 969 points with the body filter for
2023 / 2024 / 2025, against 1,344 / 2,120 / 1,634 in the video. Both are positive every year.

## Result on traded option prices

24 May 2021 to 2 July 2026, 1 lot of 65, December 2026 charges, 0.5 points slippage per side.

| | Result |
|---|---|
| Trades | 1,229 |
| Net per trade | Rs -52 (95% range -180 to +76) |
| Total | Rs -63,741 |
| Win rate | 32% |
| Profit factor | 0.93 |
| Largest drawdown | Rs 1.24 lakh |

| Year | Trades | Net Rs | Index points |
|---|---|---|---|
| 2021 (from 24 May) | 150 | 20,225 | 1,194 |
| 2022 | 262 | -29,571 | 966 |
| 2023 | 239 | -14,470 | 1,351 |
| 2024 | 222 | -32,125 | -114 |
| 2025 | 232 | -26,720 | 606 |
| 2026 (to 2 July) | 124 | 18,919 | 1,544 |

**Why it loses although the index points are positive:** the average trade gains 4.5 index points.
The option gains only 1.2 points of premium, after a delta near 0.5 and time decay. Charges and
slippage cost 2.0 points.

| Variant | Net per trade |
|---|---|
| Both filters, no slippage | Rs 13 |
| Both filters, 1 point slippage per side | Rs -117 |
| Both filters, without our stop and day limit | Rs -77 |
| Middle session only | Rs -66 |
| Body filter only | Rs -107 |
| No filter | Rs -129 |

## Result on modelled premiums

This was run first, for the years the video did not use. Premiums are Black-Scholes with
volatility at 0.93 x India VIX, and every year is rescaled to NIFTY at 24,000.

| | 2012 to 2019 | 2020 to Feb 2023 |
|---|---|---|
| Trades | 2,242 | 852 |
| Net per trade | Rs 99 | Rs 364 |
| t-statistic | 1.6 | 2.2 |
| Largest drawdown | Rs 1.13 lakh | Rs 0.48 lakh |

Do not rely on this table. For 2022, the one full year in both tests, the model gives Rs -1,711
and traded prices give Rs -29,571, about Rs 100 per trade worse. That is the whole 2012 to 2019 edge.

## Limits

- Fills use the last traded price one minute after the signal, not a bid or an ask. Slippage of
  0.5 points per side is an assumption.
- 21 signals (under 2%) had no option price within five minutes and were dropped.
- The option data is a third-party set that says to verify it against exchange data. Its index
  prices agree with the other source to 0.2 points (median, 2022).
- A stop fills one minute after it triggers, so a loss can exceed Rs 2,500. The day limit only
  blocks new entries.

## Run it

```bash
pip install -e ".[backtest]"
# Traded prices: a folder with index/NIFTY.parquet and options/NIFTY/*.parquet (about 1 GB), from
# https://huggingface.co/datasets/thetrademarkk/india-index-options-1m (CC BY-NC 4.0, non-commercial)
python -m odta.backtest DATA_FOLDER

# Modelled premiums: a clone of https://github.com/aeron7/nifty-banknifty-intraday-data (MIT)
python -m odta.backtest DATA_FOLDER --modelled --split 2020-01-01
```

No data is copied into this repository.
