"""The Paytm Money connection, against a local fake of its API."""

import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from odta.agents import root_agent as root_module
from odta.broker.paytm import api, candles, login, server
from odta.broker.paytm import session as paytm_session
from odta.broker.paytm.candles import CandleStore, PriceFeed, Tick, parse_packets
from odta.broker.paytm.instruments import SecurityMaster, _parse_expiry
from odta.broker.paytm.session import LoginRequired, PaytmError, Session
from odta.constants import IST, StateKeys
from odta.models.config import AppConfig
from odta.monitor import trade_chart
from odta.risk.instruments import lot_size_of, underlying_of
from odta.risk.position_book import BrokerError, PositionBook
from tests.paytm_fake import (
    EXPIRY,
    LATER,
    FakePaytm,
    index_packet,
    master_csv,
    quote_packet,
    symbol,
)
from tests.test_session_flow import Day
from tests.trading_helpers import order


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def paytm(home, monkeypatch):
    """A running fake, with today's login saved."""
    fake = FakePaytm()
    monkeypatch.setattr(api, "HOST", fake.http_url)
    monkeypatch.setattr(candles.PriceFeed.__init__, "__defaults__", (fake.ws_url,))
    monkeypatch.setenv("MAX_ORDER_QUANTITY", "500")
    paytm_session.save(Session("read-token", "feed-token"))
    yield fake
    fake.close()


def use_broker(steps):
    async def run():
        broker = server.PaytmBroker()
        try:
            return await steps(broker)
        finally:
            await broker.close()

    return asyncio.run(run())


# --- login ---------------------------------------------------------------------------

def test_login_keeps_only_the_tokens_that_cannot_place_orders(paytm, home):
    session = api.exchange_token("key", "secret", "good")
    paytm_session.save(session)
    saved = (home / "paytm_session.json").read_text()
    assert paytm_session.load() == Session("read-token", "feed-token")
    assert "order-token" not in saved and "secret" not in saved


def test_yesterdays_login_is_refused(home):
    paytm_session.save(Session("r", "f"))
    path = home / "paytm_session.json"
    data = json.loads(path.read_text())
    data["date"] = (datetime.now(IST).date() - timedelta(days=1)).isoformat()
    path.write_text(json.dumps(data))
    with pytest.raises(LoginRequired, match="earlier day"):
        paytm_session.load()


def test_request_token_is_read_from_the_pasted_address():
    read = login.request_token_from
    assert read("https://localhost/?success=true&requestToken=abc&state=s1\n", "s1") == "abc"
    assert read("https://localhost/?request_token=abc", "s1") == "abc"
    with pytest.raises(PaytmError, match="another login"):
        read("https://localhost/?requestToken=abc&state=other", "s1")
    with pytest.raises(PaytmError, match="no request token"):
        read("https://localhost/", "s1")


def test_check_covers_every_part_of_the_connection(paytm, capsys):
    assert asyncio.run(login.check())
    output = capsys.readouterr().out
    assert "2 stocks with options, 1 indices" in output
    assert "RELIANCE: 1501.0" in output
    assert "Live feed: prices for 3 of 3 instruments" in output


def test_a_refused_login_says_what_to_do(paytm):
    paytm.read_token = "changed"
    with pytest.raises(LoginRequired, match="python -m odta.broker.paytm.login"):
        use_broker(lambda b: b.ltp("NSE", "RELIANCE-EQ", "2885"))


# --- instruments ---------------------------------------------------------------------

def test_option_symbols_are_understood_by_the_risk_checks(trading_db):
    master = SecurityMaster(master_csv())
    for name in (symbol(), symbol("1502.5", "PE")):
        assert name in master.by_symbol
        assert underlying_of(name) == "RELIANCE"
        assert lot_size_of(name) == 500


def test_master_leaves_out_expired_contracts_and_other_series():
    master = SecurityMaster(master_csv())
    assert {o.expiry for o in master.options("reliance")} == {EXPIRY, LATER}
    assert master.find("RELIANCE").security_id == "2885"
    assert master.find("BAJAJ-AUTO").token == "16669"
    assert len(master.options("BAJAJ-AUTO")) == 4


