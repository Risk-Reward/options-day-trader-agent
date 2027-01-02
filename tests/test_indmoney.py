"""The INDmoney connection, against a local fake of its API."""

import asyncio
import time
from datetime import datetime, timedelta
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from odta.agents import root_agent as root_module
from odta.broker.indmoney import api, login, server
from odta.broker.indmoney import session as ind_session
from odta.broker.indmoney.instruments import IndmoneyMaster
from odta.broker.indmoney.session import IndmoneyError, LoginRequired
from odta.broker.paytm.session import PaytmError
from odta.constants import IST, StateKeys
from odta.models.config import AppConfig
from odta.risk.instruments import lot_size_of, underlying_of
from odta.risk.position_book import BrokerError, PositionBook
from tests.indmoney_fake import EXPIRY, FakeIndmoney, equity_csv, fno_csv, symbol, texts
from tests.test_session_flow import Day
from tests.trading_helpers import make_clock, order


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.stored = {}

    def get_password(self, service, username):
        return self.stored.get((service, username))

    def set_password(self, service, username, password):
        self.stored[service, username] = password

    def delete_password(self, service, username):
        if self.stored.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("INDMONEY_CLIENT_ID", "client")
    monkeypatch.setenv("INDMONEY_ACCESS_TOKEN", "")
    keyring.set_keyring(MemoryKeyring())  # never the real password store
    return tmp_path / "home"


@pytest.fixture
def ind(home, monkeypatch):
    """A running fake, with a saved login."""
    fake = FakeIndmoney()
    monkeypatch.setattr(api, "HOST", fake.url)
    monkeypatch.setattr(api, "TOKEN_URL", f"{fake.url}/generate/token")
    monkeypatch.setattr(api, "MIN_SECONDS_BETWEEN_CALLS", 0)
    monkeypatch.setenv("MAX_ORDER_QUANTITY", "500")
    ind_session.save("token", time.time() + 3600)
    yield fake
    fake.close()


def use_broker(steps):
    async def run():
        broker = server.IndmoneyBroker()
        try:
            return await steps(broker)
        finally:
            await broker.close()

    return asyncio.run(run())


# --- login ---------------------------------------------------------------------------

def type_in(monkeypatch, *answers):
    answers = iter(answers)
    monkeypatch.setattr(login.getpass, "getpass", lambda prompt: next(answers))


def test_login_writes_no_mpin_or_code_to_a_file(ind, home, monkeypatch, capsys):
    type_in(monkeypatch, "1234", "654 321")
    login.log_in()
    api.verify_login()
    saved = (home / "indmoney_session.json").read_text()
    assert ind_session.load() == "new-token"
    for secret in ("1234", "654321", "654 321"):
        assert f'"{secret}"' not in saved
        assert secret not in capsys.readouterr().out


def test_a_wrong_code_can_be_typed_again(ind, monkeypatch, capsys):
    type_in(monkeypatch, "1234", "000000", "1234", "654321")
    login.log_in()
    assert keyring.get_password("odta-indmoney", "client") == "1234"
    assert "Invalid TOTP code" in capsys.readouterr().out
    assert ind_session.load() == "new-token"


