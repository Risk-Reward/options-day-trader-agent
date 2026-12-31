from datetime import time

import pandas as pd
import pytest

from odta.strategy.config import Filters, load_strategy
from odta.strategy.filters import allowed_directions
from odta.strategy.rules import (
    FLAT,
    LONG,
    SHORT,
    Bar,
    candles,
    entry_signal,
    exit_signal,
    position_size,
    resample,
)

CFG = load_strategy("strategies/nifty_bollinger_breakout.yaml")
ORB = load_strategy("strategies/nifty_opening_range_breakout.yaml")


def bar(close, open_=100.0, high=None, low=None, at=time(12, 0), exit_at=100.0):
    high = max(open_, close) if high is None else high
    low = min(open_, close) if low is None else low
    return Bar(
        at, open_, high, low, close, upper=105.0, lower=95.0, long_exit=exit_at, short_exit=exit_at
    )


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
    assert entry_signal(bar(110, exit_at=float("nan")), CFG) == FLAT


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


def minute_frame(day, closes):
    index = pd.date_range(f"{day} 09:16", periods=len(closes), freq="min")
    close = pd.Series(closes, index=index, dtype=float)
    return pd.DataFrame({c: close for c in ("open", "high", "low", "close")})


@pytest.mark.parametrize("cfg", [CFG, ORB], ids=["bollinger", "opening_range"])
def test_levels_use_only_past_candles(cfg):
    minutes = minute_frame("2022-01-03", [100 + (i * 7) % 13 for i in range(300)])
    early = candles(minutes.iloc[:275], cfg)
    assert early.iloc[-1].equals(candles(minutes, cfg).iloc[54])


def test_opening_range_is_the_first_fifteen_minutes_of_each_day():
    first = [100] * 5 + [110] * 5 + [90] * 5 + [200] * 10
    second = [50] * 15 + [60] * 10
    bars = candles(
        pd.concat([minute_frame("2022-01-03", first), minute_frame("2022-01-04", second)]), ORB
    )
    assert bars.loc["2022-01-03 09:30", "upper":].isna().all()
    late = bars.loc["2022-01-03 09:35"]
    assert (late.upper, late.lower, late.long_exit, late.short_exit) == (110, 90, 90, 110)
    assert bars.loc["2022-01-04 09:35", "upper"] == 50


def daily(vix, advances, declines):
    index = pd.bdate_range("2022-01-03", periods=len(vix))
    return pd.DataFrame({"vix": vix, "advances": advances, "declines": declines}, index=index)


def test_filters_act_on_the_day_after_the_data():
    data = daily([20, 10, 30, 10], [2, 2, 2, 1], [1, 1, 1, 2])
    result = allowed_directions(data, Filters(vix_average_days=2, breadth_direction=True))
    # Only day 2 closed below its 2-day average (with history), so only day 3 may trade.
    assert result["allow_long"].tolist() == [False, False, True, False]
    assert result["allow_short"].tolist() == [False] * 4


def test_weak_breadth_allows_puts_only():
    result = allowed_directions(daily([1, 1], [1, 0], [2, 0]), Filters(breadth_direction=True))
    assert result.iloc[1].tolist() == [False, True]
