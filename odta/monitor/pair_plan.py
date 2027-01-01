"""Today's paper entries and exits by the rules of the skill nifty-entry-exit-pair, for the chart.

The rules are those of the version pair_all in docs/strategies/entry_exit_pair.md, which lost
Rs 174 per trade for 1 lot after costs. So this is a plan to look at. Nothing buys from it.
"""

from dataclasses import asdict, dataclass

import numpy as np

from odta.strategy import nifty_setups as rules
from odta.strategy.nifty_team import MAX_DIP, MIN_DIP, RANGE_BARS, RECOVERY_BARS, STOP_POINTS

SWINGS_KNOWN = rules.OPEN + 25  # until then, yesterday's high and low are levels too
# Index points to the target that pay twice the cost at delta 0.5: 65 units, a premium of about
# 150, and 1 point of spread. The premium itself is not known here.
MIN_GAIN = 2 * 2 * ((47 + 0.0024 * 150 * 65) / 65 + 1)
COLUMNS = ("minute", "open", "high", "low", "close")


@dataclass
class Pair:
    side: str
    minute: int  # end of the candle that closed back
    entry: float
    stop: float
    target: float
    exit_minute: int | None = None
    exit: float | None = None
    reason: str | None = None


def five_minute_candles(rows: list, size: int, as_of: float) -> dict[str, np.ndarray]:
    """Closed candles per day, as [end minute, open, high, low, close].

    rows are [start in Unix seconds, open, high, low, close] of `size` seconds, 60 or 300.
    """
    groups: dict[tuple[str, int], list] = {}
    for start, *prices in rows:
        local = int(start) + 19800  # IST
        minute = local % 86400 // 60
        end = minute - minute % 5 + 5
        closed = local - local % 300 + 300 - 19800 + 20 <= as_of  # the page can be seconds late
        if closed and rules.OPEN < end <= rules.CLOSE:
            groups.setdefault((str(np.datetime64(local, "s"))[:10], end), []).append(prices)
    days: dict[str, list] = {}
    for (day, end), part in sorted(groups.items()):
        if len(part) == 300 // size:
            o, h, l, c = zip(*part)
            days.setdefault(day, []).append([end, o[0], max(h), min(l), c[-1]])
    return {day: np.array(candles, dtype=float) for day, candles in days.items()}


def _swings(lows, closes, first: int, last: int) -> list[float]:
    """Turning points that candle `last` can know and that no candle up to it closed beyond."""
    return [
        float(lows[m])
        for m in range(first + 2, last - 1)
        if lows[m] < min(lows[m - 2], lows[m - 1], lows[m + 1], lows[m + 2])
        and closes[m + 1:last + 1].min() >= lows[m]
    ]