def test_repeated_wrong_codes_stop_the_start(ind, monkeypatch):
    monkeypatch.setattr(login.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    ind.tokens = set()
    type_in(monkeypatch, *["1234", "000000"] * login.MAX_TRIES)
    with pytest.raises(LoginRequired):
        login.start_check()


def test_client_id_is_asked_once(ind, monkeypatch, capsys):
    """A wrong one gives the 403 seen on the real service, which does not name the cause."""
    monkeypatch.setenv("INDMONEY_CLIENT_ID", "wrong")
    monkeypatch.setattr("builtins.input", lambda prompt: ' "client" ')
    type_in(monkeypatch, "1234", "654321", "1234", "654321")
    login.log_in()
    assert "does not know this Client ID" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked again"))
    type_in(monkeypatch, "654321")
    login.log_in()


def test_from_the_second_day_only_the_code_is_asked(ind, monkeypatch):
    type_in(monkeypatch, "1234", "654321")
    login.log_in()
    type_in(monkeypatch, "654321")
    login.log_in()


def test_a_refused_mpin_is_not_sent_again(ind, monkeypatch, capsys):
    keyring.set_password("odta-indmoney", "client", "9999")
    type_in(monkeypatch, "654321", "1234", "654321")
    login.log_in()
    assert "Invalid PIN" in capsys.readouterr().out
    assert keyring.get_password("odta-indmoney", "client") == "1234"


def test_a_lockout_ends_the_attempts(ind, monkeypatch):
    ind.locked = True
    type_in(monkeypatch, "1234", "654321")  # a second try would run out of answers
    with pytest.raises(LoginRequired):
        login.log_in()


def test_forget_removes_everything_stored(ind, monkeypatch):
    type_in(monkeypatch, "1234", "654321")
    login.log_in()
    monkeypatch.setattr(login.sys, "argv", ["login", "--forget"])
    assert login.main() == 0
    assert keyring.get_password("odta-indmoney", "client") is None
    assert ind_session.saved_token() is None


def test_token_from_env_is_used_without_a_saved_one(home, monkeypatch):
    ind_session.save("old", time.time() - 1)
    with pytest.raises(LoginRequired, match="odta.broker.indmoney.login"):
        ind_session.load()
    monkeypatch.setenv("INDMONEY_ACCESS_TOKEN", "from-env")
    assert ind_session.load() == "from-env"


def test_a_saved_token_that_was_replaced_gives_way_to_the_one_in_env(ind, monkeypatch):
    ind.tokens = {"from-env"}
    monkeypatch.setenv("INDMONEY_ACCESS_TOKEN", "from-env")
    api.verify_login()
    assert ind_session.load() == "from-env"
    ind.tokens = set()
    with pytest.raises(LoginRequired):
        api.verify_login()


def test_agent_start_asks_for_a_login_only_when_needed(ind, monkeypatch):
    monkeypatch.setattr(login.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    login.ensure_login()  # would fail on getpass
    ind.tokens = set()
    type_in(monkeypatch, "1234", "654321")
    login.ensure_login()
    assert ind_session.load() == "new-token"


def test_agent_start_without_a_terminal_stops(ind, monkeypatch):
    monkeypatch.setattr(login.sys, "stdin", type("T", (), {"isatty": lambda self: False})())
    ind.tokens = set()
    with pytest.raises(LoginRequired):
        login.ensure_login()


# --- instruments ---------------------------------------------------------------------

@pytest.mark.parametrize("symbol_format,expiry_format", [
    ("{t}{d:%y}{m}{d:%d}{k}{s}", "%Y-%m-%d %H:%M:%S"),
    ("{t}-{d:%b%Y}-{k}-{s}", "%m/%d/%Y %H:%M"),
    ("{t} {d:%d} {m} {k} {s}", "%d-%b-%Y"),
])
@pytest.mark.parametrize("ticker_column", ["SYMBOL_NAME", "TRADING_SYMBOL"])
def test_options_are_read(symbol_format, expiry_format, ticker_column, trading_db):
    lists = {"equity": equity_csv(ticker_column), "fno": fno_csv(symbol_format, expiry_format)}
    master = IndmoneyMaster(texts() | lists)
    assert {o.expiry for o in master.options("RELIANCE")} == {EXPIRY}
    assert master.find("RELIANCE").token == "NSE_2885"
    assert master.options("M&M") == []  # these belong to M&MFIN
    assert len(master.options("M&MFIN")) == 2
    for name in (symbol(), symbol("1502.5", "PE"), symbol("1000", stock="360ONE")):
        assert name in master.by_symbol
        assert underlying_of(name) in ("RELIANCE", "360ONE")
        assert lot_size_of(name) == 500


def test_lists_that_cannot_be_trusted_are_refused():
    def read(**changes):
        return IndmoneyMaster(texts() | changes)

    with pytest.raises(PaytmError, match="2885"):
        read(equity=equity_csv().replace("RELIANCE", "SOMETHING"))
    with pytest.raises(PaytmError, match="does not match"):
        read(fno=fno_csv(expiry_format="2030-02-01" if EXPIRY.month == 1 else "2030-01-01"))
    with pytest.raises(PaytmError, match="expiry date format"):
        read(fno=fno_csv(expiry_format="soon"))
    with pytest.raises(PaytmError):
        read(fno="<html>maintenance</html>")


# --- prices, option chain and orders ---------------------------------------------------

def test_quotes_with_numbers_sent_as_text(ind):
    row = use_broker(lambda b: b.ltp("NSE", "RELIANCE-EQ", "NSE_2885"))
    assert (row["ltp"], row["bid"], row["ask"]) == (1501, 1500.5, 1501.5)


def test_a_missing_or_zero_price_is_an_error(ind):
    """An automatic stop-loss sells on this price."""
    for price in (0, None):
        ind.prices["NSE_2885"] = price
        with pytest.raises(PaytmError, match="No price"):
            use_broker(lambda b: b.ltp("NSE", "RELIANCE", ""))


def test_nifty_chain_has_the_ratio_of_the_whole_expiry(ind, monkeypatch):
    chain = use_broker(lambda b: b.chain("NIFTY", "", 1))
    assert len({c["strike"] for c in chain["contracts"]}) == 3
    assert chain["all_strikes"]["pcr"] == 1.0
    assert "all_strikes" not in use_broker(lambda b: b.chain("RELIANCE", "", 1))

    async def refused(self, expiry):
        raise IndmoneyError("rate limit")
    monkeypatch.setattr(server.IndmoneyBroker, "_all_strikes", refused)
    assert use_broker(lambda b: b.chain("NIFTY", "", 1))["contracts"]  # the chain still comes


def test_search_for_nifty_includes_the_main_indices(ind):
    found = use_broker(lambda b: b.search("NSE", "NIFTY"))
    assert len(found) == 100
    assert [f["tradingsymbol"] for f in found[:2]] == ["NIFTY 50", "NIFTY BANK"]


def test_option_chain(ind):
    ind.option_price = 40.0
    chain = use_broker(lambda b: b.chain("RELIANCE", "", 2))
    call = next(c for c in chain["contracts"] if c["tradingsymbol"] == symbol())
    assert (call["bid"], call["ask"], call["oi"], call["change_oi"]) == (39.5, 40.5, 1000, 91)
    assert 0.4 < call["delta"] < 0.7


def test_build_up_adds_all_expiries(ind):
    ind.quotes["NFO_90001"] = {"live_price": 99, "prev_close": 100, "open_interest_change": -50}
    ind.quotes["NFO_90002"] = {"open_interest": 3000, "open_interest_change": 200}
    found = use_broker(lambda b: b.build_up(["RELIANCE", "NIFTY", "360ONE", "NOSUCH"]))
    reliance = found["RELIANCE"]
    assert (reliance["future_change_percent"], reliance["future_oi_change"]) == (-1.0, 1000)
    assert reliance["future_oi_change_percent"] == 33.33
    assert (reliance["pcr"], reliance["call_oi_change"]) == (1.0, 32 * 91)
    assert found["NIFTY"]["future_oi"] == 2000  # not BANKNIFTY's
    assert "futures" in found["360ONE"]["problem"] and "futures" in found["NOSUCH"]["problem"]


def test_futures_cannot_be_ordered(ind):
    async def steps(b):
        await b.connect()
        future = b._master.futures("RELIANCE")[0]
        await b.simulate_order(order(future.symbol, symboltoken=future.token))

    with pytest.raises(PaytmError, match="Unknown symbol"):
        use_broker(steps)


def test_an_unreadable_future_does_not_stop_the_options(ind):
    lists = texts()
    lists["fno"] = lists["fno"].replace("RELIANCE-", "RELIANCE?")
    master = IndmoneyMaster(lists)
    assert master.options("RELIANCE") and not master.futures("RELIANCE")


def test_orders_are_simulated(ind):
    buy = order(symbol(), symboltoken="")
    assert use_broker(lambda b: b.simulate_order(buy))["status"] == "dry_run"
    with pytest.raises(PaytmError, match="INDmoney's lot size"):
        use_broker(lambda b: b.simulate_order(buy | {"quantity": "250"}))
    assert {method for method, _ in ind.requests} == {"GET"}
    assert all("order" not in path for _, path in ind.requests)


def test_live_mode_is_refused():
    with pytest.raises(ValueError, match="paper mode only"):
        AppConfig(llm={"model": "x"}, broker={"name": "indmoney"}, mode="live")


# --- candles -------------------------------------------------------------------------

@pytest.fixture
def at_1100(monkeypatch):
    clock = make_clock(11, 0)
    monkeypatch.setattr(server, "datetime", clock)
    return clock.current


def test_candles(ind, at_1100):
    ind.candles["NSE_2885"] = [
        (at_1100 - timedelta(minutes=10), 1, 3, 0.5, 2, 70),
        (at_1100 - timedelta(minutes=5), 2, 4, 1, 3, 80),
        (at_1100, 3, 3, 3, 3, 9),  # not reached yet
    ]
    result = use_broker(
        lambda b: b.candles("NSE_2885", "FIVE_MINUTE", "2026-02-12 09:15", "2026-02-12 15:30")
    )
    assert result["data"] == [
        ["2026-02-12T10:50:00+05:30", 1, 3, 0.5, 2, 70],
        ["2026-02-12T10:55:00+05:30", 2, 4, 1, 3, 80],
    ]
    assert (result["forming_candle"], result["notes"]) == (None, [])


def test_forming_and_late_candles_are_reported(ind, at_1100):
    def read(minutes_ago):
        ind.candles["NSE_2885"] = [(at_1100 - timedelta(minutes=minutes_ago), 1, 1, 1, 1, 1)]
        return use_broker(lambda b: b.candles(
            "NSE_2885", "FIVE_MINUTE", "2026-02-12 09:15", "2026-02-12 15:30"))

    assert read(2)["forming_candle"] == "2026-02-12T10:58:00+05:30"
    assert "late" in read(20)["notes"][0]


def test_long_periods_are_read_in_parts(ind, at_1100):
    ind.candles["NSE_2885"] = [(at_1100 - timedelta(days=d), 1, 1, 1, 1, 1) for d in (20, 8, 1)]
    result = use_broker(
        lambda b: b.candles("NSE_2885", "ONE_MINUTE", "2026-01-20 09:15", "2026-02-12 10:00")
    )
    assert len(result["data"]) == 3
    assert len(ind.windows) == 4
    assert all(end - start <= 7 * 86400 * 1000 for start, end in ind.windows)
    with pytest.raises(IndmoneyError, match="at most"):
        use_broker(lambda b: b.candles("NSE_2885", "ONE_MINUTE", "2025-01-20 09:15",
                                       "2026-02-12 10:00"))


def test_a_candle_at_the_end_of_a_part_is_read_once(ind, at_1100):
    """Seen on the real service: a part that ends at 09:15 includes the 09:15 candle."""
    first = at_1100.replace(hour=9, minute=15) - timedelta(days=9)
    ind.candles["NSE_2885"] = [(first + timedelta(days=d), d, 9, 0, d, 1) for d in (0, 7, 9)]

    async def read(broker):
        await broker.connect()
        return await broker._quotes.candles("NSE_2885", 5, first, first + timedelta(days=9))

    assert [row[1] for row in use_broker(read)] == [0, 7]  # parts are 7 days, the end is left out


# --- through the agent ----------------------------------------------------------------

@pytest.fixture
def ind_agent(ind, monkeypatch):
    """The real server process, sent to the fake."""
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent / "fake_indmoney"))
    monkeypatch.setenv("FAKE_INDMONEY", ind.url)
    return AppConfig(
        llm={"model": "unused"}, database={"path": "unused"}, broker={"name": "indmoney"}
    )


