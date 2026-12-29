from datetime import time

import pandas as pd
import pytest

from odta.strategy.config import load_strategy
from odta.strategy.rules import (
    FLAT,
    LONG,
    SHORT,
    Bar,
    add_indicators,
    entry_signal,
    exit_signal,
    position_size,
    resample,
)

CFG = load_strategy("strategies/nifty_bollinger_breakout.yaml")


def bar(close, open_=100.0, high=None, low=None, at=time(12, 0), exit_ma=100.0):
    high = max(open_, close) if high is None else high
    low = min(open_, close) if low is None else low
    return Bar(at, open_, high, low, close, upper=105.0, lower=95.0, exit_ma=exit_ma)


def test_long_above_upper_band_and_short_below_lower_band():
    assert entry_signal(bar(110), CFG) == LONG
    assert entry_signal(bar(90), CFG) == SHORT
    assert entry_signal(bar(105), CFG) == FLAT  # touching the band is not a close outside it


def test_body_must_exceed_half_the_range_in_the_trade_direction():
    assert entry_signal(bar(110, high=120, low=100), CFG) == FLAT  # exactly half
    assert entry_signal(bar(111, high=120, low=100), CFG) == LONG
    assert entry_signal(bar(110, open_=118), CFG) == FLAT  # red candle above the band
    no_filter = CFG.model_copy(update={"min_body_ratio": 0})
    assert entry_signal(bar(110, open_=118), no_filter) == LONG


@pytest.mark.parametrize(
    "at,side",
    [(time(11, 20), FLAT), (time(11, 25), LONG), (time(13, 25), LONG), (time(13, 30), FLAT)],
)
def test_entries_only_in_the_middle_session(at, side):
    assert entry_signal(bar(110, at=at), CFG) == side


def test_no_entry_until_indicators_are_warm():
    assert entry_signal(bar(110, exit_ma=float("nan")), CFG) == FLAT


def test_exit_on_a_close_across_the_average():
    assert exit_signal(bar(99), LONG) and not exit_signal(bar(101), LONG)
    assert exit_signal(bar(101), SHORT) and not exit_signal(bar(99), SHORT)


def test_stop_distance_loses_the_risk_budget():
    lots, stop = position_size(CFG, lot_size=65, premium=150)
    assert lots == 1
    assert lots * 65 * stop == pytest.approx(2500)


def test_lots_never_exceed_the_cap_and_stop_never_exceeds_premium():
    assert position_size(CFG, 65, premium=2) == (1, 2)
    three = CFG.model_copy(update={"max_lots": 3})
    assert position_size(three, 65, premium=15)[0] == 2


def test_first_candle_holds_the_first_five_minutes():
    index = pd.date_range("2022-01-03 09:16", periods=10, freq="min")
    prices = pd.Series(range(10), index=index, dtype=float)
    bars = resample(pd.DataFrame({c: prices for c in ("open", "high", "low", "close")}), 5)
    assert [t.strftime("%H:%M") for t in bars.index] == ["09:20", "09:25"]
    assert bars.iloc[0].tolist() == [0, 4, 0, 4]


def test_indicators_use_only_past_candles():
    index = pd.date_range("2022-01-03 09:20", periods=60, freq="5min")
    close = pd.Series(range(60), index=index, dtype=float)
    frame = pd.DataFrame({c: close for c in ("open", "high", "low", "close")})
    early = add_indicators(frame.iloc[:55], CFG)
    assert early.iloc[-1].equals(add_indicators(frame, CFG).iloc[54])
