"""Shared fakes for the risk and session tests. Nothing here reaches a broker or an LLM."""

from datetime import datetime
from types import SimpleNamespace

import duckdb

from odta.constants import IST
from odta.db.schema import initialize_database

CE = "RELIANCE24FEB263000CE"
PE = "TCS24FEB264000PE"
LOTS = {"RELIANCE": 500, "TCS": 175, "360ONE": 500, "NOLOT": 0}


def make_database(path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(path))
    conn.execute("CREATE TABLE fno_stocks (symbol VARCHAR, lot_size INTEGER)")
    conn.executemany("INSERT INTO fno_stocks VALUES (?, ?)", list(LOTS.items()))
    conn.close()
    initialize_database(str(path))
    return duckdb.connect(str(path))


def make_clock(hour, minute=0, day=12):
    """A datetime class whose now() is under test control. 12 Feb 2026 is a Thursday."""

    class Clock(datetime):
        current = IST.localize(datetime(2026, 2, day, hour, minute))

        @classmethod
        def now(cls, tz=None):
            return cls.current

    return Clock


class FakeBroker:
    """Implements the part of McpToolset that PositionBook uses."""

    def __init__(self):
        self.prices = {CE: 100.0, PE: 50.0}
        self.positions: list[dict] = []
        self.orders: list[dict] = []
        self.placed: list[dict] = []
        self.fail: set[str] = set()

    async def get_tools(self):
        names = ["get_ltp_data", "get_positions", "get_order_book", "place_order", "cancel_order"]
        return [SimpleNamespace(name=n, run_async=self._runner(n)) for n in names]

    def _runner(self, name):
        async def run_async(args, tool_context):
            if name in self.fail:
                return {"error": {"error_message": f"{name} down"}}
            return getattr(self, name)(**args)

        return run_async

    def get_ltp_data(self, exchange, tradingsymbol, symboltoken):
        return {"status": True, "data": {"ltp": self.prices[tradingsymbol]}}

    def get_positions(self):
        return {"status": True, "data": self.positions or None}

    def get_order_book(self):
        return {"status": True, "data": self.orders or None}

    def cancel_order(self, order_id, variety):
        self.orders = [o for o in self.orders if o["orderid"] != order_id]
        return {"status": True}

    def place_order(self, **order):
        self.placed.append(order)
        self.positions = [
            p for p in self.positions if p["tradingsymbol"] != order["tradingsymbol"]
        ]
        return {"status": "success", "order_id": "1"}


def order(symbol=CE, side="BUY", quantity=500, **overrides) -> dict:
    return {
        "variety": "NORMAL",
        "tradingsymbol": symbol,
        "symboltoken": "1234",
        "transactiontype": side,
        "exchange": "NFO",
        "ordertype": "MARKET",
        "producttype": "INTRADAY",
        "duration": "DAY",
        "price": "0",
        "quantity": str(quantity),
        **overrides,
    }