class _Side:
    """One direction. A put is the mirror of a call, with every price negated."""

    def __init__(self, name: str, candles, first: int, windows: list, yesterday):
        self.name, self.sign, self.first = name, 1 if name == "CE" else -1, first
        self.end = candles[:, 0]
        high, low, close = candles[:, 2], candles[:, 3], candles[:, 4]
        self.low, self.high, self.close = (
            (low, high, close) if self.sign > 0 else (-high, -low, -close)
        )
        ordered = [w if self.sign > 0 else (-w[1], -w[0]) for w in windows]
        self.lows, self.highs = [w[0] for w in ordered], [w[1] for w in ordered]
        if yesterday and self.sign < 0:
            yesterday = (-yesterday[1], -yesterday[0])
        self.yesterday = yesterday

    def supports(self, known: int, at: int) -> list[float]:
        early = [self.yesterday[0]] if self.yesterday and self.end[at] <= SWINGS_KNOWN else []
        return self.lows + early + _swings(self.low, self.close, self.first, known)

    def resistances(self, at: int) -> list[float]:
        early = [self.yesterday[1]] if self.yesterday and self.end[at] <= SWINGS_KNOWN else []
        return self.highs + early + [-v for v in _swings(-self.high, -self.close, self.first, at)]

    def average(self, before: int) -> float:
        part = slice(before - RANGE_BARS, before)
        return float((self.high[part] - self.low[part]).mean())

    def entry_at(self, i: int) -> Pair | None:
        dips = []
        for b in range(max(self.first, i - RECOVERY_BARS + 1), i + 1):
            average, dip = self.average(b), self.low[b:i + 1].min()
            dips += [
                dip for s in self.supports(b - 1, b)
                if self.close[b - 1] > s > self.low[b]
                and self.close[i] > s and (self.close[b:i] <= s).all()
                and MIN_DIP * average <= s - dip <= MAX_DIP * average
            ]
        if not dips:
            return None
        entry, stop = float(self.close[i]), float(min(dips)) - STOP_POINTS
        target = min((r for r in self.resistances(i) if r > entry), default=None)
        if target is None or target - entry < max(entry - stop, MIN_GAIN):
            return None
        return Pair(self.name, int(self.end[i]), *(round(self.sign * p, 2)
                                                  for p in (entry, stop, target)))

    def waiting(self) -> dict | None:
        """The next entry: where, how deep the dip must be, and the exits."""
        last = len(self.close) - 1
        level = max((s for s in self.supports(last, last) if s < self.close[last]), default=None)
        if level is None:
            return None
        target = min((r for r in self.resistances(last) if r > self.close[last]), default=None)
        average = self.average(last + 1)
        near, far = level - MIN_DIP * average, level - MAX_DIP * average
        if target is None or target - level < max(level - near + STOP_POINTS, MIN_GAIN):
            return None
        prices = {"level": level, "near": near, "far": far, "stop": far - STOP_POINTS,
                  "target": target}
        return {"side": self.name} | {k: round(float(self.sign * p), 2) for k, p in prices.items()}


def _close(pair: Pair, candles, i: int) -> None:
    minute, _, high, low, close = candles[i]
    sign = 1 if pair.side == "CE" else -1
    worst, best = (low, high) if sign > 0 else (high, low)
    if sign * (worst - pair.stop) <= 0:  # both in one candle counts as the stop
        pair.exit, pair.reason = pair.stop, "stop-loss"
    elif sign * (best - pair.target) >= 0:
        pair.exit, pair.reason = pair.target, "target"
    elif minute >= rules.EXIT:
        pair.exit, pair.reason = float(close), "time, 15:00"
    if pair.reason:
        pair.exit_minute = int(minute)


def plan(days: dict[str, np.ndarray], today: str, windows: list[tuple[float, float]]) -> dict | None:
    """Today's pairs so far, and what the next one waits for. None if candles are missing."""
    before = [day for day in sorted(days) if day < today]
    if today not in days or not before:
        return None
    previous = days[before[-1]]
    # A gap would move swings and ranges, and so invent or lose a pair
    for end, first in ((previous[-20:, 0], rules.CLOSE - 95), (days[today][:, 0], rules.OPEN + 5)):
        if end[0] != first or (np.diff(end) != 5).any():
            return None
    if previous[-1, 0] != rules.CLOSE:
        return None
    whole = previous[0, 0] == rules.OPEN + 5
    yesterday = (previous[:, 3].min(), previous[:, 2].max()) if whole else None
    old = previous[-20:]
    candles = np.vstack([old, days[today]])
    sides = [_Side(name, candles, len(old), windows, yesterday) for name in ("CE", "PE")]
    pairs: list[Pair] = []
    for i in range(len(old), len(candles)):
        if pairs and pairs[-1].reason is None:
            _close(pairs[-1], candles, i)
        elif candles[i, 0] <= rules.LAST_ENTRY:
            pair = next((p for s in sides if (p := s.entry_at(i))), None)
            if pair:
                pairs.append(pair)
    running = bool(pairs) and pairs[-1].reason is None
    late = candles[-1, 0] >= rules.LAST_ENTRY
    waiting = [] if running or late else [w for s in sides if (w := s.waiting())]
    note = ("Plan: one pair is open" if running else "Plan: no new entry after 14:45" if late
            else "Plan: waiting" if waiting else "Plan: no entry with a worthwhile target now")
    return {"pairs": [asdict(p) for p in pairs], "waiting": waiting, "note": note}
