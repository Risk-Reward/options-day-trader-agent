# NIFTY regime playbook: test plan

Written and committed before any strategy was run on market data.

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
