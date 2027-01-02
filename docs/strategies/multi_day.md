# NIFTY options held for several days: test plan and result

**Status: none of the 10 variants passed.** The best, a quiet-market break bought as a cheap option (C3a), made money in both
samples, but its range includes zero and three trades supply all of its profit on the data kept aside.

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

## Change after the first run

The first run lost about 14% of the signals, because the code looked for monthly expiry dates that NSE later moved. This
was corrected before the data kept aside was opened, and no rule changed. The result below is from the corrected run. In the
faulty run C2b and C3a met step 1. In the corrected run only C3a did.

## Result

Rs per trade for 1 lot, after all costs. The ranges are 95%. First test:

| Variant | Trades | Before costs | After costs | Range | First half | Second half | Goes on |
|---|---|---|---|---|---|---|---|
| C1a Trend, option | 58 | -608 | -805 | -2,949 to 1,721 | 368 | -1,978 | No |
| C2a Fear, option | 14 | 539 | 339 | -3,434 to 5,035 | -1,095 | 1,773 | No |
| C3a Quiet break, option | 54 | 925 | 726 | -1,216 to 2,987 | 63 | 1,388 | Yes |
| C4a Open interest, option | 46 | 320 | 122 | -2,060 to 2,760 | 1,150 | -907 | No |
| C5a Breadth, option | 92 | 382 | 183 | -1,297 to 1,799 | 577 | -210 | No |
| C1b Trend, spread | 56 | 57 | -403 | -2,358 to 1,666 | -157 | -648 | No |
| C2b Fear, spread | 13 | 1,083 | 566 | -3,501 to 4,907 | 1,542 | -269 | No |
| C3b Quiet break, spread | 51 | -179 | -615 | -2,022 to 833 | -695 | -537 | No |
| C4b Open interest, spread | 45 | 252 | -212 | -1,619 to 1,334 | 332 | -733 | No |
| C5b Breadth, spread | 84 | -79 | -541 | -1,709 to 656 | -174 | -908 | No |

Data kept aside (signals start in 2011, after a year of India VIX history):

| Variant | Trades | Before costs | After costs | Range | First half | Second half | Passed |
|---|---|---|---|---|---|---|---|
| C3a Quiet break, option | 82 | 1,223 | 1,025 | -737 to 2,900 | 2,232 | -182 | No |

- **Holding longer fixed the cost problem, not the edge.** For C3a costs take about a fifth of the gain before costs, but results swing by
  about Rs 8,200 a trade.
- C3a wins 35% of its trades: Rs 9,228 on an average win, Rs 3,633 on an average loss. On the data kept aside, the three best trades made
  Rs 86,313, more than the total of Rs 84,077.
- Over both samples C3a made Rs 906 a trade (136 trades, range -398 to 2,350). With eight trades a year, an
  average of that size would need more than 20 further years to be told apart from luck.
- C3 has now used its data kept aside. The other signals have not.

## Capital

| | C3a |
|---|---|
| Premium at risk | Up to Rs 9,425, held overnight |
| Trades that lost more than Rs 1,000 | 58% |
| Worst losing run | Rs 25,911 over 6 trades or fewer |
| Chance that Rs 10,000 falls to Rs 3,000 in a year | 55%, or 67% if the rule has no edge |
| Capital for a 5% chance of losing 70% in a year | Rs 38,000, or Rs 48,000 if the rule has no edge |

For Rs 10,000 to carry the same 5% risk, results would have to swing by about Rs 2,000 a trade instead of Rs 8,200. One lot is the
smallest order, so this needs a rule that risks a quarter as much and still earns more than its costs. None of the 50 setups does.

## Run it

`multi.py` and `risk2.py` in `small-capital-test/` in the project files, with the NSE daily prices of `small_capital.md` and daily NIFTY and India VIX
prices from Yahoo Finance (`yh.py`).
