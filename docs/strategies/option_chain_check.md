# Option chain check beside the NIFTY signals: test plan and result

**Status: not run yet.** This plan is committed before the first run.

## Question

Pritam wants the option chain to be part of the entry decision. Do the paper signals do better when the
chain agrees with them?

## Rule

`odta/strategy/option_chain.py`. Nearest expiry, 10 strikes on each side of the money, at the signal's minute.

| Reading | Votes up | Votes down |
|---|---|---|
| PCR (put OI / call OI) | 1.2 or more | 0.8 or less |
| OI change since yesterday, puts minus calls | Above 20% of all change | Below -20% |
| Walls: place between the largest put OI at or below price and the largest call OI at or above it | Lowest third | Highest third |
| Premium with OI, 2 strikes each side of the money: bought calls and written puts, minus the opposite | Above 20% | Below -20% |

Net votes in the trade's direction: 2 or more is **for**, -2 or less is **against**, anything else is **mixed**.

## Test

- Trades: the four setups of `odta/strategy/nifty_setups.py`, with the trades of their own backtests
  (real one-minute option prices, May 2021 to July 2026, 1 lot of 65, after costs).
- Chain: the last open interest and price of each contract at or before the signal's minute. Change is from
  the contract's last value of the previous trading day.
- Two filters on all four setups together: take only "for", and skip only "against".

## Pass mark

A filter passes if all of these hold:

1. Net result per kept trade above zero, with the 95% interval above zero (resampled by day).
2. Positive in both 2021 to 2023 and 2024 to 2026.
3. Kept trades do better than skipped ones, with the interval of the difference above zero. Two filters are
   tested, so this interval is 97.5%.

The table by setup is shown for information and decides nothing. No limit is changed after the run.
If no filter passes, the chain is shown beside each signal and blocks nothing.
