"""The zone desk: order block rules, the board and who may open the page."""

import json
import threading
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

import numpy as np
import pandas as pd
import pytest

from odta.monitor.indmoney_chart import read_zones
from odta.zones import desk as desks
from odta.zones import feed, rules, server


def candles(rows, start="2027-01-01 09:15", minutes=15):
    index = pd.date_range(start, periods=len(rows), freq=f"{minutes}min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index, dtype=float)


def flat(n, price=100.0):
    """Candles one point high that stay at one price."""
    return [[price, price + 0.5, price - 0.5, price]] * n


# A swing high at 102, a fall, and then a break above it
RISE = [
    *flat(16), [100, 102, 99.8, 101], [101, 101.5, 100, 100.4], [100.4, 100.6, 99.5, 99.8],
    [99.8, 100, 98.5, 98.8], [98.8, 101, 98.7, 100.8], [100.8, 103.5, 100.7, 103.2],
]
BLOCK = 19  # the last falling candle, 98.5 to 100


def test_an_order_block_is_the_last_opposite_candle_before_a_break():
    found = rules.scan(candles(RISE))
    zone = found.zones[-1]
    assert (zone.side, zone.low, zone.high, zone.at) == (1, 98.5, 100, BLOCK)
    assert zone.known == len(RISE) - 1
    assert zone.state == rules.FRESH
    assert found.trend == 1


def test_a_fall_is_the_mirror_of_a_rise():
    down = [[200 - o, 200 - low, 200 - high, 200 - c] for o, high, low, c in RISE]
    zone = rules.scan(candles(down)).zones[-1]
    assert (zone.side, zone.low, zone.high, zone.entry) == (-1, 100, 101.5, 100)
    assert zone.stop > zone.high


def test_a_zone_is_tested_by_a_return_and_broken_by_a_close_beyond_it():
    back = [*RISE, [103, 103.2, 99.9, 101]]
    zone = rules.scan(candles(back)).zones[-1]
    assert zone.state == rules.TESTED and zone.touched_with_trend
    through = rules.scan(candles([*back, [101, 101, 98, 98.2]])).zones
    assert next(z for z in through if z.at == BLOCK and z.side == 1).state == rules.BROKEN


def test_a_trap_needs_a_close_back_within_three_candles():
    level = [*flat(16), [100, 102, 99.8, 100], *flat(3)]
    fake = rules.scan(candles([*level, [100, 102.6, 100, 101]]))
    assert [(t.side, t.level, t.extreme) for t in fake.traps] == [(-1, 102, 102.6)]
    held = [[101, 102.6, 101, 102.4], [102.4, 102.6, 102.1, 102.3], [102.3, 102.6, 102.1, 102.3]]
    assert not rules.scan(candles([*level, *held, [102, 102, 100, 100]])).traps


def test_nothing_changes_when_later_candles_arrive():
    random = np.random.default_rng(3)
    close = 100 + random.normal(0, 0.4, 400).cumsum()
    opened = np.r_[100, close[:-1]]
    wick = random.random((2, 400)) * 0.3
    frame = candles(np.c_[
        opened, np.maximum(opened, close) + wick[0], np.minimum(opened, close) - wick[1], close])

    def known(found, until):
        return (
            [(z.side, z.at, z.known) for z in found.zones if z.known < until],
            [(t.side, t.at, t.known) for t in found.traps if t.known < until],
        )
    whole = rules.scan(frame)
    assert whole.zones and whole.traps
    for until in (100, 251, 399):
        assert known(rules.scan(frame.iloc[:until]), until) == known(whole, until)


def today(closes, volume=100):
    opened = [closes[0], *closes[:-1]]
    frame = candles([[o, max(o, c), min(o, c), c] for o, c in zip(opened, closes)], minutes=5)
    return frame.assign(volume=float(volume))


def test_strength_ranks_a_clear_move_and_gives_a_choppy_one_nothing():
    rise = rules.strength(today([100, 101, 102, 103, 104, 105, 106]), 100, 4, 0, 1, 700)
    assert (rise["side"], rise["choppy"]) == (1, False)
    assert rise["score"] > 80
    chop = rules.strength(today([100, 101, 99, 101, 99, 101, 99, 100.1]), 100, 4, 0, 1, 700)
    assert (chop["score"], chop["choppy"]) == (0, True)


def test_yahoo_candles_are_cut_to_the_session_and_merged():
    at = pd.DatetimeIndex(
        ["2027-01-01 09:15", "2027-01-01 09:20", "2027-01-01 09:22:31", "2027-01-01 15:30"]
    ).tz_localize("Asia/Kolkata")
    quote = {"open": [1, 2, 5, 9], "high": [2, 3, 5, 9], "low": [1, 2, 5, 9],
             "close": [2, 3, 5, 9], "volume": [10, 10, None, 0]}
    body = {"chart": {"result": [
        {"timestamp": [int(t.timestamp()) for t in at], "indicators": {"quote": [quote]}}]}}
    frame = feed.parse_candles(body, 5)
    assert list(frame.index.strftime("%H:%M")) == ["09:15", "09:20"]
    assert frame.iloc[1].tolist() == [2, 5, 2, 5, 10]
    with pytest.raises(feed.FeedError):
        feed.parse_candles({"chart": {"result": None}}, 5)


def test_open_interest_is_added_over_all_expiries():
    class Future:
        def __init__(self, token):
            self.token = token

    def quote(price, before, oi, change):
        return {"last_price": price, "ohlc": {"close": before}, "oi": oi, "change_oi": change}

    quotes = {"s": quote(101, 100, None, None), "near": quote(102, 100, 900, -100),
              "next": quote(103, 101, 300, 200)}
    found = feed._live(Future("s"), [Future("near"), Future("next")], quotes)
    assert found["price"] == 101
    assert found["future_change"] == pytest.approx(2)
    assert found["oi_change"] == pytest.approx(100 * 100 / 1100)
    assert feed._live(None, [], {}) == {}


class NoLogin:
    def read(self, symbols):
        return {}


@pytest.fixture
def desk(monkeypatch):
    """Two shares and NIFTY, after the close of 1 January 2027."""
    def read(symbol, interval, period):
        random = np.random.default_rng(len(symbol))
        if interval == "1d":
            index = pd.bdate_range(end="2027-01-01", periods=60)
            close = 100 + random.normal(0, 1, 60).cumsum()
        else:
            days = pd.bdate_range(end="2027-01-01", periods=15)
            index = pd.DatetimeIndex(np.concatenate([
                pd.date_range(d + pd.Timedelta("09:15:00"), periods=75, freq="5min") for d in days]))
            close = 100 + random.normal(0, 0.2, len(index)).cumsum()
        opened = np.r_[close[0], close[:-1]]
        return pd.DataFrame({
            "open": opened, "high": np.maximum(opened, close) + 0.1,
            "low": np.minimum(opened, close) - 0.1, "close": close, "volume": 1000.0}, index=index)

    monkeypatch.setattr(feed, "candles", read)
    monkeypatch.setattr(feed, "fno_shares", lambda: {
        s: {"name": s, "sector": "Test", "lot": 10} for s in ("NIFTY", "M&M", "RELIANCE")})
    monkeypatch.setattr(desks, "current_time", lambda: datetime(2027, 1, 1, 18, 0))
    found = desks.Desk(NoLogin())
    found.load()
    return found


def test_the_board_and_a_share_can_be_sent_as_json(desk):
    board = desk.board()
    assert {r["symbol"] for r in board["rows"]} == {"M&M", "RELIANCE"}
    assert board["prices_at"] == "15:30" and not board["open"] and not board["missing"]
    json.dumps(board, allow_nan=False)
    share = desk.share("M&M")
    json.dumps(share, allow_nan=False)
    assert set(share["frames"]) == {"5", "15", "60", "D"}


def test_no_plan_is_an_entry_while_no_rule_has_passed(desk):
    tests = [e for group in desks.EVIDENCE.values() for e in group.values()]
    assert not any(map(desks.takeable, tests))
    assert desks.takeable({"won": 55, "average": 1})
    assert not desks.takeable({"won": 90, "average": -1})
    plans = [p for s in ("NIFTY", "M&M", "RELIANCE") for p in desk.share(s)["plans"]]
    assert plans and {p["action"] for p in plans} == {"SKIP"}


def test_the_chart_gets_the_same_order_blocks(desk, tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path))
    desk.save_marks()
    marks = read_zones(tmp_path / "signals", datetime(2027, 1, 1, 18, 1))
    shown = desk.share("NIFTY")["frames"]["15"]
    assert marks["zones"] and marks["levels"]
    assert {(z["low"], z["high"], z["time"] + 19800) for z in marks["zones"]} <= {
        (z["low"], z["high"], z["time"]) for z in shown["zones"]}
    assert all(z["text"].endswith("| SKIP 34%") for z in marks["zones"])


