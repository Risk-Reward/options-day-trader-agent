# J Law pullback idea on the index: test plan and result

**Status: fails for a same-day trade. The five-day hold passes on NIFTY BANK and just misses on NIFTY 50.**
The plan was committed before the run.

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
- An option test of the five-day hold is still needed. It would lose time value every day, and it only
  matters if the agent may hold overnight.

The script is `strategy-ideas/index_pullback.py` in the project files. Prices are from
https://huggingface.co/datasets/BharathPESU/nifty50-1min-data (MIT).
