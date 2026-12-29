"""Tests for the order guardrails, against a temporary database and a fake broker."""

import asyncio
from types import SimpleNamespace

import pytest

from odta.constants import StateKeys
from odta.models.config import GuardrailsConfig
from odta.risk.callbacks import RiskManager
from odta.risk.instruments import underlying_of
from odta.risk.position_book import PositionBook
from tests.trading_helpers import CE, PE, FakeBroker, order


class Trader:
    """Sends orders through the callbacks the way ADK does."""

    def __init__(self, mode="paper"):
        self.broker = FakeBroker()
        self.book = PositionBook(self.broker, mode)
        self.risk = RiskManager(self.book, GuardrailsConfig())
        self.state = {}
        self.calls = 0

    async def send(self, args, tool_name="place_order"):
        self.calls += 1
        tool = SimpleNamespace(name=tool_name)
        ctx = SimpleNamespace(state=self.state, function_call_id=str(self.calls))
        rejection = await self.risk.before_tool(tool, args, ctx)
        await asyncio.sleep(0)
        response = rejection or {"status": "dry_run"}
        return await self.risk.after_tool(tool, args, ctx, response) or response


@pytest.fixture
def trader(trading_db, set_clock):
    set_clock(10)
    return Trader()


def run(coroutine):
    return asyncio.run(coroutine)


def assert_rejected(result, text):
    assert result["status"] == "REJECTED"
    assert text in result["reason"].lower()


def test_non_order_tools_pass(trader):
    ctx = SimpleNamespace(state={}, function_call_id="1")
    assert run(trader.risk.before_tool(SimpleNamespace(name="get_ltp_data"), {}, ctx)) is None


def test_buy_fills_at_last_price_and_updates_state(trader):
    result = run(trader.send(order()))
    assert result["status"] == "PAPER_FILLED"
    assert result["fill_price"] == 100.0
    assert trader.state[StateKeys.OPEN_POSITIONS_COUNT] == 1


@pytest.mark.parametrize("symbol", ["RELIANCE", "RELIANCE-EQ", "TCS-BE", "NIFTY24FEB2625000CE", ""])
def test_only_stock_options_allowed(trader, symbol):
    assert_rejected(run(trader.send(order(symbol))), "equity order rejected")


def test_underlying_with_digits(trading_db):
    assert underlying_of("360ONE24FEB261100CE") == "360ONE"


@pytest.mark.parametrize("quantity", [1, 0, -500, 750, "x"])
def test_quantity_must_be_whole_lots(trader, quantity):
    assert_rejected(run(trader.send(order(quantity=quantity))), "lot size")


def test_lot_limit(trader):
    assert_rejected(run(trader.send(order(quantity=1000))), "lot(s) per order")


def test_missing_lot_size_rejected(trader):
    assert_rejected(run(trader.send(order("NOLOT24FEB26100CE"))), "lot size")


@pytest.mark.parametrize(
    "field,value",
    [("exchange", "NSE"), ("producttype", "CARRYFORWARD"), ("variety", "AMO"),
     ("ordertype", "STOPLOSS_MARKET")],
)
def test_order_fields_that_escape_square_off_rejected(trader, field, value):
    assert_rejected(run(trader.send(order(**{field: value}))), field)


@pytest.mark.parametrize("tool_name", ["create_gtt_rule", "convert_position"])
def test_bypass_tools_blocked(trader, tool_name):
    assert_rejected(run(trader.send({}, tool_name)), "not allowed")


def test_loss_limit_uses_market_price_and_does_not_block_exit(trader):
    run(trader.send(order()))
    trader.broker.prices[CE] = 90.0  # 500 x -10 = -5,000
    assert_rejected(run(trader.send(order(PE, quantity=175))), "loss limit")

    assert run(trader.send(order(side="SELL")))["status"] == "PAPER_FILLED"
    assert trader.state[StateKeys.DAILY_PNL] == -5000
    assert trader.state[StateKeys.OPEN_POSITIONS_COUNT] == 0
    assert_rejected(run(trader.send(order(PE, quantity=175))), "loss limit")


def test_position_limit_does_not_block_exit(trader):
    run(trader.send(order()))
    run(trader.send(order(PE, quantity=175)))
    assert_rejected(run(trader.send(order("TCS24FEB264100PE", quantity=175))), "max positions")
    assert run(trader.send(order(side="SELL")))["status"] == "PAPER_FILLED"


def test_parallel_orders_cannot_exceed_position_limit(trader):
    trader.broker.prices["TCS24FEB264100PE"] = 50.0

    async def send_three():
        await asyncio.gather(
            trader.send(order()),
            trader.send(order(PE, quantity=175)),
            trader.send(order("TCS24FEB264100PE", quantity=175)),
        )
        return await trader.book.open_positions()

    assert len(run(send_three())) <= 2


