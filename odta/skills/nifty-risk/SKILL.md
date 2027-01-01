---
name: nifty-risk
description: How much a new NIFTY option trade may lose, and when none is allowed. Load it to read or explain agents.risk in get_nifty_signal.
---

# NIFTY risk

`agents.risk` in get_nifty_signal has the result. It can veto any entry, and nothing overrides it.

Loss budget = daily limit (Rs 5,000) + today's result if it is a loss - what the open trades lose from the
last price to their stops.

There is no new trade if:

1. the daily limit is reached,
2. 2 positions are open,
3. the loss budget is below Rs 2,000, because the stop would be within normal price noise, or
4. the contract has expired, or its premium is above Rs 500.

Otherwise the stop is where 1 lot loses the loss budget: Rs 5,000 is 77 premium points on 65 units. The
stop is not a guarantee. Price can jump past it: in tests, 7% of `indicator_stack` trades lost more
than Rs 5,000 after costs, and the worst lost Rs 7,868.

The Rs 2,000 and Rs 500 limits are derived for this agent, not tested. The result counts every signal
that may be bought (55% confidence or more, with a profit in its test) as bought, so it can be stricter than the paper account. The risk manager checks each order again.
