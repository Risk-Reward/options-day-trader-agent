# Buy-only option ideas from books and videos: test plan and result

**Status: no idea passed. None is connected to the trading agent as an order.** The plan below was
committed before the first run, and each follow-up before its own run.

## Question

The agent can only buy options, one lot at a time, and closes everything by 15:00. Which ideas
from the sources can it trade, and does any of them make money after costs?

## Ideas

NIFTY, nearest weekly expiry, 1 lot of 65. ATM is the strike nearest to the index, in steps of 50.
Titles and chapter lists gave the idea; most sources do not publish exact rules, so the exact
rules here are mine.

| Name | Days | Rule | Where the idea comes from |
|---|---|---|---|
| expiry_afternoon_straddle | Expiry | Buy the ATM call and put at 13:30, sell at 15:00 | "Gamma blast" expiry videos |
| expiry_index_breakout | Expiry | From 13:30 to 14:45, at the first close above the day's high (below the low), buy the call (put) one strike out of the money. Sell at 15:00, or if the premium halves | "Hero zero" expiry videos |
| expiry_premium_breakout | Expiry | Fix the ATM strike at 09:45. From 10:15 to 14:45, buy the call when its premium closes above its own 09:45 to 10:15 high, and treat the put the same way. Sell at the range low, or at 15:00. One trade per side | Call and put range breakout, zero days to expiry |
| midday_straddle | Not expiry | Buy the ATM call and put at 11:20, sell at 13:25 | Published NIFTY decay study: midday is the quietest part of the day |
| trend_itm_option | Not expiry, trend regime | At 09:30 buy the option 150 points in the money, in the direction of the 10-day move. Sell at 15:00 | Varsity on delta and theta: an in-the-money option has less time value to lose |

The trend regime is the one in the regime playbook (pull request 3).

Orders fill at the last traded price one minute after the signal. Any trade whose open loss reaches
Rs 5,000 is closed one minute later. Costs are the December 2026 charges plus 0.5 points of
slippage per leg per side.

## Pass mark

1. Net result per trade is above zero, with the 95% bootstrap interval above zero.
2. It is positive in both 2021 to 2023 and 2024 to 2026.

Five ideas are tested, so an idea that passes must also hold at a 99% interval (0.05 / 5) to be
called more than a candidate for paper trading. No rule is changed after the run.

## Follow-up plan, written after the first NIFTY run and before the follow-up runs

The first run failed all five ideas, and raised two questions:

1. **Do they fail on SENSEX too?** Same rules on SENSEX weekly expiries (from August 2023), lot 20,
   strikes in steps of 100, the in-the-money option 500 points in, and 1.5 points of slippage. Same
   pass mark, except that only 2024 onwards has a full year, so the two halves are split at the
   middle of the sample.
2. **Is fading the trend better than following it?** After a 10-day trend, NIFTY moved against the
   trend between 09:31 and 15:00 (17 points a day on average, 382 days). This was seen in the data, so
   the 2021 to 2026 option result cannot prove it. The test is the index alone on earlier years
   (before 24 May 2021) that no thread used for this. It holds only if the average move, in % of the
   index, is against the trend with a 95% interval that excludes zero.

The earlier years confirmed the fade (561 days, see Result), so one more option rule is run once:
**fade_itm_option**. It is trend_itm_option with the direction reversed and nothing else changed.
Because the signal was found in 2021 to 2026, its option result there is optimistic by construction.

## Result

The full table is in `odta/skills/index-option-playbook/references/evidence.md`. No idea met the pass
mark on NIFTY or SENSEX.

- The two "expiry jackpot" ideas and the midday straddle lost money before costs as well.
- Following the 10-day trend lost Rs 854 per NIFTY trade.
- The fade signal passed its own test on the index: 0.13% against the trend per day on 561 days from
  2015 to May 2021 (95% range 0.05% to 0.22%). As an option trade it made Rs 345 on NIFTY (95% range
  -163 to 864) and lost Rs 958 on SENSEX, so it fails.
- The expiry premium breakout made Rs 109 on NIFTY and Rs 227 on SENSEX, but lost in the second half
  of both.

The last two are logged as signals for forward testing. SENSEX shares most of its days and moves with
NIFTY, so it is a weak second check, not an independent one.

## Run it

The script is not in this repository, because it needs the backtester from pull request 3. It is
`strategy-ideas/long_ideas.py` in the project files. The option prices are the third-party set described
in pull request 2 (non-commercial licence). The 2015 to 2021 index prices are from
https://huggingface.co/datasets/BharathPESU/nifty50-1min-data (MIT).
