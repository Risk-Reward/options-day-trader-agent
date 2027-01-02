---
name: nifty-option-chain
description: Whether the NIFTY option chain agrees with a call or a put. Load it to read or explain agents.option_chain in get_nifty_signal.
---

# NIFTY option chain check

`agents.option_chain` in get_nifty_signal has the result. Read it, and do not recalculate it.
It is read again at every check, about every 20 seconds from 09:15 to 15:30. `time` is the last reading.
`CE` and `PE` say whether the chain is for, against or mixed for buying that side. Each signal keeps the
answer from its entry in `chain_check`.

Four readings of the nearest expiry, 10 strikes on each side, each vote up (1), down (-1) or neither (0):

| Vote | Up | Down |
|---|---|---|
| pcr: put OI / call OI | 1.2 or more | 0.8 or less |
| oi_change: OI added today, puts against calls | Puts clearly more | Calls clearly more |
| walls: price between the largest put and call OI | Near the put strike | Near the call strike |
| premium: OI added near the money, with the premium change | Calls bought, puts written | Puts bought, calls written |

`reading` covers only the 21 strikes nearest the money, which the votes use. `all_strikes` has the put-call
ratio and the largest strikes of the whole expiry, as other sites show them. The two ratios differ, so always
say which one you give, and compare a ratio only with an earlier one of the same kind.

Net 2 votes or more in the trade's direction is "for", 2 or more the other way is "against".

`open_interest` explains today's change since yesterday, for the strikes within 2 of the money, and lists the
3 strikes with the most OI:

| Premium | OI | Build-up | A call points | A put points |
|---|---|---|---|---|
| Up | Up | long build-up | up | down |
| Down | Up | short build-up | down | up |
| Up | Down | short covering | up | down |
| Down | Down | long unwinding | down | up |

`shift` is how far the largest put strike (support) and call strike (resistance) moved since the first reading
of the day. Neither adds a vote.

It is information only. On 1,297 trades from 2021 to 2025, entries with the chain for them won 44% and those
against it 34%, but the average result was not reliably different (Rs 406 and Rs 293). So never enter, skip or
raise a confidence because of it.
