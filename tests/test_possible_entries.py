"""Possible entries and the confidence written on them."""

import numpy as np
import pandas as pd
import pytest

from odta.monitor import confidence, possible_entries
from odta.monitor.confidence import Confidence
from odta.strategy import nifty_setups as rules

DAYS = ("2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01")


def frame(day, closes):
    index = pd.Timestamp(day) + pd.to_timedelta(
        [rules.OPEN + 5 * (i + 1) for i in range(len(closes))], unit="min")
    opens = np.r_[closes[0], closes[:-1]]
    return pd.DataFrame({"open": opens, "high": np.maximum(opens, closes) + 4,
                         "low": np.minimum(opens, closes) - 4, "close": closes}, index=index)


@pytest.fixture
def market():
    rng = np.random.default_rng(3)
    sizes = (75, 75, 75, 20)
    walks = [25000 + np.cumsum(rng.normal(0, 6, n)) for n in sizes]
    return [frame(day, walk) for day, walk in zip(DAYS, walks)]


def test_no_rule_reaches_the_limit_and_the_numbers_match_the_tests():
    assert not any(c.takeable for c in confidence.TESTED.values())
    for rule, tested in rules.EVIDENCE.items():
        mine = confidence.TESTED[rule]
        assert (mine.trades, mine.average, mine.low, mine.high) == tuple(
            tested[k] for k in ("trades", "average", "low", "high"))


@pytest.mark.parametrize("won, average, takeable", [(54, 500, False), (55, 500, True), (80, -5, False)])
def test_takeable_needs_55_percent_and_a_profit(won, average, takeable):
    assert Confidence("X", won, 100, average, 0, 0).takeable is takeable


def test_unknown_rule_is_not_tested():
    assert confidence.of("new_rule").tag == "SKIP, not tested"


def test_stack_level_is_where_the_agents_rule_starts_to_agree(market):
    five, yesterday = pd.concat(market), market[2]
    lines = possible_entries.stack(five, yesterday, set())
    entries = {x["side"]: x["price"] for x in lines if x["role"] == "entry"}
    assert entries
    high, low = yesterday["high"].max(), yesterday["low"].min()
    pivot = (high + low + yesterday["close"].iloc[-1]) / 3
    pivots = (2 * pivot - low, 2 * pivot - high)
    for side, price in entries.items():
        sign = 1 if side == "CE" else -1
        agrees = [possible_entries._stack_agrees(possible_entries._with(five, price + sign * d), side, pivots)
                  for d in (-1, 1)]
        assert agrees == [False, True]
    assert all(x["text"].startswith("SKIP 45%") for x in possible_entries._labels(lines))
    assert possible_entries.stack(five, yesterday, {"CE", "PE"}) == []
    assert possible_entries.stack(five.tail(100), yesterday, set()) == []


def test_pivot_matches_the_agents_rule(market):
    yesterday = market[2]
    low = yesterday["low"].min()
    today = frame(DAYS[3], np.array([low + 9, low - 3, low + 2, low + 6, low + 9, low + 12]))
    entry, stop, target = possible_entries.pivot(today, yesterday, set())
    minutes = pd.concat([today] * 5).sort_index()  # the rule counts minutes
    minutes.index = today.index[0] - pd.Timedelta(minutes=4) + pd.to_timedelta(range(30), unit="min")
    trigger, text = rules.sneaky_pivot(minutes, yesterday["high"].max(), low, rules.OPEN + 30)
    assert trigger is None and text == f"CE signal if the index trades above {entry['price']:.2f}"
    assert stop["price"] < entry["price"] < target["price"]
    assert possible_entries.pivot(today, yesterday, {"CE"}) == []


def test_overview_counts_entries_above_the_limit(market, monkeypatch):
    days = {d: np.column_stack([rules.minute_of(f.index), f.to_numpy()]).astype(float)
            for d, f in zip(DAYS, market)}
    windows = [(24000.0, 26000.0)]
    assert "No possible entry is at 55% or above" in possible_entries.overview(days, DAYS[3], windows, [])["note"]
    monkeypatch.setitem(confidence.TESTED, rules.STACK, Confidence("STACK", 80, 99, 10, 1, 20))
    result = possible_entries.overview(days, DAYS[3], windows, [])
    assert "possible entry at 55% or above" in result["note"]
    assert any(x["takeable"] and x["text"].startswith("TAKEABLE 80%") for x in result["lines"])
    assert possible_entries.overview({DAYS[3]: days[DAYS[3]]}, DAYS[3], windows, []) is None


def test_labels_are_short_and_join_both_directions():
    lines = [possible_entries._line(confidence.PLAN, "CE", 25000, "entry", "dip to 1-2"),
             possible_entries._line(confidence.PLAN, "PE", 25000, "target")]
    (label,) = possible_entries._labels(lines)
    assert label["text"] == "SKIP 29%, avg Rs -174 | PLAN CE entry + PE target"
    assert label["side"] == "both"
    assert possible_entries._conditions(lines) == "PLAN CE: dip to 1-2"
