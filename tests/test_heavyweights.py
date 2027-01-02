"""The groups of the 7 heaviest Nifty stocks."""

import pytest

from odta.strategy.heavyweights import INDEX, WEIGHTS, group, table, view


def reading(price=1.0, oi=10, calls=0, puts=0) -> dict:
    return {"future_change_percent": price, "future_oi_change": oi, "call_oi_change": calls,
            "put_oi_change": puts}


@pytest.mark.parametrize(("row", "build_up", "side"), [
    (reading(1, 10), "long build-up", "CALL"),
    (reading(1, -10), "short covering", "NEUTRAL"),
    (reading(1, -10, calls=1, puts=9), "short covering", "CALL"),
    (reading(-1, 10), "short build-up", "PUT"),
    (reading(-1, 10, calls=1, puts=9), "short build-up", "NEUTRAL"),
    (reading(-1, -10, calls=9, puts=1), "long unwinding", "PUT"),
    (reading(0, 10), None, "NEUTRAL"),
    ({"problem": "no option open interest"}, None, None),
])
def test_groups(row, build_up, side):
    found = group(row)
    assert (found["build_up"], found["group"]) == (build_up, side)


def test_the_average_is_weighted_and_stands_next_to_nifty():
    rows = {name: reading(-1) for name in WEIGHTS} | {"LT": reading(1, -10), INDEX: reading(1)}
    found = view(rows)
    assert found["average"] == round(-(44.60 - 4.19) / 44.60, 2)
    assert (found["group"], found["nifty"]["group"], found["agree"]) == ("PUT", "CALL", False)
    assert "they differ" in found["summary"] and "NEUTRAL: LT" in found["summary"]
    assert "HDFCBANK" in table(found) and "cover all expiries" in table(found)


def test_no_average_without_all_seven():
    found = view({name: reading() for name in WEIGHTS if name != "SBIN"})
    assert (found["average"], found["group"], found["agree"]) == (None, None, None)
    assert "SBIN" in found["summary"] and table(found)
