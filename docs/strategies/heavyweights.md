# The 7 heaviest Nifty stocks: do they move first?

Asked by the owner on 1 January 2027: if the major stocks fall, Nifty falls, so their build-up should show
where Nifty goes. The groups and limits in `odta/strategy/heavyweights.py` were fixed before the test ran.

**Data:** NSE's daily F&O files, 8 July 2024 to 31 December 2026, 617 days. Today's 7 stocks and weights
(44.6% of the index, NSE factsheet of 31 December 2026) were used for the whole period.

| Reading | Followed by | Cases | Right | 95% range |
|---|---|---|---|---|
| Weighted average CALL or PUT | Nifty, the same day | 436 | 86% | 83 to 89 |
| Weighted average CALL | Nifty up the next day | 168 | 48% | 40 to 55 |
| Weighted average PUT | Nifty down the next day | 267 | 52% | 46 to 58 |
| The 7 and Nifty both CALL | Nifty up the next day | 124 | 45% | 36 to 54 |
| The 7 and Nifty both PUT | Nifty down the next day | 195 | 52% | 45 to 59 |
| Price move of the 7 | Nifty, the next day | 615 | 50% | 46 to 54 |

**Result: not passed.** The stocks are part of the index, so they move with it and not before it. No reading
over 1 or 15 days, looking 1, 5 or 15 days ahead, was right more than 75% of the time. The best one, a 15-day
average of 0.9 or more in size, was right 72% of the time over the next 15 days, but its 60 cases overlap and
come from about 12 separate periods, and it was the best of about 140 figures.

**Not tested:** the same reading during the day. There is no history of intraday futures open interest.
`YYYY-MM-DD-heavyweights.jsonl` records it from now on, so that it can be tested later.
