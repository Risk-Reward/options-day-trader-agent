# NIFTY regime playbook: test plan and result

**Status: rejected. All eight structures failed the pass mark, and none is connected to the trading agent.**

The plan was committed before any strategy was run on market data. One change came after the first
run: the calendar enters on the second day of the week, because next-expiry prices were missing on
the first day for 240 weeks.

## Question

Does choosing the option structure by volatility regime make money after costs, and does it do
better than trading the same structure on every day?

## Regimes

Set from the previous trading day's close, so a trade never sees its own day.

| Regime | Rule |
|---|---|
| Trend | Absolute 10-day NIFTY move of at least 1 standard deviation (10-day daily volatility x sqrt 10) |
| High IV range | Not a trend, India VIX at or above its 252-day median |
| Low IV range | Not a trend, India VIX below its 252-day median |

## Structures

W is the at-the-money straddle premium at the decision time. Strikes round to 50.

| Name | Legs | Holding period | Regime it is meant for |
|---|---|---|---|
| intraday_fly | Sell the straddle, buy wings at 1 W | 09:30 to 15:00 | High IV range |
| intraday_condor | Sell strangle at 1 W, buy wings at 1.5 W | 09:30 to 15:00 | High IV range |
| weekly_fly | As intraday_fly | First day after an expiry, 09:30, to expiry day 15:00 | High IV range |
| weekly_condor | As intraday_condor | As weekly_fly | High IV range |
| intraday_straddle | Buy the straddle | 09:30 to 15:00 | Low IV range |
| weekly_straddle | Buy the straddle | As weekly_fly | Low IV range |
| weekly_calendar | Sell the near straddle, buy the next expiry's | As weekly_fly | Low IV range |
| weekly_debit_spread | Buy at the money, sell 1 W out, in the direction of the 10-day move | As weekly_fly | Trend |

Contracts are the nearest weekly expiry, including on expiry day. Size is 1 lot of 65.
Intraday trades close early when the open loss reaches Rs 5,000. Weekly trades have no stop.
Fills are the last traded price one minute after the decision. Costs are the December 2026
charges on every leg, plus 0.5 points of slippage per leg per side.

## Pass mark

A structure passes in its intended regime only if all of these hold:

1. Net result per trade is above zero, with the 95% interval above zero.
2. It is positive in both 2021 to 2023 and 2024 to 2026.
3. It beats the same structure traded outside its regime.

Eight structures are tested, so one pass at 95% is weak evidence. A pass must also hold at a
99.4% interval (0.05 / 8) to be called more than a candidate for paper trading.

## Not tested

| Strategy | Reason |
|---|---|
| Dispersion | Needs simultaneous positions in many stock options, far beyond 1 lot |
| Gamma scalping | A 1-lot straddle has a delta below 1 lot, so it cannot be hedged with a whole futures lot. Implied against realised variance is reported instead |
| Liquidity sweeps | The index has no traded volume, and futures data is not available |
| Event trades | Too few events in five years for a result |
| Trend futures and breakouts | Covered by the opening range breakout test |

## Result

24 May 2021 to 2 July 2026, 1 lot of 65, December 2026 charges, 0.5 points slippage per leg per side.
The first regime labels are in June 2021. Rs per trade, in the intended regime:

| Structure | Trades | Before costs | After costs | 95% range | 2021-23 | 2024-26 | Outside its regime |
|---|---|---|---|---|---|---|---|
| intraday_fly | 338 | 117 | -382 | -580 to -171 | -629 | -266 | -443 |
| intraday_condor | 337 | -5 | -468 | -600 to -338 | -537 | -436 | -460 |
| weekly_fly | 62 | 430 | -58 | -2,172 to 2,221 | -1,557 | 767 | -258 |
| weekly_condor | 61 | -190 | -622 | -1,910 to 592 | -1,706 | -10 | -256 |
| intraday_straddle | 403 | -107 | -357 | -618 to -85 | -299 | -458 | -474 |
| weekly_straddle | 83 | -1,231 | -1,478 | -3,998 to 1,106 | -1,505 | -1,443 | -1,278 |
| weekly_calendar | 70 | -658 | -1,192 | -2,379 to -19 | -1,234 | -1,037 | -676 |
| weekly_debit_spread | 109 | -683 | -926 | -2,359 to 617 | -511 | -1,493 | -804 |

The intraday structures and the calendar are ruled out. The weekly fly, condor, straddle and debit
spread are unproven rather than ruled out, because their ranges include zero.

**Choosing by regime did not help.** For every structure, the gap between its intended regime and
the other days is less than one standard error.

**The variance risk premium exists, but wings and costs use it up.** Over 256 weeks:

| | |
|---|---|
| Weeks when implied volatility exceeded realised | 78% |
| Average implied against realised move over the week | 1.79% against 1.58% |
| Short straddle, before costs | Rs 1,137 per week |
| Same trade with wings (weekly_fly), before costs | Rs 286 per week |
| weekly_fly after costs, all weeks | Rs -188 (95% range -1,029 to 666) |

The four-leg fly costs about Rs 470 to 500 per round trip: Rs 260 slippage, Rs 189 brokerage with
GST, and the rest taxes and exchange fees.

| Slippage per leg per side | intraday_fly | weekly_fly |
|---|---|---|
| 0 | -125 | 170 |
| 0.25 | -255 | 51 |
| 0.5 | -382 | -58 |

Both still fail the pass mark at zero slippage.

## Fit with the agent's limits

| Limit | weekly_fly, all weeks |
|---|---|
| Daily loss of Rs 5,000 | A single day lost at least that much in 23% of weeks; the worst day lost Rs 14,219 |
| Two open positions | A fly has four legs, and the check counts positions, so the third leg is refused |
| Square-off by 15:00 | The trade holds overnight, which the agent does not allow |

## Limits

- Fills use the last traded price, not a bid or an ask, and assume all legs fill together.
- Margin is not modelled, so there is no return on capital.
- The lot size and charges are today's for every year. NIFTY was 37% lower in May 2021 than in July 2026, so fixed
  charges weigh more on the early years.
- The calendar lost 38 more weeks to missing next-expiry prices.
- India VIX measures 30-day volatility, while the options traded here have about a week to run.
- Weekly structures have 61 to 109 trades in their regime. An edge under about Rs 1,000 per week
  would not show up.

## Run it

```bash
# DATA_FOLDER as for the Bollinger breakout, plus daily.csv with date and vix (India VIX close)
python -m odta.backtest.playbook DATA_FOLDER
```