def test_parallel_exits_sell_once(trader):
    run(trader.send(order()))

    async def sell_twice():
        return await asyncio.gather(
            trader.send(order(side="SELL")), trader.send(order(side="SELL"))
        )

    assert sorted(r["status"] for r in run(sell_twice())) == ["PAPER_FILLED", "REJECTED"]


def test_after_square_off_time_only_exits(trader, set_clock):
    run(trader.send(order()))
    set_clock(15, 0)
    assert_rejected(run(trader.send(order(PE, quantity=175))), "square-off")
    assert run(trader.send(order(side="SELL")))["status"] == "PAPER_FILLED"


def test_ban_blocks_entry_but_not_exit(trader, trading_db):
    run(trader.send(order()))
    trading_db.execute("INSERT INTO ban_list VALUES ('RELIANCE', '2026-02-12')")
    assert_rejected(run(trader.send(order("RELIANCE24FEB263100CE"))), "ban list")
    assert run(trader.send(order(side="SELL")))["status"] == "PAPER_FILLED"


def test_sell_to_open_and_partial_exit_rejected(trader):
    assert_rejected(run(trader.send(order(side="SELL"))), "no open position")
    run(trader.send(order()))
    assert_rejected(run(trader.send(order(side="SELL", quantity=1000))), "full position")


def test_adding_to_a_position_rejected(trader):
    run(trader.send(order()))
    assert_rejected(run(trader.send(order())), "already open")


def test_entry_rejected_when_pnl_unknown(trader):
    run(trader.send(order()))
    trader.broker.fail.add("get_ltp_data")
    assert_rejected(run(trader.send(order(PE, quantity=175))), "cannot verify")


def test_unmarketable_limit_does_not_fill(trader):
    result = run(trader.send(order(ordertype="LIMIT", price="95")))
    assert result["status"] == "NOT_FILLED"
    assert run(trader.book.open_positions()) == []


def test_square_off_closes_everything(trader):
    run(trader.send(order()))
    run(trader.send(order(PE, quantity=175)))
    assert run(trader.book.square_off_all())["complete"]
    assert run(trader.book.open_positions()) == []


def test_square_off_reports_what_it_cannot_close(trader, monkeypatch):
    run(trader.send(order()))
    trader.broker.fail.add("get_ltp_data")
    monkeypatch.setattr("odta.risk.position_book.SQUARE_OFF_RETRY_SECONDS", 0)
    result = run(trader.book.square_off_all())
    assert not result["complete"]
    assert result["still_open"] == [CE]


def test_square_off_does_not_trade_after_close(trader, set_clock):
    run(trader.send(order()))
    set_clock(16)
    assert run(trader.book.square_off_all())["still_open"] == [CE]


def _live_row(symbol, **extra):
    return {
        "tradingsymbol": symbol, "symboltoken": "1", "exchange": "NFO",
        "producttype": "INTRADAY", **extra,
    }


def test_live_book_against_fake_broker(trading_db, set_clock, monkeypatch):
    """Checks the live-mode logic only. The real broker's field names are untested."""
    set_clock(10)
    monkeypatch.setattr("odta.risk.position_book.SQUARE_OFF_RETRY_SECONDS", 0)
    trader = Trader("live")
    trader.broker.positions = [
        _live_row(CE, netqty="500", pnl="-1200"),
        {"tradingsymbol": "INFY-EQ", "exchange": "NSE", "producttype": "DELIVERY",
         "netqty": "10", "pnl": "-9000", "symboltoken": "2"},
    ]
    trader.broker.orders = [
        _live_row(PE, orderid="7", transactiontype="BUY", status="open", variety="NORMAL")
    ]
    assert run(trader.book.daily_pnl()) == -1200
    assert_rejected(run(trader.send(order("TCS24FEB264100PE", quantity=175))), "max positions")

    assert run(trader.book.square_off_all())["complete"]
    assert trader.broker.orders == []
    assert [(o["tradingsymbol"], o["transactiontype"]) for o in trader.broker.placed] == [(CE, "SELL")]


def test_lot_size_depends_on_expiry_month(trader, trading_db):
    trading_db.execute("INSERT INTO fno_lots VALUES ('TCS', 'FEB26', 175), ('TCS', 'MAR26', 200)")
    march = "TCS30MAR264000PE"
    trader.broker.prices[march] = 50.0
    assert_rejected(run(trader.send(order(march, quantity=175))), "lot size (200)")
    assert run(trader.send(order(march, quantity=200)))["status"] == "PAPER_FILLED"
    assert_rejected(run(trader.send(order("TCS28APR264000PE", quantity=200))), "not known")