def test_the_forming_candle_is_not_used():
    frame = candles(flat(4))
    assert len(desks.closed(frame, 15, datetime(2027, 1, 1, 10, 10))) == 3
    assert len(desks.closed(frame, 15, datetime(2027, 1, 1, 10, 15))) == 4


def test_a_share_that_fails_does_not_stop_the_others(desk, monkeypatch):
    def read(symbol, interval, period):
        raise feed.FeedError("no prices")
    monkeypatch.setattr(feed, "candles", read)
    desk.update_candles()
    desk.build()
    assert len(desk.board()["rows"]) == 2
    assert set(desk.board()["missing"]) == {"NIFTY", "M&M", "RELIANCE"}


# --- the server ---

@pytest.fixture
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path))
    return server.Door()


@pytest.fixture
def address(desk, door):
    web = ThreadingHTTPServer(("127.0.0.1", 0), server.handler(desk, door))
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{web.server_port}"
    web.shutdown()
    web.server_close()


def ask(url, data=None, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers)) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, b""


def test_this_computer_needs_no_pin_and_another_name_does(address):
    assert ask(f"{address}/data/board.json")[0] == 200
    # A website that points its own name at this computer, or a phone on the Wi-Fi
    assert ask(f"{address}/data/board.json", Host="evil.example")[0] == 401
    assert ask(f"{address}/", Host="192.168.1.5:8770")[0] == 200