def test_paper_day_through_the_agent(
    ind_agent, ind, trading_db, tmp_path, monkeypatch, set_clock
):
    def on_sleep(day):
        if len(day.sleeps) == 3:
            ind.option_price = 89.0  # 11 x 500 = Rs 5,500 down

    day = Day(tmp_path, monkeypatch, set_clock(8, 50), on_sleep=on_sleep, config=ind_agent)
    day.trader.script = [("place_order", order(symbol(), symboltoken=""))]
    state = asyncio.run(day.run())

    assert state[StateKeys.STOP_REASON] == "max_loss_breached"
    assert state[StateKeys.SQUARE_OFF_RESULT] == "All positions are closed."
    assert trading_db.execute(
        "SELECT status, quantity, entry_price, exit_price FROM paper_positions"
    ).fetchall() == [("CLOSED", 500, 100, 89)]
    assert all("order" not in path for _, path in ind.requests)


def test_expired_login_is_reported_through_the_server(ind_agent, ind, trading_db, monkeypatch):
    monkeypatch.setattr(root_module, "largest_lot_size", lambda: 500)
    ind.tokens = set()

    async def run():
        toolset = root_module._build_broker_toolset(ind_agent)
        try:
            await PositionBook(toolset, "paper").last_price(symbol(), "")
        finally:
            await toolset.close()

    with pytest.raises(BrokerError, match="Log in to INDmoney"):
        asyncio.run(run())


