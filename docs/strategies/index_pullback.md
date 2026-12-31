# J Law pullback idea on the index: test plan and result

**Status: plan, written and committed before the run.**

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
