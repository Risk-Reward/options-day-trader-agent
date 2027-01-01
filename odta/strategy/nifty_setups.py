"""The four NIFTY setups to forward-test, as fixed rules on one-minute candles.

They follow the rules of the tests in the index-option-playbook skill. None of them made
reliable money after costs, so their signals are for paper trading only.

Times are minutes after midnight, and a candle is known at its end: the 09:15 candle is known
at 09:16. Everything here uses closed candles only, so a later candle never changes a signal.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30
LAST_ENTRY, EXIT = 14 * 60 + 45, 15 * 60
STRIKE_STEP = 50
FADE_DAYS = 10
FADE_POINTS_IN_THE_MONEY = 150
RANGE_START, RANGE_END = 9 * 60 + 45, 10 * 60 + 15
STACK_MIN_BARS = 40
TICK = 0.05
MIN_SESSION = 300  # minutes. Shorter days, such as special sessions, are left out

FADE, BREAKOUT, STACK, PIVOT = (
    "fade_itm_option", "expiry_premium_breakout", "indicator_stack", "sneaky_pivot_opening"
)

# NIFTY, 24 May 2021 to 2 July 2026, Rs per trade for 1 lot after costs
EVIDENCE = {
    FADE: {"trades": 382, "average": 345, "low": -163, "high": 864, "passed": False},
    BREAKOUT: {"trades": 313, "average": 109, "low": -371, "high": 615, "passed": False},
    STACK: {"trades": 592, "average": 300, "low": -57, "high": 659, "passed": False},
    PIVOT: {"trades": 250, "average": -38, "low": -487, "high": 419, "passed": False},
}


@dataclass(frozen=True)
class Trigger:
    setup: str
    side: str  # CE or PE
    minute: int  # when it became known
    strike: float | None = None  # None: the option priced nearest to 1% of the index
    index_stop: float | None = None
    index_target: float | None = None
    premium_stop: float | None = None


def clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def at_the_money(price: float) -> float:
    return float(round(price / STRIKE_STEP) * STRIKE_STEP)


def minute_bars(rows: list) -> pd.DataFrame:
    """Candles as the broker gives them, [start, open, high, low, close, ...], indexed by end.

    The candle that starts at 15:30 has the official close. It is kept here for window_levels, and
    session_bars drops it for the setups, because their backtests did not have it.
    """
    frame = pd.DataFrame(
        [r[1:5] for r in rows], columns=["open", "high", "low", "close"],
        index=pd.DatetimeIndex([pd.Timestamp(r[0]).tz_localize(None) for r in rows])
        + pd.Timedelta(minutes=1),
        dtype=float,
    )
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    minutes = minute_of(frame.index)
    return frame[(minutes > OPEN) & (minutes <= CLOSE + 1)]


def session_bars(bars: pd.DataFrame) -> pd.DataFrame:
    return bars[minute_of(bars.index) <= CLOSE]


def minute_of(index: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray(index.hour * 60 + index.minute)


def full_sessions(bars: pd.DataFrame) -> pd.DataFrame:
    sizes = bars.groupby(bars.index.date)["close"].transform("size")
    return bars[sizes >= MIN_SESSION]


def five_minutes(bars: pd.DataFrame) -> pd.DataFrame:
    """Finished five-minute candles, indexed by end."""
    if bars.empty:
        return bars
    grouped = bars.resample("5min", label="right", closed="right")
    result = grouped.agg({"open": "first", "high": "max", "low": "min", "close": "last"})
    return result[grouped["close"].count() == 5]


def supertrend(bars: pd.DataFrame, length: int = 10, width: float = 3.0) -> np.ndarray:
    """1 above the line, -1 below it, 0 while there are too few candles."""
    before = bars["close"].shift()
    true_range = pd.concat(
        [bars["high"] - bars["low"], (bars["high"] - before).abs(), (bars["low"] - before).abs()],
        axis=1,
    ).max(axis=1)
    atr = true_range.ewm(alpha=1 / length, min_periods=length).mean().to_numpy()
    middle = ((bars["high"] + bars["low"]) / 2).to_numpy()
    close = bars["close"].to_numpy()
    direction = np.zeros(len(bars), dtype=int)
    upper = lower = np.nan
    for i in range(len(bars)):
        if np.isnan(atr[i]):
            continue
        high, low = middle[i] + width * atr[i], middle[i] - width * atr[i]
        if i == 0 or direction[i - 1] == 0:
            upper, lower, direction[i] = high, low, 1
            continue
        old_upper, old_lower = upper, lower
        if high < old_upper or close[i - 1] > old_upper:
            upper = high
        if low > old_lower or close[i - 1] < old_lower:
            lower = low
        direction[i] = (
            1 if close[i] > old_upper else -1 if close[i] < old_lower else direction[i - 1]
        )
    return direction


def rsi(close: pd.Series, length: int = 14) -> pd.Series:
    change = close.diff()
    up = change.clip(lower=0).ewm(alpha=1 / length, min_periods=length).mean()
    down = (-change.clip(upper=0)).ewm(alpha=1 / length, min_periods=length).mean()
    return 100 - 100 / (1 + up / down)


def fade(history: pd.DataFrame, today: pd.DataFrame, expiry_day: bool) -> tuple[Trigger | None, str]:
    """Against the 10-day trend, at 09:30."""
    if expiry_day:
        return None, "No signal on expiry day"
    closes = history["close"].groupby(history.index.date).last()
    if len(closes) < FADE_DAYS + 1:
        return None, f"Needs {FADE_DAYS + 1} earlier days, has {len(closes)}"
    returns = np.log(closes).diff().tail(FADE_DAYS)
    z = returns.sum() / (returns.std() * FADE_DAYS**0.5)
    if not abs(z) >= 1:
        return None, f"No signal today: the 10-day trend is too weak (z {z:.1f})"
    side = "PE" if z > 0 else "CE"
    price = _close_at(today, 9 * 60 + 30)
    if price is None:
        return None, f"Signal for a {side} at 09:30"
    strike = at_the_money(price) + FADE_POINTS_IN_THE_MONEY * (1 if side == "PE" else -1)
    return Trigger(FADE, side, 9 * 60 + 30, strike), f"{side} signal at 09:30 (z {z:.1f})"


def premium_breakout(
    today: pd.DataFrame, options: dict[str, pd.DataFrame], expiry_day: bool, now: int
) -> tuple[list[Trigger], str]:
    """On expiry day, an option that closes above its own 09:45 to 10:15 range.

    options holds the candles of the call and the put that were at the money at 09:45.
    """
    if not expiry_day:
        return [], "Expiry day only"
    if now < RANGE_END:
        return [], "Measuring the range until 10:15"
    price = _close_at(today, RANGE_START)
    found, notes = [], []
    for side in ("CE", "PE"):
        close = options.get(side, today.iloc[:0])["close"]
        minutes = minute_of(close.index)
        span = close[(minutes >= RANGE_START) & (minutes <= RANGE_END)]
        if price is None or len(span) < RANGE_END - RANGE_START + 1:
            notes.append(f"{side} prices are incomplete")
            continue
        later = close[(minutes > RANGE_END) & (minutes <= LAST_ENTRY)]
        above = later[later > span.max()]
        if above.empty:
            notes.append(f"{side} needs a close above {span.max():.2f}")
            continue
        minute = int(minute_of(above.index)[0])
        found.append(
            Trigger(BREAKOUT, side, minute, at_the_money(price), premium_stop=float(span.min()))
        )
        notes.append(f"{side} signal at {clock(minute)}")
    return found, "; ".join(notes)


def indicator_stack(bars: pd.DataFrame, day) -> tuple[list[Trigger], str]:
    """Supertrend, RSI, Bollinger band and pivot level agree, then the candle is broken."""
    five = five_minutes(bars)
    dates = five.index.date
    if (dates == day).sum() == 0 or (dates < day).sum() == 0 or len(five) < STACK_MIN_BARS:
        return [], "Too few candles so far"
    yesterday = five[dates == max(d for d in dates if d < day)]
    high, low, close = yesterday["high"].max(), yesterday["low"].min(), yesterday["close"].iloc[-1]
    pivot = (high + low + close) / 3
    direction, strength = supertrend(five), rsi(five["close"])
    average = five["close"].rolling(20).mean()
    spread = 2 * five["close"].rolling(20).std(ddof=0)
    agree = {
        "CE": (direction > 0) & (strength > 70) & (five["close"] > 2 * pivot - low)
        & (five["close"] > average + spread),
        "PE": (direction < 0) & (strength < 30) & (five["close"] < 2 * pivot - high)
        & (five["close"] < average - spread),
    }
    today = bars[bars.index.date == day]
    minutes, closes = minute_of(today.index), today["close"].to_numpy()
    found, notes = [], []
    for side, sign in (("CE", 1), ("PE", -1)):
        for stamp, bar in five[agree[side] & (dates == day)].iterrows():
            end = stamp.hour * 60 + stamp.minute
            if end + 5 > LAST_ENTRY:
                break
            level = bar["high"] if side == "CE" else bar["low"]
            window = (minutes > end) & (minutes <= end + 5)
            hits = minutes[window & (sign * (closes - level) > 0)]
            if len(hits):
                found.append(Trigger(STACK, side, int(hits[0])))
                notes.append(f"{side} signal at {clock(int(hits[0]))}")
                break
    trend = "above" if direction[-1] > 0 else "below"
    return found, "; ".join(notes) or (
        f"The four indicators do not agree. Price is {trend} supertrend, RSI {strength.iloc[-1]:.0f}"
    )


def supertrend_now(bars: pd.DataFrame) -> int:
    five = five_minutes(bars)
    return int(supertrend(five)[-1]) if len(five) else 0


def sneaky_pivot(
    today: pd.DataFrame, previous_high: float, previous_low: float, now: int
) -> tuple[Trigger | None, str]:
    """The first 15 minutes reach yesterday's low or high, and the next 15 turn back."""
    minutes = minute_of(today.index)
    first = today[minutes <= OPEN + 15]
    second = today[(minutes > OPEN + 15) & (minutes <= OPEN + 30)]
    if now < OPEN + 15:
        return None, "Waiting for the first 15 minutes"
    if len(first) < 15:
        return None, "The first 15 minutes are incomplete"
    low_reached, high_reached = first["low"].min() <= previous_low, first["high"].max() >= previous_high
    if low_reached == high_reached:
        return None, "No signal today: " + (
            "both levels were reached" if low_reached else "yesterday's high and low were not reached"
        )
    if now < OPEN + 30:
        return None, "Waiting for the 09:30 candle to close"
    if len(second) < 15:
        return None, "The 09:30 candle is incomplete"
    side, sign = ("CE", 1) if low_reached else ("PE", -1)
    if sign * (second["close"].iloc[-1] - second["open"].iloc[0]) <= 0:
        return None, "No signal today: the 09:30 candle did not turn back"
    if side == "CE":
        level, target = second["high"].max() + TICK, previous_high
        stop = min(first["low"].min(), second["low"].min()) - TICK
    else:
        level, target = second["low"].min() - TICK, previous_low
        stop = max(first["high"].max(), second["high"].max()) + TICK
    if not sign * stop < sign * level < sign * target:
        return None, "No signal today: the entry is not between stop and target"
    window = today[(minutes > OPEN + 30) & (minutes <= OPEN + 45)]
    touched = window["high"] >= level if side == "CE" else window["low"] <= level
    if touched.any():
        minute = int(minute_of(window.index[touched])[0])
        trigger = Trigger(PIVOT, side, minute, at_the_money(window["close"][touched].iloc[0]),
                          index_stop=float(stop), index_target=float(target))
        return trigger, f"{side} signal at {clock(minute)}"
    if now >= OPEN + 45:
        return None, "No signal today: the level was not broken by 10:00"
    return None, f"{side} signal if the index trades {'above' if side == 'CE' else 'below'} {level:.2f}"


