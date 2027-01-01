"""Paytm Money MCP server: live prices, option chain, recorded candles, simulated orders.

Tool names and answers match the Angel One server, so the agent and its risk checks work
with either. Orders are always simulated: this package has no code that sends one.
"""

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime

from mcp.server.fastmcp import FastMCP

from odta.broker.paytm import session as paytm_session
from odta.broker.paytm.api import QuoteClient
from odta.broker.paytm.candles import CandleStore, PriceFeed
from odta.broker.paytm.instruments import (
    WATCHED_INDICES,
    Instrument,
    SecurityMaster,
    load_security_master,
)
from odta.broker.paytm.session import PaytmError
from odta.constants import IST

# Keep this import here. On Windows, loading scipy hangs once the server reads its input, so an
# import inside a tool made the first option chain of every start time out.
from odta.tools.greeks import calculate_greeks

logger = logging.getLogger("odta.paytm")

INTERVALS = {
    "ONE_MINUTE": 1,
    "THREE_MINUTE": 3,
    "FIVE_MINUTE": 5,
    "TEN_MINUTE": 10,
    "FIFTEEN_MINUTE": 15,
    "THIRTY_MINUTE": 30,
    "SIXTY_MINUTE": 60,
    "ONE_HOUR": 60,
}
SEARCH_EXPIRIES = 2
SEARCH_STRIKES = 10  # each side of the share price
MAX_SEARCH_RESULTS = 100
INDEX_OF = {"NIFTY": "NIFTY 50"}  # what the options are written on


def _depth_price(row: dict, side: str) -> float | None:
    """Best bid or ask, or None if there is none."""
    try:
        return float(row["depth"][side][0]["price"]) or None
    except (KeyError, IndexError, TypeError, ValueError):
        return None