def test_check_covers_every_part_of_the_connection(ind, capsys):
    bar = [(datetime.now(IST) - timedelta(minutes=5), 1, 1, 1, 1, 1)]
    for code in ["NSE_2885", "NIDX_40000001", *(f"NFO_{n}" for n in range(40000, 40200))]:
        ind.candles[code] = bar
    assert asyncio.run(login.check())
    output = capsys.readouterr().out
    assert "3 stocks with options, 3 indices" in output
    assert "NIFTY 50: 24000.0" in output
    assert output.count("OK ") == 7 and "FAILED" not in output


def test_check_reports_each_part_on_its_own(ind, capsys):
    ind.candles["NSE_2885"] = [(datetime.now(IST) - timedelta(minutes=5), 1, 1, 1, 1, 1)]
    ind.broken = {"/market/instruments"}
    assert not asyncio.run(login.check())
    output = capsys.readouterr().out
    assert "OK      Share price" in output
    assert "OK      One-minute candles, RELIANCE" in output
    assert "FAILED  One-minute candles, NIFTY 50: none" in output
    assert "FAILED  Contract list: HTTP 512" in output
    assert "SKIPPED Option prices" in output


def test_a_fault_at_indmoney_does_not_stop_the_start_but_a_refused_login_does(ind, capsys):
    ind.broken = {"/market/quotes"}
    login.start_check()
    assert "WARNING" in capsys.readouterr().out
    assert ind_session.saved_token() == "token"
    ind.tokens = set()
    with pytest.raises(LoginRequired):
        login.start_check()
