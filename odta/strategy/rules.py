"""Breakout rules. Pure functions of closed candles, with no LLM and no I/O."""

import math
from datetime import time
from typing import NamedTuple

import pandas as pd

from odta.strategy.config import BollingerLevels, OpeningRangeLevels, StrategyConfig

LONG = 1
SHORT = -1
FLAT = 0


class Bar(NamedTuple):
    """One closed candle with the levels that apply to it."""

    close_time: time
    open: float
    high: float
    low: float
    close: float
    upper: float  # a close above this opens a long
    lower: float  # a close below this opens a short
    long_exit: float  # a close below this ends a long
    short_exit: float  # a close above this ends a short


def resample(minutes: pd.DataFrame, bar_minutes: int) -> pd.DataFrame:
    """Build candles from 1-minute rows indexed by the time each minute ENDED.

    The first minute of the session is stamped 09:16, so the first 5-minute candle
    holds 09:16 to 09:20 and is stamped 09:20.
    """
    return (
        minutes.resample(f"{bar_minutes}min", closed="right", label="right")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
        .dropna()
    )


def candles(minutes: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Candles with their levels: the columns of Bar after close_time."""
    bars = resample(minutes, cfg.bar_minutes)
    if isinstance(cfg.levels, BollingerLevels):
        return _bollinger(bars, cfg.levels)
    return _opening_range(bars, minutes, cfg.levels)


def _bollinger(bars: pd.DataFrame, levels: BollingerLevels) -> pd.DataFrame:
    """The bands and the average run across days, as on a chart."""
    close = bars["close"]
    middle = close.rolling(levels.band_period).mean()
    width = levels.band_std * close.rolling(levels.band_period).std(ddof=0)
    average = close.rolling(levels.exit_ma_period).mean()
    return bars.assign(
        upper=middle + width, lower=middle - width, long_exit=average, short_exit=average
    )


def _opening_range(
    bars: pd.DataFrame, minutes: pd.DataFrame, levels: OpeningRangeLevels
) -> pd.DataFrame:
    """Candles up to range_end have no levels, because the range is not complete yet."""
    opening = minutes[minutes.index.time <= levels.range_end]
    by_day = opening.groupby(opening.index.normalize())
    days = bars.index.normalize()
    ready = bars.index.time > levels.range_end
    high = pd.Series(days.map(by_day["high"].max()), index=bars.index).where(ready)
    low = pd.Series(days.map(by_day["low"].min()), index=bars.index).where(ready)
    return bars.assign(upper=high, lower=low, long_exit=low, short_exit=high)


def entry_signal(bar: Bar, cfg: StrategyConfig) -> int:
    """LONG on a close above the upper level, SHORT below the lower level, else FLAT."""
    if math.isnan(bar.long_exit) or not cfg.entry_start < bar.close_time <= cfg.entry_end:
        return FLAT
    if bar.close > bar.upper:
        side = LONG
    elif bar.close < bar.lower:
        side = SHORT
    else:
        return FLAT
    if cfg.min_body_ratio:
        body = side * (bar.close - bar.open)  # negative when the candle points the wrong way
        if body <= cfg.min_body_ratio * (bar.high - bar.low):
            return FLAT
    return side


def exit_signal(bar: Bar, side: int) -> bool:
    """True when the candle closes on the wrong side of the exit level."""
    return bar.close < bar.long_exit if side == LONG else bar.close > bar.short_exit


def position_size(cfg: StrategyConfig, lot_size: int, premium: float) -> tuple[int, float]:
    """Return (lots, stop distance in premium points).

    One lot is the smallest trade, so the stop is the distance that loses
    risk_per_trade on the lots bought. A long option cannot lose more than its premium,
    so a cheap option allows more lots, up to max_lots.
    """
    lots = min(cfg.max_lots, max(1, int(cfg.risk_per_trade // (premium * lot_size))))
    return lots, min(premium, cfg.risk_per_trade / (lots * lot_size))