class PaytmBroker:
    """Connects on first use, so that the server starts even when the login has expired."""

    name = "Paytm Money"

    def __init__(self):
        self._lock = asyncio.Lock()
        self._master: SecurityMaster | None = None
        self._quotes: QuoteClient | None = None
        self._store: CandleStore | None = None
        self._feed: PriceFeed | None = None
        self._feed_task: asyncio.Task | None = None

    async def connect(self) -> None:
        async with self._lock:
            if self._feed is not None:
                return
            session = paytm_session.load()
            self._master = await asyncio.to_thread(load_security_master)
            self._quotes = QuoteClient(session)
            self._store = CandleStore(paytm_session.home() / "paytm_candles.sqlite")
            feed = PriceFeed(self._store, session.feed_token)
            await feed.record(self._master.watched())
            self._feed_task = asyncio.create_task(feed.run())
            self._feed = feed

    async def close(self) -> None:
        if self._feed_task:
            self._feed_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._feed_task
        if self._quotes:
            await self._quotes.close()
        if self._store:
            self._store.close()

    async def ltp(self, exchange: str, symbol: str, token: str) -> dict:
        await self.connect()
        instrument = self._master.find(symbol, token)
        if exchange.upper() != instrument.exchange:
            raise PaytmError(f"{instrument.symbol} is on {instrument.exchange}, not {exchange}.")
        row = (await self._quotes.quotes([instrument])).get(instrument.token)
        if row is None:
            raise PaytmError(f"No price for {instrument.symbol}.")
        await self._watch(instrument)
        ohlc = row.get("ohlc") or {}
        return {
            "exchange": instrument.exchange,
            "tradingsymbol": instrument.symbol,
            "symboltoken": instrument.token,
            "ltp": float(row["last_price"]),
            "bid": _depth_price(row, "buy"),
            "ask": _depth_price(row, "sell"),
            **{k: ohlc.get(k) for k in ("open", "high", "low", "close")},
        }

    async def _watch(self, instrument: Instrument) -> None:
        """Record candles of an instrument from now on."""
        await self._feed.record([instrument])

    @staticmethod
    def _candle_request(interval: str, start: str, end: str) -> tuple[int, datetime, datetime]:
        minutes = INTERVALS.get(interval.upper())
        if minutes is None:
            raise PaytmError(
                f"interval must be one of {', '.join(INTERVALS)}. "
                "For daily prices, use query_database on daily_ohlcv."
            )
        try:
            first, last = (datetime.strptime(t.strip(), "%Y-%m-%d %H:%M") for t in (start, end))
        except ValueError as e:
            raise PaytmError("fromdate and todate must look like 2026-01-31 09:15.") from e
        return minutes, first, last

    async def candles(self, token: str, interval: str, start: str, end: str) -> dict:
        minutes, first, last = self._candle_request(interval, start, end)
        await self.connect()
        instrument = self._master.by_token.get(token)
        if instrument is None:
            raise PaytmError(f"Unknown symboltoken {token}. Use search_scrip to find it.")
        await self._feed.record([instrument])
        result = self._store.candles(token, minutes, first, last, datetime.now(IST))
        notes = []
        if self._feed.problem:
            notes.append(self._feed.problem)
        if not result["data"]:
            notes.append(
                f"No candles recorded for {instrument.symbol} in this period. Paytm Money has no "
                "candle history: recording starts when the agent first watches an instrument."
            )
        if result["incomplete_candles"]:
            notes.append("Incomplete candles miss some trades: do not rely on them.")
        return {"status": True, "tradingsymbol": instrument.symbol, **result, "notes": notes}

    async def search(self, exchange: str, text: str) -> list[dict]:
        await self.connect()
        wanted = "".join(text.upper().split())
        if not wanted:
            raise PaytmError("searchscrip is empty.")
        exchange = exchange.upper()
        if exchange == "NFO" and (options := self._master.options(wanted)):
            matches = await self._near_the_money(wanted, options)
        elif exchange in ("NSE", "NFO"):
            matches = [
                i
                for i in self._master.by_symbol.values()
                if i.exchange == exchange and i.symbol.replace(" ", "").startswith(wanted)
            ]
        else:
            raise PaytmError("exchange must be NSE (shares and indices) or NFO (options).")
        # A search for NIFTY can match more than the maximum: keep the main indices in it.
        matches.sort(key=lambda i: i.symbol.replace(" ", "") not in WATCHED_INDICES)
        return [self._describe(i) for i in matches[:MAX_SEARCH_RESULTS]]

    async def _near_the_money(
        self, underlying: str, options: list[Instrument]
    ) -> list[Instrument]:
        spot = await self._spot(underlying)
        chosen = []
        for expiry in sorted({o.expiry for o in options})[:SEARCH_EXPIRIES]:
            chosen += self._around(spot, [o for o in options if o.expiry == expiry], SEARCH_STRIKES)
        return chosen

    async def _spot(self, underlying: str) -> float:
        name = underlying.strip().upper()
        return (await self.ltp("NSE", INDEX_OF.get(name, name), ""))["ltp"]

    @staticmethod
    def _around(spot: float, options: list[Instrument], each_side: int) -> list[Instrument]:
        """The at-the-money strike and some on each side, in strike order."""
        strikes = sorted({o.strike for o in options})
        middle = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
        keep = set(strikes[max(0, middle - each_side):middle + each_side + 1])
        return sorted((o for o in options if o.strike in keep), key=lambda o: (o.strike, o.symbol))

    @staticmethod
    def _describe(i: Instrument) -> dict:
        result = {"exchange": i.exchange, "tradingsymbol": i.symbol, "symboltoken": i.token}
        if i.kind == "OPTION":
            result |= {
                "expiry": i.expiry.isoformat(),
                "strike": i.strike,
                "option_type": i.option_type,
                "lot_size": i.lot_size,
            }
        return result

    async def chain(self, underlying: str, expiry: str, strikes: int) -> dict:
        await self.connect()
        options = self._master.options(underlying)
        if not options:
            raise PaytmError(f"No options for {underlying}.")
        expiries = sorted({o.expiry.isoformat() for o in options})
        expiry = expiry.strip() or expiries[0]
        if expiry not in expiries:
            raise PaytmError(f"expiry must be one of {', '.join(expiries)}.")
        spot = await self._spot(underlying)
        contracts = self._around(
            spot,
            [o for o in options if o.expiry.isoformat() == expiry],
            max(1, min(strikes, SEARCH_STRIKES)),
        )
        prices = await self._quotes.quotes(contracts)
        rows = []
        for contract in contracts:
            row = prices.get(contract.token)
            entry = self._describe(contract)
            if row is None:
                rows.append(entry | {"ltp": None})
                continue
            entry |= {
                "ltp": float(row["last_price"]),
                "bid": _depth_price(row, "buy"),
                "ask": _depth_price(row, "sell"),
                "volume": row.get("volume_traded"),
                "oi": row.get("oi"),
                "change_oi": row.get("change_oi"),
                "previous_close": (row.get("ohlc") or {}).get("close"),
            }
            rows.append(entry | _greeks(spot, contract, entry))
        return {"underlying": underlying.upper(), "spot": spot, "expiry": expiry,
                "all_expiries": expiries, "contracts": rows}

    async def build_up(self, underlyings: list[str]) -> dict:
        raise PaytmError(f"{self.name} has no futures here, so no build-up can be read.")

    async def simulate_order(self, order: dict) -> dict:
        await self.connect()
        instrument = self._master.find(order["tradingsymbol"], order["symboltoken"])
        quantity = int(order["quantity"])
        limit = int(os.environ.get("MAX_ORDER_QUANTITY", "0"))
        if not 0 < quantity <= limit:
            raise PaytmError(f"Quantity {quantity} is not between 1 and {limit}.")
        # Only for buys: nothing here may stop a position from being closed.
        if order["transactiontype"].upper() == "BUY" and quantity % instrument.lot_size:
            raise PaytmError(
                f"{self.name}'s lot size for {instrument.symbol} is {instrument.lot_size}, "
                f"and {quantity} is not a multiple of it."
            )
        return {"status": "dry_run", "message": "Simulated, nothing was sent", "params": order}


