---
name: nifty-entry-exit-pair
description: Entry, stop, target and time exit of a NIFTY option as one pair. Load it to read or explain agents.entry_exit_pair in get_nifty_signal. Shown only, never bought.
---

# NIFTY entry and exit pair

An entry is valid only if its stop, target and time exit are fixed at the same moment. If a part is
missing, there is no pair.

`agents.entry_exit_pair` in get_nifty_signal has the pair. Read it, and do not build your own.

**Shown only. Never buy it.** In a test on real option prices it lost Rs 181 per trade after costs (534
trades, 95% range -334 to -22). The system rejects a buy that rests on it.

| Part | Call (put is the mirror) |
|---|---|
| Trigger | A fake move below a 5-day or monthly low: see `nifty-fake-move` |
| Entry | Close of the candle that came back |
| Stop | 1 point below the lowest low of the dip |
| Target | Nearest resistance: a 5-day or monthly high, or today's swing high |
| Time exit | 15:00. No new pair after 14:45 |
| Option | At the money, nearest weekly expiry |

There is no pair if the target is nearer than the stop, if the expected gain is less than twice the cost, if
the planned loss is more than the loss budget, or if a pair is open.

| State | Meaning |
|---|---|
| WAITING | No trigger yet. `watch` has the nearest levels |
| OPEN | All parts are fixed. The first of stop, target and 15:00 ends it |
| CANCELLED | A trigger came without a valid pair, or it is past 14:45. `summary` says why |

`stop_premium` and `target_premium` are estimates with delta. The index levels decide the exit.
