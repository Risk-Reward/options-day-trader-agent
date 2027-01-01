"""The paper plan on the chart, on hand-made five-minute candles."""

import numpy as np

from odta.monitor import pair_plan
from odta.monitor.pair_plan import five_minute_candles, plan

WINDOWS = [(25000.0, 25200.0)]
OLD = [[555 + 5 * (i + 1), 25050, 25055, 25045, 25050] for i in range(75)]  # ranges of 10 points


def today(*bars):
    return np.array([[560 + 5 * i, *bar] for i, bar in enumerate(bars)], dtype=float)


FLAT = (25050, 25055, 25045, 25050)
NEAR = (25010, 25015, 25005, 25010)
DIP = (25010, 25012, 24995, 25006)  # 5 points below 25,000, and a close back above


def run(*bars):
    return plan({"2026-12-31": np.array(OLD, dtype=float), "2027-01-01": today(*bars)},
                "2027-01-01", WINDOWS)


def test_dip_and_recovery_gives_entry_stop_and_target_together():
    result = run(NEAR, DIP)
    (pair,) = result["pairs"]
    assert (pair["side"], pair["minute"], pair["entry"]) == ("CE", 565, 25006)
    assert (pair["stop"], pair["target"]) == (24994, 25055)  # yesterday's high, until 09:40
    assert pair["reason"] is None and result["waiting"] == []


def test_stop_counts_when_one_candle_touches_both():
    (pair,) = run(NEAR, DIP, (25006, 25300, 24990, 25100))["pairs"]
    assert (pair["reason"], pair["exit"], pair["exit_minute"]) == ("stop-loss", 24994, 570)


def test_target_exit():
    pair = run(NEAR, DIP, (25006, 25100, 25001, 25090))["pairs"][0]
    assert pair["reason"] == "target" and pair["exit"] == pair["target"]


def test_open_pair_ends_at_three():
    bars = [NEAR, DIP] + [(25006, 25012, 25002, 25008)] * 70
    pair = run(*bars)["pairs"][0]
    assert (pair["reason"], pair["exit_minute"]) == ("time, 15:00", 900)


def test_deep_break_is_no_entry():
    assert run(NEAR, (25010, 25012, 24980, 25006))["pairs"] == []


def test_waiting_plan_has_every_part():
    result = run(*[FLAT] * 8)
    call = next(w for w in result["waiting"] if w["side"] == "CE")
    put = next(w for w in result["waiting"] if w["side"] == "PE")
    assert call == {"side": "CE", "level": 25000, "near": 24999, "far": 24990, "stop": 24989,
                    "target": 25200}
    assert put == {"side": "PE", "level": 25200, "near": 25201, "far": 25210, "stop": 25211,
                   "target": 25000}


def test_no_plan_without_enough_candles():
    assert plan({"2027-01-01": today(FLAT)}, "2027-01-01", WINDOWS) is None
    old = np.array(OLD, dtype=float)
    assert plan({"2026-12-31": old[40:], "2027-01-01": today(FLAT)}, "2027-01-01", WINDOWS)
    assert plan({"2026-12-31": old[60:], "2027-01-01": today(FLAT)}, "2027-01-01", WINDOWS) is None


def test_missing_candle_today_gives_no_plan():
    days = {"2026-12-31": np.array(OLD, dtype=float), "2027-01-01": today(*[FLAT] * 6)}
    assert plan(days, "2027-01-01", WINDOWS)
    for part in (days["2027-01-01"][1:], np.delete(days["2027-01-01"], 3, axis=0)):
        assert plan(days | {"2027-01-01": part}, "2027-01-01", WINDOWS) is None


def test_minutes_become_closed_candles_only():
    start = 1798775100  # 1 January 2027, 09:15 IST
    rows = [[start + 60 * i, 10 + i, 12 + i, 9 + i, 11 + i] for i in range(9)]
    days = five_minute_candles(rows, 60, start + 9 * 60)
    assert days["2027-01-01"].tolist() == [[560, 10, 16, 9, 15]]
    assert five_minute_candles(rows[:5], 60, start + 300) == {}  # closed this second: too early


def test_costs_are_covered():
    assert 8 < pair_plan.MIN_GAIN < 9