def _greeks(spot: float, contract: Instrument, entry: dict) -> dict:
    """Greeks at the middle of bid and ask, or at the last price if either is missing."""
    bid, ask = entry["bid"], entry["ask"]
    premium = (bid + ask) / 2 if bid and ask else entry["ltp"]
    days = (contract.expiry - datetime.now(IST).date()).days
    try:
        result = calculate_greeks(spot, contract.strike, days, premium, contract.option_type)
    except (ValueError, ZeroDivisionError, OverflowError):
        return {}
    if not 0.02 < result["iv"] < 3:
        return {}  # no volatility explains this price, so it is stale or has no time value
    return {k: float(result[k]) for k in ("iv", "delta", "gamma", "theta", "vega")}


broker = PaytmBroker()


@asynccontextmanager
async def _lifespan(_server):
    async def start():
        # Start recording candles at once. If this fails, the first tool call says why.
        try:
            await broker.connect()
        except PaytmError as e:
            logger.error("%s", e)

    task = asyncio.create_task(start())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await broker.close()


mcp = FastMCP("paytm-money", lifespan=_lifespan)


@mcp.tool()
async def get_ltp_data(exchange: str, tradingsymbol: str, symboltoken: str) -> dict:
    """Get the last traded price, best bid and ask, and the day's OHLC of one instrument.

    Args:
        exchange: NSE for shares and indices, NFO for stock options
        tradingsymbol: Trading symbol from search_scrip (e.g., RELIANCE-EQ)
        symboltoken: Symbol token from search_scrip
    """
    try:
        return {"status": True, "data": await broker.ltp(exchange, tradingsymbol, symboltoken)}
    except PaytmError as e:
        return {"error": str(e)}


