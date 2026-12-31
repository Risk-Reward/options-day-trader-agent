# Buy-only rules taken from video transcripts: test plan and result

**Status: no rule passed. None is connected to the trading agent as an order.** The plan and the follow-up were
each committed before their run.

## Question

Six videos, read through their transcripts, give rules exact enough to test on real option prices.
Does any of them make money after costs, inside the agent's limits (buy only, one lot, flat by 15:00,
trade closed at a Rs 5,000 loss)?

## Rules

NIFTY lot 65 and SENSEX lot 20, nearest weekly expiry. "Derived" marks what the video leaves open.

| Name | Video | Rule |
|---|---|---|
| premium50_momentum | `TZCM6qFV3S0` | At 09:20 take the call and the put priced nearest Rs 50. Buy either one if it rises 10 points. Stop 20 points, target 40, stop trails point for point. Expiry day and the day before only, and only if VIX closed below 14 the day before (the video's own final version) |
| premium180_break | `uvut8SRcFGY` | At 09:25 take the call and the put priced nearest Rs 180, from those below 180 (derived). Buy the first to trade above 180 by 09:35. Stop 20 points, target 40, out at 09:45 |
| split_range_break | `9qMEfrlehK0` | Expiry day. Fix the at-the-money strike at 09:16. Buy the call above its 09:16 to 10:45 high, and the put above its 09:16 to 10:35 high. Stop Rs 1,950, target Rs 3,250, and once Rs 1,300 up, lock in Rs 650. Signals until 14:45 (derived) |
| quiet_expiry_blast | `HzVEPVuG1ZA` | Expiry day, index range from 09:15 to 13:45 below 1%. After 13:45, when the at-the-money straddle closes a 5-minute bar above its high of the previous 30 minutes (derived from "last swing high"), buy the side the index is moving to. Stop at the option's low of that bar, target twice the risk |
| indicator_stack | `NzqslNnAGiw` | 5-minute index bars. Buy the call when the close is above supertrend (10, 3), the first pivot resistance R1 and the upper Bollinger band (20, 2), with RSI (14) above 70, and the next bar breaks that bar's high. Option priced nearest 1% of the index. Out when a bar closes below supertrend. Mirror for puts (S1, lower band, RSI below 30). First signal per side per day (derived) |
| doji_pullback | `JchD2CK6dM0` | 3-minute index bars, 10:00 to 12:00. Price above the 100-bar average, at least two red bars, then a doji or spinning top (body up to 30% of its range, derived). Buy the at-the-money call when the next bar breaks its high. Stop at its low, target the same distance. Mirror for puts. First signal per day (derived) |

Orders fill at the last traded price one minute after the signal, for entries, stops and targets alike.
Stops and targets are checked on one-minute closes. Costs are the December 2026 charges plus slippage
per side of 0.5 points on NIFTY and 1.5 on SENSEX. Rs 20 of brokerage per order is included.

## Pass mark

Same as in `long_option_ideas.md`:

1. Net result per trade above zero, with the 95% bootstrap interval above zero.
2. Positive in both halves (NIFTY 2021 to 2023 and 2024 to 2026; SENSEX split at the middle).

Six rules are tested on two indices, so a pass must also hold at a 99% interval to be more than a
candidate for paper trading. No rule is changed after the run.

## Follow-up plan, written after the first run and before the follow-up

The first run failed all six rules. indicator_stack came closest: it made money in both halves on both
indices, with 95% intervals that include zero. One further test, on years this test did not use:

- NIFTY index from January 2015 to 23 May 2021, same signals and exits, no options. Measure the index
  move in the trade's direction, in % of the index, from one minute after the signal to one minute after
  the exit. The signal holds only if the average is above zero with a 95% interval that excludes zero.
- Bank Nifty over the same years is reported as a second look, not as a pass condition.

## Result

The full table is in `odta/skills/index-option-playbook/references/evidence.md`. No rule met the pass mark on
either index.

- indicator_stack made Rs 300 per trade on NIFTY (95% range -57 to 659) and Rs 233 on SENSEX (-343 to 826).
- The follow-up failed: 0.034% per trade on NIFTY from 2015 to 23 May 2021 (735 trades, -0.011% to 0.080%).
  Bank Nifty, the second look, made 0.102% (698 trades, 0.035% to 0.170%).
- It is logged as a signal for forward testing. It gets no order.
- The other five lost money after costs on at least one index.

SENSEX shares most of its days and moves with NIFTY, so it is a weak second check.

## Limits

- The transcripts miss whatever was shown only on screen. Parts marked derived are mine.
- Option Buying by Theta Gainers (`cpGQRKPOnXo`) was not tested, because the video keeps its trigger hidden.
- The put-call ratio with VWAP (`u_TGW73x9Uk`, `x4pm7l2f3SU`) was not tested.

## Run it

`strategy-ideas/video_rules.py` and `strategy-ideas/indicator_stack_index.py` in the project files, with this
repository on PYTHONPATH. Data is as in `long_option_ideas.md`.
