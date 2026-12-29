"""Bollinger breakout rules. Pure functions of closed candles, with no LLM and no I/O."""

import math
from datetime import time
from typing import NamedTuple

import pandas as pd

from odta.strategy.config import StrategyConfig

LONG = 1
SHORT = -1
FLAT = 0


class Bar(NamedTuple):
    """One closed candle with its indicators."""

    close_time: time
    open: float
    high: float
    low: float
    close: float
    upper: float
    lower: float
    exit_ma: float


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


def add_indicators(bars: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Add the bands and the exit average. They run across days, as on a chart."""
    close = bars["close"]
    middle = close.rolling(cfg.band_period).mean()
    width = cfg.band_std * close.rolling(cfg.band_period).std(ddof=0)
    return bars.assign(
        upper=middle + width,
        lower=middle - width,
        exit_ma=close.rolling(cfg.exit_ma_period).mean(),
    )


def entry_signal(bar: Bar, cfg: StrategyConfig) -> int:
    """LONG on a close above the upper band, SHORT below the lower band, else FLAT."""
    if math.isnan(bar.exit_ma) or not cfg.entry_start < bar.close_time <= cfg.entry_end:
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
    """True when the candle closes on the wrong side of the exit average."""
    return side * (bar.close - bar.exit_ma) < 0


def position_size(cfg: StrategyConfig, lot_size: int, premium: float) -> tuple[int, float]:
    """Return (lots, stop distance in premium points).

    One lot is the smallest trade, so the stop is the distance that loses
    risk_per_trade on the lots bought. A long option cannot lose more than its premium,
    so a cheap option allows more lots, up to max_lots.
    """
    lots = min(cfg.max_lots, max(1, int(cfg.risk_per_trade // (premium * lot_size))))
    return lots, min(premium, cfg.risk_per_trade / (lots * lot_size))
