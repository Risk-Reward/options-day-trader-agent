---
name: index-option-playbook
description: Tested rules for buying NIFTY, BANKNIFTY and SENSEX options intraday. Load it before you plan or enter any index option trade, and before you reuse a setup from a video or book. It lists the setups that lost money, the cost a trade must beat, the setups to log for forward testing, and how to work out the missing parts of an idea such as Sneaky Pivot.
---

# Index option playbook

You can only buy options, 1 lot per order, and everything closes at square-off. Fifty setups were
tested on real option prices with those charges. **None has passed**, so the default is no index
option trade. Numbers are in `references/evidence.md`, and sources in `references/sources.md`.

## 1. Can this order be sent?

- If you have the tool get_nifty_signal, you may buy NIFTY options on paper, and only the option that
  a current ENTER signal names. It calculates the four setups of step 4, so do not work them out
  yourself. Every other buy is rejected.
- Without that tool, the risk manager rejects NIFTY, BANKNIFTY and SENSEX options. Do not retry with
  another symbol or strike. Treat the setups in step 4 as signals to log, not orders to place.
- In live mode, index options are always rejected.
- The tests used index options. They say nothing certain about a stock option, but the cost check in
  step 3 applies to one as well.

## 2. Is it a setup that already failed?

Do not enter on any of these alone, whatever the source claims:

- Bollinger band or opening range breakout, or open interest buildup
- Straddle bought at 09:30, 11:20, or 13:30 on expiry day ("gamma blast")
- Out-of-the-money option on an expiry-afternoon breakout ("hero zero"). It won 8% of the time
- Following a 10-day index trend from 09:30 to 15:00. The index moved against the trend on average
- Sneaky Pivot, a reversal at yesterday's high or low. Log it as in step 4
- Buying a call or put because its premium rose 10 points from Rs 50, or broke Rs 180 at 09:30
- On expiry day, buying the option that breaks its own morning high, or the side a straddle breakout points
  to after a quiet morning
- A doji after a pullback on the 3-minute chart
- A fake move at a 5-day or monthly low or high, or at the day's swing levels, with its stop and target
- The first hour's trend: NIFTY 0.4% from its open at 10:30, held to 15:00
- Buying an uptrend's pullback to the 20-day average (J Law's idea) and selling the same day. The index
  itself did not rise by 15:00, before any option cost
- 5-minute entries, pullback or breakout, in the direction of the 15-minute averages
- The entry and exit pair on 1-minute candles
- A call bought at 15:15 and sold the next morning
- Options held 5 to 10 days on a 55-day trend, a jump in India VIX, a break from a quiet market, futures open
  interest, or market breadth

Straddle, strangle, iron fly, iron condor, credit spread, calendar and ratio trades need a sold leg.
You cannot place them, so do not copy one leg of them.

## 3. Does the expected gain beat the cost?

1. Cost per unit of premium = (Rs 47 + 0.24% of premium x quantity) / quantity + the bid-ask spread.
   For 1 NIFTY lot of 65 at a premium of 100, with a spread of 1 point, that is about 2 points.
2. Expected gain = delta x the index move you expect before your exit, minus time decay until then.
3. Skip the trade unless the expected gain is at least twice the cost.

Time decay on the at-the-money weekly option (share of the premium at the last close):

| When | Decay |
|---|---|
| Expiry day | Almost everything left; more than half of it after 13:25 |
| Other days | Concentrated at the open and in the afternoon; least from 11:20 to 13:25 |

A trade that needs a slow move on expiry afternoon is the worst one to buy.

## 4. Setups to log for forward testing

With get_nifty_signal, skip this section: the tool applies these rules and records each signal.
Otherwise, log each signal once with `log_decision`, action_type `analysis`, and the setup name in the summary.
Put the strike, the premium at the signal and the exit premium in data_points. Do this in paper mode
only. In live mode, ignore this section.

**fade_itm_option** (not an expiry day)
1. From `index_ohlcv`, take the last 11 NIFTY 50 closes before today. z = the sum of the 10 daily log
   returns / (their standard deviation x 3.162).
2. No signal if z is between -1 and 1.
3. At 09:30, z of 1 or more signals a put 150 points in the money; -1 or less signals a call 150 points
   in the money. Use the nearest weekly expiry.
4. Exit at 15:00, or when the loss reaches Rs 5,000.

This goes against the general rule not to fight the trend. Log it anyway: that is the test.

**expiry_premium_breakout** (expiry day only)
1. At 09:45, fix the at-the-money strike. Record the high and low of the call premium and of the put
   premium from 09:45 to 10:15.
2. From 10:15 to 14:45, a one-minute close above that option's own high is a signal to buy it. One
   signal per side.
3. Exit when the premium closes at or below its range low, at 15:00, or when the loss reaches Rs 5,000.

**indicator_stack** (any day, 5-minute index candles, from a video by DD Nifty)
1. Call side: a candle closes above supertrend (10, 3), above yesterday's pivot level R1 and above the
   upper Bollinger band (20, 2), with RSI (14) above 70. R1 = 2 x P - yesterday's low, where
   P = (yesterday's high + low + close) / 3.
2. Put side: the mirror. Below supertrend, S1 (2 x P - yesterday's high) and the lower band, RSI below 30.
3. The signal fires if the index breaks that candle's high (call) or low (put) within the next 5 minutes, up
   to 14:45. One signal per side per day.
4. Log the option priced nearest to 1% of the index. Exit when a candle closes on the other side of
   supertrend, at 15:00, or when the loss reaches Rs 5,000.
5. With fewer than 40 complete candles, counting yesterday's, log no signal.

**sneaky_pivot_opening**: follow the signal steps in `references/sneaky-pivot.md`.

If the prices for a step are missing or incomplete, log no signal.

## 5. When an idea is incomplete

A screenshot or a short video often leaves parts out. Work them out in this order, and never send an order
on the result:

1. **List what is shown.** Write down only the levels, candles and direction that are visible.
2. **Find the missing parts.** Every setup needs a timeframe, a trigger, a stop, a target and a time exit.
   Look in `references/` first, then ask the news agent to search for the setup's name.
3. **Derive what is still missing:**
   - Timeframe: the one that shows the pattern in about 2 to 5 candles. Use 15 minutes if unclear.
   - Trigger: a break of the candle that turned. Never the first touch of a level.
   - Stop: just beyond the point that proves the idea wrong.
   - Target: the next level the source draws. Skip the idea if that is nearer than the stop.
   - Time exit: 15:00 at the latest.
4. **Label each part** as shown, found or derived.
5. **Run steps 2 and 3 of this playbook.** Then log the signal as in step 4, with the labels in reasoning.
   Keep the rules fixed for the day.

`references/sneaky-pivot.md` is a worked example.

## 6. Before you trust a new idea

Reject it unless the source gives exact entry and exit rules and results after costs, and the result
holds in each half of the period. Check whether points mean index points or premium points. A win rate
without the average loss says nothing.
