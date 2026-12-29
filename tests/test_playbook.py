from datetime import date

import numpy as np
import pandas as pd
import pytest

from odta.backtest.multileg import STRUCTURES, Chain, holding_windows, pick_strikes, simulate
from odta.backtest.options import Costs, option_price
from odta.backtest.regime import HIGH_IV_RANGE, LOW_IV_RANGE, TREND, classify_regimes

FREE = Costs(
    brokerage_per_order=0, stt_sell=0, exchange=0, sebi=0, stamp_buy=0, gst=0, slippage_points=0
)
BY_NAME = {s.name: s for s in STRUCTURES}
WEEK = 7 / 365


def market(spot_path, start="2022-01-04 09:30"):
    """A spot path and two chains whose prices are Black-Scholes at 15% volatility."""
    index = pd.date_range(start, periods=len(spot_path), freq="min")
    spot = pd.Series(np.asarray(spot_path, dtype=float), index=index)

    def chain(years):
        return Chain(
            {
                (k, kind): pd.Series(
                    [option_price(s, k, years, 0.15, kind == "CE") for s in spot], index=index
                )
                for k in range(22500, 25550, 50)
                for kind in ("CE", "PE")
            },
            spot,
        )

    return spot, chain(WEEK), chain(2 * WEEK)


def trade(name, spot_path, direction=1, costs=FREE, max_loss=None):
    spot, near, later = market(spot_path)
    return simulate(BY_NAME[name], near, later, spot, direction, costs, 65, max_loss)


def test_fly_strikes_sit_one_straddle_from_the_money():
    legs = pick_strikes(BY_NAME["weekly_fly"], 24010, 210, 1)
    assert [leg[:3] for leg in legs] == [
        (24000, "CE", -1),
        (24000, "PE", -1),
        (24200, "CE", 1),
        (23800, "PE", 1),
    ]


def test_condor_wings_stay_outside_the_short_strikes_when_premium_is_tiny():
    legs = pick_strikes(BY_NAME["weekly_condor"], 24000, 20, 1)
    assert [leg[0] for leg in legs] == [24000, 24000, 24050, 23950]


def test_debit_spread_uses_puts_after_a_fall():
    legs = pick_strikes(BY_NAME["weekly_debit_spread"], 24000, 200, -1)
    assert [leg[:3] for leg in legs] == [(24000, "PE", 1), (23800, "PE", -1)]


def test_long_and_short_volatility_gain_on_opposite_moves():
    jump = [24000, 24000, 24600]
    assert trade("weekly_straddle", jump)["net"] > 0
    assert trade("weekly_fly", jump)["net"] < 0
    assert trade("weekly_calendar", jump)["net"] < 0


def test_debit_spread_follows_its_direction():
    fall = [24000, 24000, 23700]
    assert trade("weekly_debit_spread", fall, direction=-1)["net"] > 0
    assert trade("weekly_debit_spread", fall, direction=1)["net"] < 0


def test_fly_loss_is_limited_to_wing_width_less_credit():
    result = trade("weekly_fly", [24000, 24000, 25400])
    wing = round(result["straddle"] / 50) * 50
    assert result["net"] >= -(wing + result["premium"]) * 65 - 1e-6


def test_costs_are_charged_on_every_leg():
    flat = [24000] * 3
    charges = Costs()
    result = trade("weekly_fly", flat, costs=charges)
    slippage = 4 * 2 * 0.5 * 65
    brokerage = 4 * 2 * 20 * 1.18
    assert trade("weekly_fly", flat)["net"] == pytest.approx(0)
    assert -slippage - brokerage - 200 < result["net"] < -slippage - brokerage


def test_stop_fills_one_minute_after_the_loss_limit():
    path = [24000, 24000, 24300, 24400, 24000, 24000]
    result = trade("intraday_fly", path, max_loss=1000)
    assert result["reason"] == "stop"
    assert result["exit"] == pd.Timestamp("2022-01-04 09:33")


def test_an_option_that_stops_trading_is_valued_at_intrinsic():
    spot, near, later = market([24000] * 12)
    near._series[(24000, "CE")] = near._series[(24000, "CE")].iloc[:2]
    result = simulate(BY_NAME["weekly_straddle"], near, later, spot, 1, FREE, 65, None)
    call = option_price(24000, 24000, WEEK, 0.15, True)
    assert result["estimated_exit"]
    assert result["net"] == pytest.approx((0.05 - call) * 65)  # sold at the minimum price


def test_trade_without_an_entry_price_is_dropped():
    spot, near, later = market([24000] * 3)
    straddle = sum(option_price(24000, 24000, WEEK, 0.15, c) for c in (True, False))
    del near._series[(24000 + round(straddle / 50) * 50, "CE")]
    result = simulate(BY_NAME["weekly_fly"], near, later, spot, 1, FREE, 65, None)
    assert result == "no entry price"


def history(closes, vix):
    days = pd.bdate_range("2022-01-03", periods=len(closes)).date
    return classify_regimes(pd.Series(closes, index=days), pd.Series(vix, index=days, dtype=float))


def test_regimes_and_direction():
    n = 300
    choppy = 24000 + 100.0 * (np.arange(n) % 2)
    assert history(choppy, np.arange(n))["regime"].iloc[-1] == HIGH_IV_RANGE
    assert history(choppy, -np.arange(n))["regime"].iloc[-1] == LOW_IV_RANGE
    falling = choppy - np.maximum(np.arange(n) - 280, 0) * 150.0
    last = history(falling, np.arange(n)).iloc[-1]
    assert (last["regime"], last["direction"]) == (TREND, -1)


def test_regime_ignores_its_own_day():
    n = 300
    closes = 24000 + 100.0 * (np.arange(n) % 2)
    vix = np.arange(n, dtype=float)
    before = history(closes, vix)
    closes[-1], vix[-1] = 10000, -99
    pd.testing.assert_frame_equal(history(closes, vix), before)


def test_weekly_trade_needs_a_full_week_of_days():
    days = [d.date() for d in pd.bdate_range("2022-01-03", "2022-01-20")]
    previous, expiry = date(2022, 1, 6), date(2022, 1, 13)
    windows = holding_windows(days, previous, expiry)
    assert windows["weekly"]
    assert (windows["days"][0], len(windows["days"])) == (date(2022, 1, 7), 5)
    assert holding_windows(days, None, expiry)["weekly"] is False
    assert holding_windows(days, date(2021, 12, 30), date(2022, 1, 20))["weekly"] is False