def test_index_and_share_with_the_same_number_stay_apart(paytm):
    async def steps(broker):
        return (await broker.ltp("NSE", "NIFTY 50", "I13"), await broker.ltp("NSE", "ABB-EQ", "13"))

    index, share = use_broker(steps)
    assert (index["ltp"], share["ltp"]) == (24000, 5000)


@pytest.mark.parametrize("text", ["2027-01-05", "05-01-2027", "05-Jan-2027", "05/01/2027"])
def test_expiry_formats(text):
    assert _parse_expiry(text).isoformat() == "2027-01-05"


def test_an_unreadable_instrument_list_is_refused():
    with pytest.raises(PaytmError):
        SecurityMaster("<html>maintenance</html>")
    with pytest.raises(PaytmError, match="expiry date format"):
        SecurityMaster(master_csv().replace(EXPIRY.isoformat(), "soon"))


# --- prices, option chain and orders ---------------------------------------------------

def test_a_token_of_another_contract_is_refused(paytm):
    with pytest.raises(PaytmError, match="symboltoken for"):
        use_broker(lambda b: b.ltp("NFO", symbol(), "2885"))


def test_search_returns_contracts_near_the_share_price(paytm):
    found = use_broker(lambda b: b.search("NFO", "RELIANCE"))
    assert len(found) == 2 * 2 * 21  # expiries, calls and puts, strikes
    assert found[0].keys() >= {"exchange", "tradingsymbol", "symboltoken", "lot_size"}
    exact = use_broker(lambda b: b.search("NFO", symbol("1400")))
    assert [f["tradingsymbol"] for f in exact] == [symbol("1400")]


def test_option_chain_has_greeks(paytm):
    paytm.option_price = 40.0
    chain = use_broker(lambda b: b.chain("RELIANCE", "", 2))
    assert chain["spot"] == 1501
    assert len(chain["contracts"]) == 10
    call = next(c for c in chain["contracts"] if c["tradingsymbol"] == symbol())
    assert (call["bid"], call["ask"], call["oi"]) == (39.5, 40.5, 1000)
    assert 0.4 < call["delta"] < 0.7


def test_scipy_is_loaded_before_the_server_reads_its_input():
    """On Windows, loading it later hangs."""
    code = "import sys, odta.broker.indmoney.server; assert 'scipy.stats' in sys.modules"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def simulate(**changes):
    return use_broker(
        lambda b: b.simulate_order(order(symbol(), symboltoken="", **changes))
    )


def test_orders_are_simulated_and_checked(paytm):
    assert simulate()["status"] == "dry_run"
    with pytest.raises(PaytmError, match="not a multiple"):
        simulate(quantity=250)
    with pytest.raises(PaytmError, match="not between"):
        simulate(quantity=1000)
    assert simulate(side="SELL", quantity=250)["status"] == "dry_run"
    assert all("order" not in path for _, path in paytm.requests)


def test_live_mode_is_refused():
    with pytest.raises(ValueError, match="paper mode only"):
        AppConfig(llm={"model": "x"}, broker={"name": "paytm_money"}, mode="live")


# --- candles -------------------------------------------------------------------------

T = "2885"


def at(hour, minute, second=0):
    return IST.localize(datetime(2026, 2, 12, hour, minute, second))


@pytest.fixture
def store(tmp_path):
    store = CandleStore(tmp_path / "candles.sqlite")
    yield store
    store.close()


def five_minutes(store, now, token=T):
    return store.candles(token, 5, at(9, 15), at(15, 30), now)


def test_packets_are_read():
    message = quote_packet(2885, 1500.55, 700, 9, 1510, 1490)
    message += index_packet(13, 24000, 24100, 23900)
    assert parse_packets(message) == [
        Tick("2885", 1500.55, 1510, 1490, 700, 9),
        Tick("I13", 24000, 24100, 23900),
    ]
    assert parse_packets(message[:80]) == [Tick("2885", 1500.55, 1510, 1490, 700, 9)]
    assert parse_packets(b"\x01\x02") == []


