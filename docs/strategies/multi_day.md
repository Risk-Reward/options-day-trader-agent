# NIFTY options held for several days: test plan and result

Second search after `small_capital.md`, where the average rule earned far less before costs than a trade costs. The
plan below was committed before any of these rules was run. The target is profit per trade after costs, not a win rate.

## Signals

Each uses data up to the close of day t. The option is bought at the close of day t+1, because open interest and
breadth are published after the market closes. One open trade per rule.

| Id | Signal | Trade | Held |
|---|---|---|---|
| C1 Trend | NIFTY closes at its highest (lowest) close of the last 55 days | Call (put) | 10 trading days |
| C2 Fear | India VIX at least 25% above its 20-day average, and NIFTY below its 20-day average | Call | 5 |
| C3 Quiet break | The previous India VIX close is in the lowest fifth of its last 252 days, and NIFTY moves more than 1.5 times its 20-day average absolute daily move | In the direction of the move | 5 |
| C4 Open interest | NIFTY moves 1% or more, and the open interest of unexpired NIFTY futures rises 5% or more | In the direction of the move | 5 |
| C5 Breadth | At least 80% (at most 20%) of NSE stocks that moved rose | Call (put) | 5 |

## Contracts

Monthly expiry, the nearest one at least 21 days after the purchase. Every rule is tested in two ways, so there are 10 variants:

- **a, single option**: the strike nearest the money whose premium is at most 145 points. Fits Rs 10,000. Sold at the first
  close at which the premium has halved, or at the end of the holding period.
- **b, spread**: buy the at-the-money option, sell the one 2% further out. Limited loss, but needs margin.

1 lot of 65, scaled to an index of 25,000. NSE daily close prices, December 2026 charges, 1 point of slippage per leg per
side, because these contracts trade less than the weekly ones. An option without trades on the exit day is
valued at NSE's settlement price, and counted.

## Data and pass mark

- First test: signals from 24 May 2021 to 2 July 2026.
- Kept aside: 2010 to 21 May 2021, and 3 July to 31 December 2026. No option rule has used these NSE option prices yet.
  The index itself has been used from 2015 for other rules.

1. A variant goes on only if the first test makes money after costs in total and in each half.
2. It passes if the data kept aside makes money with the 95% bootstrap interval above zero.
3. With these 10, 50 setups have been tried. At 95%, one or two would look good by luck in a single test. So a pass is called
   strong only if the interval also excludes zero at 99.5% (0.05 / 10).

A pass leads to paper trading, not to real money.
