# J Law pullback idea on the index: test plan and result

**Status: rejected. The same-day trade gains nothing, and the five-day trade fails the pass mark once real
option prices and costs are used.** Each plan was committed before its run.

J Law buys strong US stocks when they pull back on low volume to an area where several supports meet,
such as the 20-day average, and holds for days to months. An index has no traded volume, no sector and
no relative strength, so only the pullback itself can be tested here. These exact numbers are mine:

1. Uptrend: yesterday's close is above the 50-day average, and the 20-day average is above the 50-day.
2. Extended before: one of the last 10 closes was at least 2% above its own 20-day average.
3. Pullback: yesterday's low was no more than 0.5% above the 20-day average, and yesterday's close was no
   more than 0.5% below it.

Test on NIFTY 50 and NIFTY BANK, January 2015 to April 2026, on index prices without option costs:

- **Same day:** 09:31 to 15:00, which is all the agent may hold.
- **Five days:** 09:31 to the close of the fifth trading day, which is closer to how J Law trades.

Pass mark: the average move is above zero with a 95% interval above zero, and higher than on the
uptrend days without a pullback. Five-day moves overlap, so their interval resamples blocks of 10 signals.
An index pass would only justify an option test. A fail ends the idea.

## Result

The table is in `odta/skills/index-option-playbook/references/evidence.md`.

- **Same day:** no gain on either index, so the agent cannot use the idea.
- **Five days:** 0.60% on NIFTY BANK (95% range 0.25% to 1.09%) and 0.36% on NIFTY 50 (-0.01% to 0.72%). Both
  beat the other uptrend days. The effect was weaker from 2021 onwards: 0.28% and 0.27%.
- The option test of the five-day hold is below.

The script is `strategy-ideas/index_pullback.py` in the project files. Prices are from
https://huggingface.co/datasets/BharathPESU/nifty50-1min-data (MIT).

## Option test of the five-day NIFTY BANK trade: plan, committed before the run

Same signal. Weekly NIFTY BANK options ended in November 2024, so this uses monthly expiries.

1. At 09:31 on the signal day, buy a call of the first monthly expiry at least 14 days away. Sell at
   15:20 on the fifth trading day. Skip signals while a trade is open.
2. Two versions: at the money, and 1,000 points in the money. Strikes are in steps of 100.
3. 1 lot of 30, December 2026 charges, and 2 points of slippage per side. No stop loss.
4. A signal with no option traded in the previous 5 minutes at entry is dropped and counted. An option
   that is not trading at exit is valued at its intrinsic value.

It passes if the average net result is above zero with a 95% interval above zero (97.5% interval, because
two versions are tested), it is positive in both 2021 to 2023 and 2024 to 2026, and it beats the same
trade on uptrend days without a pullback. The index gain was already seen on these years, so a pass
would still need forward testing.

### Change of plan, forced by the data

The first run could price only 2 of 109 signals. The NIFTY BANK files hold near-complete prices only for
about the last 6 to 10 trading days before each monthly expiry, and scattered prices before that. So the
planned test cannot be done with this data. Two smaller tests replace it, fixed before running them:

- **NIFTY BANK:** the first monthly expiry on or after the exit day, for the signals that have a price.
- **NIFTY 50:** the same rule on weekly expiries, lot 65, strikes in steps of 50, 300 points in the money
  for the second version, and 0.5 points of slippage per side.

The pass mark stays the same. These options are much closer to expiry than planned, so they lose time
value faster. A fail here does not rule out a longer-dated option.

### Option result

1 lot, after costs, Rs per trade, one trade at a time, May 2021 to July 2026.

| Trade | Trades | Net | 95% range | 2021-23 | 2024-26 | Worst trade |
|---|---|---|---|---|---|---|
| NIFTY BANK, at the money | 17 | 3,875 | -5,730 to 16,486 | 536 | 8,646 | -19,816 |
| NIFTY BANK, in the money | 14 | 1,827 | -14,197 to 21,213 | -2,626 | 6,280 | -38,031 |
| NIFTY 50, at the money | 32 | -964 | -4,511 to 2,990 | -2,575 | 457 | -15,196 |
| NIFTY 50, in the money | 32 | 575 | -4,661 to 6,015 | -3,301 | 3,995 | -25,884 |

- No version passes: every range includes zero.
- The NIFTY BANK result is not evidence of a gain. Only 17 trades could be priced and 75 signals could not.
- Every version had a trade that lost at least three times the agent's Rs 5,000 daily limit.
- A longer-dated NIFTY BANK option stays untested, because this data does not price it.

The script is `strategy-ideas/index_pullback_options.py` in the project files.
