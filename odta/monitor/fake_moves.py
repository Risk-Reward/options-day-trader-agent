"""Marks likely fake moves (inducement) on five-minute candles.

The idea: price makes a minor new low just below the last support, which draws in sellers and
triggers stops, and then recovers. The mirror case is a minor new high above resistance.

The project owner named the pattern, and the numbers below are derived. On one-minute prices of
NIFTY 50, RELIANCE and TCS (1,297 days from January 2021), there were about 3.5 marks a day in
each, and price was further in the direction of the recovery 30 minutes later in 50% to 52% of
cases. That is no edge, so the marks are information only and must not drive entries or exits.

Every mark uses only candles that had closed when it was made. A later candle never adds,
moves or removes an earlier mark.
"""

from dataclasses import dataclass

BAR_MINUTES = 5
SWING_BARS = 2  # support is a low with this many higher lows on each side
RECOVERY_BARS = 3  # price must close back above support by the third candle, the break included
RANGE_BARS = 12  # "minor" is measured against the average candle of the last hour
LATE_MINUTES = 3  # how long to wait for the last minute of a candle. Brokers can be late
MIN_DEPTH = 0.1  # in average candle ranges. Less is a touch, not a break
MAX_DEPTH = 1.0  # in average candle ranges. A deeper break counts as a real one


@dataclass(frozen=True)
class Bar:
    minute: int  # start, in minutes after midnight
    open: float
    high: float
    low: float
    close: float
    complete: bool = True


@dataclass(frozen=True)
class FakeMove:
    side: str  # "support" or "resistance"
    level: float
    level_minute: int
    extreme: float
    extreme_minute: int
    confirmed_minute: int  # end of the candle that closed back inside


def five_minute_bars(bars: list[Bar], now_minute: float) -> list[Bar]:
    """Closed five-minute candles, aligned to the clock, from one-minute candles."""
    groups: dict[int, list[Bar]] = {}
    for bar in bars:
        groups.setdefault(bar.minute // BAR_MINUTES * BAR_MINUTES, []).append(bar)
    newest = max(groups, default=0)

    def closed(start: int) -> bool:
        end = start + BAR_MINUTES
        if end > now_minute:
            return False
        # Without its last minute the candle could still change, and so could a mark on it.
        return (
            start < newest
            or groups[start][-1].minute == end - 1
            or now_minute >= end + LATE_MINUTES
        )

    return [
        Bar(
            start,
            group[0].open,
            max(b.high for b in group),
            min(b.low for b in group),
            group[-1].close,
            all(b.complete for b in group),
        )
        for start, group in sorted(groups.items())
        if closed(start)
    ]


def find_fake_moves(bars: list[Bar]) -> list[FakeMove]:
    """Fake breaks of support and resistance, in the order in which they were confirmed."""
    moves: list[FakeMove] = []
    run: list[Bar] = []
    for bar in bars:
        # With missing trades, the true lows and highs are unknown, so start again.
        if run and (not bar.complete or bar.minute != run[-1].minute + BAR_MINUTES):
            moves += _in_run(run)
            run = []
        if bar.complete:
            run.append(bar)
    return moves + _in_run(run)


def _in_run(bars: list[Bar]) -> list[FakeMove]:
    mirrored = [Bar(b.minute, -b.open, -b.low, -b.high, -b.close) for b in bars]
    moves = _below_support(bars, "support") + [
        FakeMove(m.side, -m.level, m.level_minute, -m.extreme, m.extreme_minute, m.confirmed_minute)
        for m in _below_support(mirrored, "resistance")
    ]
    return sorted(moves, key=lambda m: m.confirmed_minute)


def _below_support(bars: list[Bar], side: str) -> list[FakeMove]:
    moves = []
    support: Bar | None = None
    broken_at = None  # index of the first candle below support
    average_range = 0.0
    for i, bar in enumerate(bars):
        if support and broken_at is None and bar.low < support.low:
            recent = bars[max(0, i - RANGE_BARS):i]
            average_range = sum(b.high - b.low for b in recent) / len(recent)
            broken_at = i
        if broken_at is not None:
            lowest = min(bars[broken_at:i + 1], key=lambda b: b.low)
            depth = support.low - lowest.low
            if depth > MAX_DEPTH * average_range:
                support = broken_at = None
            elif bar.close > support.low:
                if depth >= MIN_DEPTH * average_range:
                    moves.append(
                        FakeMove(side, support.low, support.minute, lowest.low, lowest.minute,
                                 bar.minute + BAR_MINUTES)
                    )
                support = broken_at = None
            elif i - broken_at + 1 >= RECOVERY_BARS:
                support = broken_at = None

        # A swing low is known only once the candles after it have closed.
        middle = i - SWING_BARS
        if middle >= SWING_BARS and broken_at is None:
            others = bars[middle - SWING_BARS:middle] + bars[middle + 1:i + 1]
            if all(bars[middle].low < b.low for b in others):
                support = bars[middle]
    return moves