def test_five_minute_candles(store):
    store.on_tick(Tick(T, 99, 0, 0, 100, 1), at(9, 10))  # before the open: a baseline
    store.on_tick(Tick(T, 100, 100, 100, 150, 2), at(9, 15, 1))
    store.on_tick(Tick(T, 102, 105, 100, 250, 3), at(9, 17))  # 105 traded between packets
    store.on_tick(Tick(T, 102, 105, 100, 250, 3), at(9, 18))  # no new trade
    store.on_tick(Tick(T, 98, 105, 98, 300, 4), at(9, 20, 5))
    result = five_minutes(store, at(9, 21))
    assert result["data"] == [
        ["2026-02-12T09:15:00+05:30", 100, 105, 100, 102, 150],
        ["2026-02-12T09:20:00+05:30", 98, 98, 98, 98, 50],
    ]
    assert result["forming_candle"] == "2026-02-12T09:20:00+05:30"
    assert result["incomplete_candles"] == []


def test_first_packet_is_not_a_trade(store):
    """It repeats the last trade, which can be hours old for an option."""
    store.on_tick(Tick(T, 100, 120, 80, 5000, 1), at(11, 0))
    assert five_minutes(store, at(11, 1))["data"] == []


def test_candles_with_a_gap_are_reported(store):
    store.on_tick(Tick(T, 100, 100, 100, 10, 1), at(9, 14))
    store.on_tick(Tick(T, 101, 101, 100, 20, 2), at(9, 16))
    store.disconnected(at(9, 22))
    store.on_tick(Tick(T, 120, 120, 100, 900, 3), at(9, 24))  # after the reconnect
    store.on_tick(Tick(T, 121, 121, 100, 910, 4), at(9, 24, 30))
    store.on_tick(Tick(T, 122, 122, 100, 920, 5), at(9, 26))
    result = five_minutes(store, at(9, 31))
    assert [row[5] for row in result["data"]] == [10, 10, 10]
    assert result["incomplete_candles"] == ["2026-02-12T09:20:00+05:30"]


def test_earlier_candles_survive_a_restart(tmp_path):
    path = tmp_path / "candles.sqlite"
    first = CandleStore(path)
    first.on_tick(Tick(T, 100, 100, 100, 10, 1), at(9, 14))
    first.on_tick(Tick(T, 101, 101, 100, 20, 2), at(9, 16))
    first.disconnected(at(9, 16, 10))
    first.close()
    second = CandleStore(path)
    second.on_tick(Tick(T, 101, 101, 100, 20, 2), at(9, 16, 20))
    second.on_tick(Tick(T, 103, 103, 100, 25, 3), at(9, 16, 30))
    result = five_minutes(second, at(9, 17))
    second.close()
    assert result["data"] == [["2026-02-12T09:15:00+05:30", 101, 103, 101, 103, 15]]
    assert result["incomplete_candles"]


def test_day_volume_reset_overnight_adds_nothing(store):
    store.on_tick(Tick("I13", 100, 100, 100), at(15, 29))
    store.on_tick(Tick(T, 100, 100, 100, 9000, 1), at(15, 29))
    store.on_tick(Tick(T, 101, 101, 101, 5, 2), at(15, 29, 30))
    assert five_minutes(store, at(15, 31))["data"][0][5] == 0


def test_feed_reconnects_and_subscribes_again(paytm, store):
    master = SecurityMaster(master_csv())

    async def run():
        feed = PriceFeed(store, "feed-token")
        await feed.record(master.watched())
        task = asyncio.create_task(feed.run())

        async def until(condition):
            for _ in range(100):
                if condition():
                    return
                await asyncio.sleep(0.05)
            raise AssertionError("timed out")

        await until(lambda: store.instruments_seen() == 3)
        await asyncio.to_thread(paytm.sockets[0].close)
        await until(lambda: len(paytm.sockets) == 2 and store.instruments_seen() == 3)
        await feed.record([master.find(symbol())])
        await until(lambda: store.instruments_seen() == 4)
        assert feed.problem is None
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert len(paytm.subscribed) == 7
    assert paytm.feed_paths[0].endswith("x_jwt_token=feed-token")


