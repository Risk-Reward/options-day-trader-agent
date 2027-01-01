# Option chain check beside the NIFTY signals: test plan and result

**Status: no filter passed.** The chain is shown beside each signal and blocks nothing. The plan was committed
before the first run.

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

## Result

1,297 trades, 24 May 2021 to 5 August 2025, Rs per trade after costs.

| Chain at the entry | Trades | Average | Won |
|---|---|---|---|
| For | 403 | 406 | 44% |
| Mixed | 737 | 230 | 40% |
| Against | 157 | 293 | 34% |

| Filter | Kept | Average (95%) | 2021-23 / 2024-25 | Kept minus skipped (97.5%) | Pass |
|---|---|---|---|---|---|
| Only "for" | 403 | 406 (-92 to 911) | 327 / 528 | 164 (-488 to 835) | No: 1 and 3 |
| Skip "against" | 1,140 | 292 (4 to 591) | 240 / 388 | -1 (-892 to 872) | No: 3 |

Trades with the chain against them won less often and still made about as much as the others. By setup the
sign changes: `indicator_stack` made 646 with "for" and 214 with "mixed", `sneaky_pivot_opening` made -597
with "for" and 712 with "against". Splits this small prove nothing.

## Change of the period after the first run

The first run went to July 2026 (1,537 trades). A comparison with NSE's official files then showed that the
open interest in this data is broken from August 2025: 38% to 71% of the contracts near the money are zero.
Until June 2025 it ranks the strikes exactly as NSE does (one day checked every second month). So trades from 6 August 2025 are
left out, and so are those of 1 January 2025, when the unit of the open interest changed. The rule and the limits did
not change. The first run failed too: "for" 299 (-134 to 735), skip "against" 228 (-39 to 497), and both
differences included zero.

## Limits

- The live chain is INDmoney's. How often it updates open interest during the day has not been measured.
- The premium reading guesses who started a trade. Every open contract has a buyer and a writer.
- Each signal now records its chain check in `~/.odta/signals`, which gives a clean forward test.

## Shown, not tested here

`agents.option_chain` also names the build-up (long build-up, short build-up, short covering, long unwinding),
the 3 largest strikes, and how far support and resistance moved since the first reading. They add no vote. Every
5 minutes the reading is saved in `~/.odta/signals/YYYY-MM-DD-oi.jsonl`, so they can be tested later on live data.

## Run it

`option-chain-test/chain_test.py` in the project files, with this repository on PYTHONPATH. It reads the trades
saved by `strategy-ideas/long_ideas.py`, `video_rules.py` and `sneaky_pivot.py`. Option data:
https://huggingface.co/datasets/thetrademarkk/india-index-options-1m (CC BY-NC 4.0, non-commercial).
