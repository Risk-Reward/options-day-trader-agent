"""The option chain check."""

import pytest

from odta.strategy import option_chain
from tests.test_nifty_signals import chain_rows


def votes(spot=23900, **chain):
    return option_chain.read(chain_rows(**chain), spot)["votes"]


def test_walls_and_pcr():
    reading = option_chain.read(chain_rows(puts=1300, calls=1000), 23810)
    assert (reading["put_wall"], reading["call_wall"]) == (23800, 24000)
    assert reading["votes"] == {"pcr": 1, "oi_change": 0, "walls": 1, "premium": 0}
    assert option_chain.verdict(reading, "CE") == "for"
    assert option_chain.verdict(reading, "PE") == "against"
    assert votes(23990, puts=700) == {"pcr": -1, "oi_change": 0, "walls": -1, "premium": 0}
    assert votes() == dict.fromkeys(("pcr", "oi_change", "walls", "premium"), 0)


@pytest.mark.parametrize("chain, oi_change, premium", [
    ({"put_change": 50, "before": 120.0}, 1, 1),  # puts written
    ({"put_change": 50, "before": 80.0}, 1, -1),  # puts bought
    ({"call_change": 50, "before": 120.0}, -1, -1),  # calls written
    ({"call_change": 50, "before": 80.0}, -1, 1),  # calls bought
    ({"call_change": -50, "before": 80.0}, 1, 0),  # calls closed: nothing new to read
    ({"call_change": 50, "put_change": 50, "before": 80.0}, 0, 0),
])
def test_open_interest_with_premium(chain, oi_change, premium):
    found = votes(**chain)
    assert (found["oi_change"], found["premium"]) == (oi_change, premium)


def test_the_two_ratios_are_labelled_and_the_whole_expiry_has_no_vote():
    whole = {"pcr": 0.5, "largest_put_strike": 23000, "largest_call_strike": 25500}
    plain, found = (option_chain.view(chain_rows(), 23900, w) for w in (None, whole))
    assert "Whole expiry: PCR 0.50, largest put OI 23,000, largest call OI 25,500." in found["summary"]
    assert "Nearest 21 strikes: PCR 1.00" in found["summary"]
    assert "Whole" not in plain["summary"]
    assert (plain["CE"], plain["reading"]) == (found["CE"], found["reading"])


def test_missing_data():
    rows = chain_rows(put_change=50, before=120.0)
    assert option_chain.read(rows[:10], 23500) is None  # too few contracts
    assert option_chain.view([], 23900)["CE"] == "unknown"
    for row in rows:
        row["change_oi"] = row["previous_close"] = None
    assert option_chain.read(rows, 23900)["votes"]["oi_change"] == 0
    rows[0] = {k: rows[0][k] for k in ("strike", "option_type")} | {"ltp": None}
    assert option_chain.read(rows, 23900)


@pytest.mark.parametrize("before, change, name, call_points, put_points", [
    (80.0, 50, "long build-up", "up", "down"),
    (120.0, 50, "short build-up", "down", "up"),
    (80.0, -50, "short covering", "up", "down"),
    (120.0, -50, "long unwinding", "down", "up"),
])
def test_build_up(before, change, name, call_points, put_points):
    rows = chain_rows(before=before, put_change=change, call_change=change)
    found = option_chain.view(rows, 23900)
    calls, puts = found["open_interest"]["calls"], found["open_interest"]["puts"]
    assert (calls["build_up"], calls["points"]) == (name, call_points)
    assert (puts["build_up"], puts["points"]) == (name, put_points)
    assert (calls["largest"][0]["strike"], puts["largest"][0]["strike"]) == (24000, 23800)
    assert name in found["summary"]


def test_no_build_up_without_a_change():
    found = option_chain.open_interest(chain_rows(), 23900)
    assert (found["calls"]["build_up"], found["calls"]["points"]) == (None, None)