def test_candle_tool_explains_missing_history(paytm):
    day = datetime.now(IST).strftime("%Y-%m-%d")
    result = use_broker(lambda b: b.candles("2885", "FIVE_MINUTE", f"{day} 09:15", f"{day} 15:30"))
    assert result["data"] == []
    assert any("no candle history" in n for n in result["notes"])
    with pytest.raises(PaytmError, match="daily_ohlcv"):
        use_broker(lambda b: b.candles("2885", "ONE_DAY", f"{day} 09:15", f"{day} 15:30"))


# --- through the agent ----------------------------------------------------------------

@pytest.fixture
def paytm_agent(paytm, monkeypatch):
    """The real server process, sent to the fake."""
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent / "fake_paytm"))
    monkeypatch.setenv("FAKE_PAYTM_HTTP", paytm.http_url)
    monkeypatch.setenv("FAKE_PAYTM_WS", paytm.ws_url)
    return AppConfig(
        llm={"model": "unused"}, database={"path": "unused"}, broker={"name": "paytm_money"}
    )


def test_paper_day_through_the_agent(
    paytm_agent, paytm, trading_db, tmp_path, monkeypatch, set_clock
):
    clock = set_clock(8, 50)
    seen_before_open = []

    def on_sleep(day):
        if len(day.sleeps) == 1:
            deadline = time.monotonic() + 10  # the server connects in real time
            while not paytm.sockets and time.monotonic() < deadline:
                time.sleep(0.05)
            seen_before_open.append(len(paytm.sockets))
        elif len(day.sleeps) == 3:
            paytm.option_price = 89.0  # 11 x 500 = Rs 5,500 down

    day = Day(tmp_path, monkeypatch, clock, on_sleep=on_sleep, config=paytm_agent)
    day.trader.script = [("place_order", order(symbol(), symboltoken=""))]

    state = asyncio.run(day.run())

    assert seen_before_open == [1]  # recording started before 09:15
    assert state[StateKeys.STOP_REASON] == "max_loss_breached"
    assert state[StateKeys.SQUARE_OFF_RESULT] == "All positions are closed."
    assert trading_db.execute(
        "SELECT status, quantity, entry_price, exit_price FROM paper_positions"
    ).fetchall() == [("CLOSED", 500, 100, 89)]
    assert all("order" not in path for _, path in paytm.requests)


def test_live_chart_follows_a_paper_day(
    paytm_agent, paytm, trading_db, tmp_path, monkeypatch, set_clock
):
    """The chart reads from the same broker connection while the agent trades."""
    monkeypatch.setattr(trade_chart, "datetime", set_clock(14, 55))
    paytm_agent.monitor.port = 0
    day = Day(tmp_path, monkeypatch, trade_chart.datetime, config=paytm_agent)
    day.trader.script = [
        ("place_order", order(symbol(), symboltoken="")),
        ("set_stop_loss", {"option_symbol": symbol(), "stop_loss": 90, "target": 120}),
    ]
    seen = []

    async def run():
        monitor = trade_chart.TradeMonitor(
            day.root.find_agent("square_off").book, paytm_agent, refresh_seconds=0.01
        )
        real = monitor.snapshot

        async def snapshot():
            seen.append(await real())
            return seen[-1]

        monkeypatch.setattr(monitor, "snapshot", snapshot)
        monitor.start()
        state = await day.run()
        await monitor.stop()
        return state

    state = asyncio.run(run())

    assert state[StateKeys.SQUARE_OFF_RESULT] == "All positions are closed."
    assert any(t["last"] == 100 and t["stops"] for s in seen for t in s["trades"])
    (trade,) = seen[-1]["trades"]
    assert (trade["entry"], trade["exit"]) == (100, 100)
    assert (trade["stops"][0]["stop"], trade["stops"][0]["target"]) == (90, 120)
    assert any(m["symbol"] == "RELIANCE" for s in seen for m in s["markets"])


def test_expired_login_blocks_entries(paytm_agent, paytm, trading_db, monkeypatch):
    monkeypatch.setattr(root_module, "largest_lot_size", lambda: 500)
    paytm.read_token = "changed"

    async def run():
        toolset = root_module._build_broker_toolset(paytm_agent)
        try:
            await PositionBook(toolset, "paper").last_price(symbol(), "")
        finally:
            await toolset.close()

    with pytest.raises(BrokerError, match="Log in to Paytm Money"):
        asyncio.run(run())
