"""The NIFTY rules on NIFTY 50 shares: buy or short the share itself, in and out the same day.

The rules are those of nifty_setups.py, unchanged. They hold sizes in index points, so a share's
prices are scaled to about the level of the index before they run. Only closed five-minute
candles are used, and docs/strategies/nifty50_stocks.md has the test.

No rule passed. The signals are for looking at, and nothing buys from them.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from odta.strategy import nifty_setups as rules

# From 30 September 2026, when BSE replaced Wipro
NIFTY_50 = (
    "ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJAJFINSV BAJFINANCE BEL "
    "BHARTIARTL BSE CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE "
    "HINDALCO HINDUNILVR ICICIBANK INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI "
    "MAXHEALTH NESTLEIND NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA "
    "TATACONSUM TATASTEEL TCS TECHM TITAN TMPV TRENT ULTRACEMCO"
).split()

SCALE_TO = 25_000
HISTORY_SESSIONS = 12  # complete earlier sessions that the rules need
STACK_SESSIONS = 8  # supertrend depends on its start. After a few days that no longer matters
RANGE_DAYS = 14
LIMIT = 75  # percent. Pritam's rule of 1 January 2027: only signals above it are entries
PRICES = ["open", "high", "low", "close"]


@dataclass(frozen=True)
class Evidence:
    name: str
    won: float  # percent of trades with a profit after costs
    trades: int
    average: float  # Rs per trade of Rs 10,000, after costs
    low: float  # 95% range of the average
    high: float

    @property
    def takeable(self) -> bool:
        return self.won > LIMIT and self.average > 0


# NIFTY 50 shares, 26 October to 31 December 2026
EVIDENCE = {
    rules.FADE: Evidence("FADE", 39.5, 851, -36, -56, -18),
    rules.STACK: Evidence("STACK", 29.2, 787, -31, -39, -23),
    rules.PIVOT: Evidence("PIVOT", 39.8, 412, -24, -38, -10),
}


def intraday_cost(value: float) -> float:
    """Rs to buy and sell shares worth `value` on one day at INDmoney, with 0.02% slippage a side.

    Brokerage 0.1% an order, at least Rs 2 and at most Rs 20, from its price page of January 2027.
    """
    brokerage = 2 * max(2.0, min(20.0, 0.001 * value))
    exchange = 2 * value * (0.0000307 + 0.000001)
    return 1.18 * (brokerage + exchange) + value * (0.00025 + 0.00003 + 2 * 0.0002)


def usable_days(five: pd.DataFrame) -> pd.DataFrame:
    """Candles by start time, without the days that miss one before 15:00.

    A missing later candle is filled with the last price, because every trade is over by then.
    """
    minutes = rules.minute_of(five.index)
    five = five[(minutes >= rules.OPEN) & (minutes < rules.CLOSE)]
    kept = []
    for day, rows in five.groupby(five.index.date):
        start = pd.Timestamp(day) + pd.Timedelta(minutes=rules.OPEN)
        rows = rows.reindex(pd.date_range(start, rows.index[-1], freq="5min"))
        missing = rows["close"].isna()
        if (missing & (rules.minute_of(rows.index) < rules.EXIT)).any():
            continue
        close = rows["close"].ffill()
        kept.append(rows.where(rows.notna(), close, axis=0))
    return pd.concat(kept) if kept else five.iloc[:0]


def _minutes(five: pd.DataFrame) -> pd.DataFrame:
    """One-minute rows, by end, that add up to the five-minute ones.

    The price stays at the open until the last minute, so a close is never known too early.
    """
    o, h, l, c = (five[k].to_numpy() for k in PRICES)
    rows = np.empty((len(five), 5, 4))
    rows[:, 0] = np.c_[o, h, l, o]
    rows[:, 1:4] = o[:, None, None]
    rows[:, 4] = np.c_[o, np.maximum(o, c), np.minimum(o, c), c]
    ends = five.index.to_numpy()[:, None] + np.arange(1, 6) * np.timedelta64(1, "m")
    return pd.DataFrame(rows.reshape(-1, 4), index=pd.DatetimeIndex(ends.ravel()), columns=PRICES)


def evaluate(five: pd.DataFrame, day) -> tuple[list[dict], dict]:
    """Every signal of `day` so far, with its exit if it is over, and the levels now.

    five has the closed candles of usable_days, earlier sessions included.
    """
    dates = five.index.date
    if not (dates == day).any():
        raise ValueError("today's candles are missing or have a gap")
    if len(set(dates[dates < day])) < HISTORY_SESSIONS:
        raise ValueError(f"needs {HISTORY_SESSIONS} complete earlier days")
    scale = SCALE_TO / five["close"].iloc[-1]
    bars = _minutes(five[PRICES] * scale)
    history, today = bars[bars.index.date < day], bars[bars.index.date == day]
    previous = history[history.index.date == history.index[-1].date()]
    high, low = previous["high"].max(), previous["low"].min()
    now = int(rules.minute_of(today.index[-1:])[0])
    days = history.groupby(history.index.date)
    day_range = (days["high"].max() - days["low"].min()).tail(RANGE_DAYS).mean()
    recent = pd.concat([history.tail(STACK_SESSIONS * 375), today])

    # No option expires on a share held for a day, so FADE has no expiry day to skip
    fade, _ = rules.fade(history, today, expiry_day=False)
    pivot, _ = rules.sneaky_pivot(today, high, low, now)
    stack, _ = rules.indicator_stack(recent, day)
    found = []
    for trigger in (fade, pivot, *stack):
        if trigger:
            trade = _follow(trigger, today, recent, day_range)
            found.append({k: v / scale if k in _SCALED and v else v for k, v in trade.items()})
    spot = float(today["close"].iloc[-1])
    support, resistance = rules.support_and_resistance(today, spot, high, low)
    levels = {"price": spot, "support": support, "resistance": resistance}
    levels = {k: float(v / scale) if v else None for k, v in levels.items()}
    levels["change"] = round((spot / previous["close"].iloc[-1] - 1) * 100, 2)
    return sorted(found, key=lambda t: t["minute"]), levels


_SCALED = {"entry", "stop", "target", "exit"}


def _follow(trigger: rules.Trigger, today, recent, day_range: float) -> dict:
    """The trade of a trigger up to the last candle. A stop and a target in one candle is a stop."""
    sign = 1 if trigger.side == "CE" else -1
    minutes = rules.minute_of(today.index)
    bar = today[minutes == trigger.minute].iloc[0]
    entry = bar["close"]
    if trigger.setup == rules.PIVOT:  # a resting order at the broken level, or the open beyond it
        second = today[(minutes > rules.OPEN + 15) & (minutes <= rules.OPEN + 30)]
        level = (
            second["high"].max() + rules.TICK if sign > 0 else second["low"].min() - rules.TICK
        )
        entry = sign * max(sign * level, sign * bar["open"])
    stop = trigger.index_stop or entry - sign * day_range
    trade = {
        "setup": trigger.setup, "side": "BUY" if sign > 0 else "SHORT", "minute": trigger.minute,
        "entry": float(entry), "stop": float(stop), "target": trigger.index_target,
        "exit": None, "exit_minute": None, "exit_reason": None,
    }
    trend = None
    if trigger.setup == rules.STACK:
        candles = rules.five_minutes(recent)
        trend = pd.Series(rules.supertrend(candles), candles.index)
    later = today[(minutes > trigger.minute) & (minutes <= rules.EXIT)]
    for at, opened, high, low, close in later[PRICES].itertuples():
        worst, best = (low, high) if sign > 0 else (high, low)
        minute = at.hour * 60 + at.minute
        if sign * (worst - stop) <= 0:
            price, reason = sign * min(sign * stop, sign * opened), "stop-loss"
        elif trigger.index_target and sign * (best - trigger.index_target) >= 0:
            price, reason = trigger.index_target, "target"
        elif trend is not None and trend.get(at) == -sign:
            price, reason = close, "supertrend turned"
        elif minute >= rules.EXIT:
            price, reason = close, "15:00"
        else:
            continue
        return trade | {"exit": float(price), "exit_minute": minute, "exit_reason": reason}
    return trade
