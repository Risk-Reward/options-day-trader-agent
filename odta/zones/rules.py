"""Order blocks, liquidity levels and traps, found on closed candles with fixed rules.

The ideas are public trading concepts. The sizes below were set before the test and not tuned to it:

- Swing: a high (or low) with two lower highs (higher lows) on each side.
- Break: a close beyond the latest swing. It sets the trend.
- Order block: the last candle against the move before a break, if the move from that candle to the
  close of the break is at least 1.5 average candle ranges. The zone is that candle, high to low.
- Liquidity: a swing that price has not passed yet, where stop-losses are likely to rest. Swings at
  nearly the same price count as one, stronger level. Yesterday's high and low are levels too.
- Trap: price passes a level, and closes back within three candles, the first one included.

Nothing here looks ahead: each result says at which candle it became known, and a later candle never
adds an earlier one. docs/strategies/order_blocks.md has the test. No rule passed.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

SWING = 2
RANGE_CANDLES = 14
MIN_MOVE = 1.5  # average ranges, from the order block to the close of the break
LOOK_BACK = 20  # candles in which the order block is searched
SAME_LEVEL = 0.15  # average ranges
TRAP_CANDLES = 3
TRAP_MIN, TRAP_MAX = 0.1, 1.5  # average ranges beyond the level. Deeper is a real break
STOP_ROOM = 0.1  # average ranges beyond the zone or the trap
REWARD = 2  # target, in multiples of the risk
FRESH, TESTED, BROKEN = "fresh", "tested", "broken"


@dataclass
class Zone:
    side: int  # 1 = demand (price may rise from it), -1 = supply
    low: float
    high: float
    at: int  # the order block candle
    known: int  # the candle whose close made it an order block
    move: float  # size of the move away, in average ranges
    room: float  # STOP_ROOM in price
    touched: int | None = None
    touched_with_trend: bool | None = None
    broken: int | None = None

    @property
    def state(self) -> str:
        return BROKEN if self.broken is not None else FRESH if self.touched is None else TESTED

    @property
    def entry(self) -> float:
        return self.high if self.side > 0 else self.low

    @property
    def stop(self) -> float:
        return self.low - self.room if self.side > 0 else self.high + self.room


@dataclass
class Level:
    side: int  # 1 = above price (highs), -1 = below (lows)
    price: float
    at: int
    touches: int = 1
    name: str = "swing"
    passed: int | None = None


@dataclass
class Trap:
    side: int  # the direction price turned to: 1 after a fake break down
    level: float
    extreme: float
    at: int  # the candle of the extreme
    known: int  # the candle that closed back
    stop: float


@dataclass
class Scan:
    zones: list[Zone] = field(default_factory=list)
    levels: list[Level] = field(default_factory=list)
    traps: list[Trap] = field(default_factory=list)
    trend: int = 0
    trend_since: int | None = None
    average_range: float = 0.0


def scan(candles: pd.DataFrame, daily_levels: bool = True) -> Scan:
    """candles: closed, oldest first, indexed by start time, with open, high, low and close."""
    o, h, l, c = (candles[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    days = candles.index.normalize().to_numpy()
    before = np.r_[np.nan, c[:-1]]
    true_range = np.fmax(h, before) - np.fmin(l, before)
    average = pd.Series(true_range).rolling(RANGE_CANDLES).mean().to_numpy()
    # Everything is written once, for rises. For falls the prices are turned upside down.
    price = {1: (o, h, l, c), -1: (-o, -l, -h, -c)}
    found = Scan()
    swing = {1: None, -1: None}  # the latest swing that no close has passed
    open_zones: list[Zone] = []
    open_levels: list[Level] = []
    testing: list[Level] = []  # passed a moment ago, and may still be a trap
    day_start = 0

    for i in range(len(c)):
        if i and days[i] != days[i - 1]:
            if daily_levels:
                open_levels = [x for x in open_levels if x.name == "swing"]
                for side, extreme in ((1, h[day_start:i].max()), (-1, l[day_start:i].min())):
                    where = day_start + int((price[side][1][day_start:i]).argmax())
                    _add_level(open_levels, side, extreme, where, 0, "previous day")
            day_start = i
        unit = average[i - 1] if i else np.nan
        if not unit > 0:
            continue

        for zone in open_zones:
            _, _, low, close = price[zone.side]
            edge, far = (zone.high, zone.low) if zone.side > 0 else (-zone.low, -zone.high)
            if zone.touched is None and low[i] <= edge:
                zone.touched, zone.touched_with_trend = i, found.trend == zone.side
            if close[i] < far:
                zone.broken = i
        open_zones = [z for z in open_zones if z.broken is None]

        for level in open_levels:
            if level.side * (price[1][1 if level.side > 0 else 2][i] - level.price) > 0:
                level.passed = i
                testing.append(level)
        open_levels = [x for x in open_levels if x.passed is None]
        waiting = []
        for level in testing:
            _, high, _, close = price[level.side]
            line = level.side * level.price
            where = level.passed + int(high[level.passed:i + 1].argmax())
            depth = (high[where] - line) / unit
            if depth > TRAP_MAX:
                continue
            if close[i] < line:
                if depth >= TRAP_MIN:
                    extreme = level.side * high[where]
                    found.traps.append(Trap(
                        -level.side, level.price, extreme, where, i,
                        extreme + level.side * STOP_ROOM * unit,
                    ))
            elif i - level.passed + 1 < TRAP_CANDLES:
                waiting.append(level)
        testing = waiting

        for side in (1, -1):
            opened, high, low, close = price[side]
            at = swing[side]
            if at is not None and close[i] > high[at]:
                if found.trend != side:
                    found.trend_since = i
                found.trend = side
                swing[side] = None
                block = next(
                    (j for j in range(i - 1, max(-1, i - 1 - LOOK_BACK), -1) if close[j] < opened[j]),
                    None,
                )
                known = any(z.at == block and z.side == side for z in found.zones)
                if block is not None and not known:
                    move = (close[i] - low[block]) / unit
                    # After a slow move, price may already have been back in the candle
                    clean = low[i] > high[block] or i - block <= SWING
                    if move >= MIN_MOVE and clean and close[i] > high[block]:
                        zone = Zone(side, l[block], h[block], block, i, move, STOP_ROOM * unit)
                        found.zones.append(zone)
                        open_zones.append(zone)
            m = i - SWING
            if m >= SWING:
                around = np.r_[high[m - SWING:m], high[m + 1:i + 1]]
                if (high[m] > around).all():
                    swing[side] = m
                    if close[m + 1:i + 1].max() <= high[m]:
                        _add_level(open_levels, side, side * high[m], m, SAME_LEVEL * unit, "swing")

    found.levels = open_levels
    found.average_range = float(average[-1]) if len(c) >= RANGE_CANDLES + 1 else 0.0
    return found


def _add_level(levels: list[Level], side: int, price: float, at: int, near: float, name: str):
    for level in levels:
        if near and level.side == side and level.name == name and abs(level.price - price) <= near:
            level.touches += 1
            level.price = side * max(side * level.price, side * price)  # the stops rest beyond both
            level.at = at
            return
    levels.append(Level(side, float(price), at, name=name))


# --- the board ---

WEIGHTS = {"move": 30, "against_nifty": 20, "average_price": 20, "trend": 15, "volume": 15}
CHOPPY_PATH = 0.12  # net move today, as a share of all the five-minute moves added up
CHOPPY_SIDE = 0.6  # share of closes on the same side of the day's average price
MIN_CANDLES = 6  # half an hour


def strength(today: pd.DataFrame, previous_close: float, day_range: float, nifty_move: float,
             trend: int, usual_volume: float) -> dict:
    """How clearly a share moves today, 0 to 100, and in which direction.

    day_range: average high minus low of a day. nifty_move: NIFTY's move today in its own average
    day ranges. usual_volume: shares traded by this time of an average day. Choppy shares get 0.
    """
    close = today["close"].to_numpy(float)
    move = (close[-1] - previous_close) / day_range
    side = 1 if move >= 0 else -1
    volume = today["volume"].to_numpy(float)
    typical = (today["high"] + today["low"] + today["close"]).to_numpy(float) / 3
    traded = volume.cumsum()
    has_volume = traded[-1] > 0
    average = (
        (typical * volume).cumsum() / np.maximum(traded, 1) if has_volume
        else typical.cumsum() / np.arange(1, len(typical) + 1)
    )
    on_side = float((side * (close - average) > 0).mean())
    path = np.abs(np.diff(np.r_[today["open"].iloc[0], close])).sum()
    straight = abs(close[-1] - today["open"].iloc[0]) / path if path else 0.0
    ratio = float(traded[-1] / usual_volume) if has_volume and usual_volume else None
    parts = {
        "move": min(abs(move), 1),
        "against_nifty": float(np.clip(side * (move - nifty_move), 0, 1)),
        "average_price": max(0.0, (on_side - 0.5) * 2),
        "trend": 1.0 if trend == side else 0.0,
        "volume": float(np.clip(((ratio or 0) - 0.5) / 1.5, 0, 1)),
    }
    choppy = bool(len(close) < MIN_CANDLES or straight < CHOPPY_PATH or on_side < CHOPPY_SIDE)
    score = 0 if choppy else round(sum(WEIGHTS[k] * v for k, v in parts.items()))
    return {
        "side": side, "score": score, "choppy": choppy, "volume_ratio": ratio and round(ratio, 1),
        "average_price": float(average[-1]),
    }