@mcp.tool()
async def get_candle_data(
    exchange: str, symboltoken: str, interval: str, fromdate: str, todate: str
) -> dict:
    """Get intraday candles as [time, open, high, low, close, volume].

    With Paytm Money, candles exist only for the times this system was recording: stocks
    with options and the main indices whenever the agent runs, an option contract from the
    first time you ask for its price or candles. Read the notes in the answer.
    forming_candle is not finished yet. incomplete_candles have gaps.

    Args:
        exchange: NSE or NFO
        symboltoken: Symbol token from search_scrip
        interval: ONE_MINUTE, FIVE_MINUTE, FIFTEEN_MINUTE, THIRTY_MINUTE or SIXTY_MINUTE
        fromdate: Start as YYYY-MM-DD HH:MM (e.g., "2026-01-05 09:15")
        todate: End as YYYY-MM-DD HH:MM
    """
    try:
        return await broker.candles(symboltoken, interval, fromdate, todate)
    except PaytmError as e:
        return {"error": str(e)}


@mcp.tool()
async def search_scrip(exchange: str, searchscrip: str) -> dict:
    """Find the tradingsymbol and symboltoken that the other tools need.

    With exchange NFO and a stock name, returns its option contracts for the next two
    expiries, near the current share price. The start of a full option symbol
    (e.g., "RELIANCE27JAN26") finds other strikes and expiries.

    Args:
        exchange: NSE for shares and indices, NFO for stock options
        searchscrip: The start of the symbol (e.g., "RELIANCE", "NIFTY")
    """
    try:
        return {"status": True, "data": await broker.search(exchange, searchscrip)}
    except PaytmError as e:
        return {"error": str(e)}


@mcp.tool()
async def get_option_chain(underlying: str, expiry: str = "", strikes: int = 5) -> dict:
    """Get the option chain of a stock, or of NIFTY with INDmoney, around the current price, with
    prices, bid, ask, volume, open interest, lot size, implied volatility and Greeks.

    Args:
        underlying: Stock symbol (e.g., "RELIANCE"), or NIFTY
        expiry: Expiry as YYYY-MM-DD. Empty for the nearest one
        strikes: Strikes on each side of the current price, 1 to 10
    """
    try:
        return {"status": True, "data": await broker.chain(underlying, expiry, strikes)}
    except PaytmError as e:
        return {"error": str(e)}


@mcp.tool()
async def get_build_up(underlyings: list[str]) -> dict:
    """Get the change in futures price, futures open interest and option open interest since
    yesterday's close, over all expiries. INDmoney only. Information, not an entry signal.

    Args:
        underlyings: Stock symbols or NIFTY (e.g., ["RELIANCE", "NIFTY"]), at most 10
    """
    try:
        names = list(dict.fromkeys(u.strip().upper() for u in underlyings))[:10]
        return {"status": True, "data": await broker.build_up(names)}
    except PaytmError as e:
        return {"error": str(e)}


@mcp.tool()
async def place_order(
    variety: str,
    tradingsymbol: str,
    symboltoken: str,
    transactiontype: str,
    exchange: str,
    ordertype: str,
    producttype: str,
    duration: str,
    price: str,
    quantity: str,
) -> dict:
    """Place a simulated buy or sell order. Nothing is sent to the broker.

    Args:
        variety: NORMAL
        tradingsymbol: Option symbol from search_scrip
        symboltoken: Symbol token from search_scrip
        transactiontype: BUY or SELL
        exchange: NFO
        ordertype: MARKET or LIMIT
        producttype: INTRADAY
        duration: DAY
        price: Limit price ("0" for market orders)
        quantity: Number of shares, a multiple of the lot size
    """
    order = dict(locals())
    try:
        return await broker.simulate_order(order)
    except (PaytmError, ValueError) as e:
        return {"error": str(e)}


def serve(new_broker: PaytmBroker) -> None:
    """Run the server with this broker behind the tools."""
    global broker
    broker = new_broker
    logging.basicConfig(level=logging.INFO)  # to stderr: stdout carries the MCP protocol
    for name in ("httpx", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
    mcp.run()


if __name__ == "__main__":
    serve(broker)