def swings(today: pd.DataFrame) -> tuple[list[float], list[float]]:
    """Today's five-minute turning points that no later candle has closed beyond."""
    five = five_minutes(today)
    lows, highs, closes = (five[c].to_numpy() for c in ("low", "high", "close"))
    below, above = [], []
    for i in range(2, len(five) - 2):
        around = [i - 2, i - 1, i + 1, i + 2]
        if (lows[i] < lows[around]).all() and (closes[i + 1:] >= lows[i]).all():
            below.append(float(lows[i]))
        if (highs[i] > highs[around]).all() and (closes[i + 1:] <= highs[i]).all():
            above.append(float(highs[i]))
    return below, above


def support_and_resistance(
    today: pd.DataFrame, spot: float, previous_high: float, previous_low: float
) -> tuple[float | None, float | None]:
    """The nearest turning point below and above the price. Yesterday's low and high count too.

    A turning point is a five-minute low (high) with two higher lows (lower highs) on each side.
    """
    lows, highs = swings(today)
    below = [s for s in [previous_low, *lows] if s <= spot]
    above = [r for r in [previous_high, *highs] if r >= spot]
    return max(below, default=None), min(above, default=None)


def window_levels(history: pd.DataFrame) -> dict[str, float | None]:
    """Lowest low and highest high of the last 5 completed days, and of the last 1, 2 and 3
    calendar months, official closes included. None if the candles do not go back far enough."""
    days = pd.DatetimeIndex(sorted(set(history.index.normalize())))
    last = days[-1]
    starts = {"5d": days[-5] if len(days) >= 5 else None}
    for months in (1, 2, 3):
        after = last - pd.DateOffset(months=months)
        # A long weekend can stand between the date and the first trading day after it.
        reached = days[0] <= after + pd.Timedelta(days=5)
        starts[f"{months}m"] = after + pd.Timedelta(days=1) if reached else None
    levels = {}
    for name, start in starts.items():
        window = None if start is None else history[history.index >= start]
        levels[f"low_{name}"] = None if window is None else float(window["low"].min())
        levels[f"high_{name}"] = None if window is None else float(window["high"].max())
    return levels


def _close_at(bars: pd.DataFrame, minute: int) -> float | None:
    match = bars["close"][minute_of(bars.index) == minute]
    return float(match.iloc[0]) if len(match) else None
