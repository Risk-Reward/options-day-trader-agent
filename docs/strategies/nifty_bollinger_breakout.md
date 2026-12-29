# NIFTY Bollinger breakout: backtest

**Status: not connected to the trading agent.** The edge on years the video did not use is
too weak to trade, and option premiums here are modelled, not traded prices.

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

## Result as option buying, after costs

1 lot of 65. Every year is rescaled to NIFTY at 24,000 so that premiums and charges are today's.

| | 2012 to 2019 (not used by the video) | 2020 to Feb 2023 |
|---|---|---|
| Trades | 2,242 | 852 |
| Net per trade | Rs 99 | Rs 364 |
| Total | Rs 2.23 lakh | Rs 3.10 lakh |
| Win rate | 29% | 33% |
| Profit factor | 1.11 | 1.36 |
| t-statistic | 1.6 | 2.2 |
| Largest drawdown | Rs 1.13 lakh | Rs 0.48 lakh |

- The 95% range for 2012 to 2019 is Rs -22 to Rs +221 per trade, so zero is not ruled out.
- The best 1% of those trades made more than the whole profit.
- 2016, 2017 and 2022 lost money. 2020 and 2021 made 59% of the full-period profit.
- The longest losing streak was 21 trades.
- 29 of 2,416 trading days lost more than Rs 5,000. The worst lost Rs 7,534, because the stop
  fills a minute after it triggers and the day limit only blocks new entries.

Net per trade in 2012 to 2019 under other assumptions:

| Assumption | Net per trade |
|---|---|
| Slippage 0 / 0.5 / 1.0 points per side | Rs 164 / 99 / 34 |
| Volatility 0.83 / 0.93 / 1.03 x India VIX | Rs 134 / 99 / 66 |

## Limits

- **Premiums are modelled.** Black-Scholes, with volatility at 0.93 x India VIX. That ratio is the
  average of four days for which real option prices were available (0.83 to 1.03).
- On the 11 trades of those four days, the model was wrong by 3.0 points on average, and
  1.0 point (Rs 65 per lot) too optimistic. That is two thirds of the Rs 99 edge.
- **Nothing after February 2023 is tested.** The data stops there.
- Weekly options did not exist before February 2019. Today's weekly Tuesday calendar is applied
  to every year. With the monthly expiries of the time and volatility at 1.0 x India VIX,
  the 2012 to 2019 result was Rs 20 per trade.
- Slippage of 0.5 points per side is an assumption.
- Charges are the December 2026 rates: Rs 20 per order, 0.15% STT on the sell side, 0.03553%
  exchange charge, 0.003% stamp duty on the buy side, 18% GST.

## Before paper trading

1. Repeat the test on real option prices, including 2023 to 2026.
2. Require a positive net result after costs, with a t-statistic above 2, on data the video did not use.
3. Only then connect the rules to the agent, in paper mode.

## Run it

```bash
git clone --depth 1 https://github.com/aeron7/nifty-banknifty-intraday-data.git  # large
python -m odta.backtest nifty-banknifty-intraday-data
```

The data repository is public, with no licence stated in its README. No data is copied here.