def test_the_pin_opens_the_data(address, door):
    status, headers, _ = ask(f"{address}/login", door.pin.encode())
    assert status == 204
    cookie = headers["Set-Cookie"].split(";")[0]
    status, _, body = ask(f"{address}/data/s/M_M.json", Host="192.168.1.5", Cookie=cookie)
    assert status == 200 and json.loads(body)["row"]["symbol"] == "M&M"


def test_another_device_always_needs_the_cookie(door):
    assert not door.open_to("192.168.1.9", "localhost:8770", "")
    assert not door.open_to("192.168.1.9", "192.168.1.5:8770", "zone_desk=guess")
    assert door.open_to("127.0.0.1", "localhost:8770", "")


def test_five_wrong_pins_close_the_door(door):
    assert [door.try_pin("wrong")[0] for _ in range(6)] == [403] * 5 + [429]
    assert door.try_pin(door.pin) == (429, None)


def test_only_the_page_and_known_shares_are_served(address):
    for path in ("/../server.py", "/%2e%2e/server.py", "/data/s/../board.json", "/data/s/X.json", "/x"):
        assert ask(address + path)[0] == 404
    assert ask(f"{address}/login", b"1" * 100)[0] == 404


def test_a_saved_copy_holds_every_share(desk, tmp_path):
    server.save_copy(desk, tmp_path / "copy")
    data = tmp_path / "copy" / "data"
    board = json.loads((data / "board.json").read_text())
    assert set(board["files"]) == {"NIFTY", "M_M", "RELIANCE"}
    assert "M_M" in json.loads((data / f"shares-{board['files']['M_M']}.json").read_text())
    assert (tmp_path / "copy" / "index.html").exists()
