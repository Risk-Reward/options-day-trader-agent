"""Positions and P&L, read from the source of truth rather than from the LLM.

Paper mode: the paper_positions table, marked to the broker's last traded price.
Live mode: the broker's position and order books.
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime

from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN, SATURDAY
from odta.db.connection import get_db_connection
from odta.risk.instruments import is_nifty_option, underlying_of
from odta.tools.paper_tracker import current_stop, record_paper_trade, set_stop_loss

logger = logging.getLogger("odta")

FINISHED_ORDER_STATUSES = {"complete", "rejected", "cancelled"}
SQUARE_OFF_ATTEMPTS = 3
SQUARE_OFF_RETRY_SECONDS = 5


class BrokerError(Exception):
    """The broker returned an error, or data that cannot be used."""


@dataclass
class OpenPosition:
    option_symbol: str
    symbol_token: str
    quantity: int
    entry_price: float = 0.0


def parse_tool_response(response) -> dict:
    """Unwrap an MCP tool result into the dict that the broker server returned."""
    if isinstance(response, dict) and "content" in response:
        try:
            response = json.loads(response["content"][0]["text"])
        except (IndexError, KeyError, TypeError, ValueError) as e:
            raise BrokerError(f"Unreadable broker response: {response}") from e
    if not isinstance(response, dict):
        raise BrokerError(f"Unexpected broker response: {response}")
    if response.get("error") or response.get("status") is False:
        raise BrokerError(str(response.get("error") or response.get("message")))
    return response


class PositionBook:
    def __init__(self, broker_tools, mode: str):
        self._broker_tools = broker_tools
        self._tools = None
        self.is_paper = mode == "paper"

    @property
    def is_connected(self) -> bool:
        return self._tools is not None

    async def connect(self) -> None:
        """Start the broker server, if it is not running yet."""
        if self._tools is None:
            try:
                self._tools = {t.name: t for t in await self._broker_tools.get_tools()}
            except Exception as e:
                raise BrokerError(f"Cannot connect to the broker: {e}") from e

    async def call(self, tool_name: str, **args) -> dict:
        """Call a broker tool directly, without going through the LLM."""
        await self.connect()
        try:
            response = await self._tools[tool_name].run_async(args=args, tool_context=None)
        except Exception as e:
            raise BrokerError(f"{tool_name} failed: {e}") from e
        return parse_tool_response(response)

    async def last_price(self, option_symbol: str, symbol_token: str) -> float:
        response = await self.call(
            "get_ltp_data",
            exchange="NFO",
            tradingsymbol=option_symbol,
            symboltoken=symbol_token,
        )
        try:
            price = float(response["data"]["ltp"])
        except (KeyError, TypeError, ValueError) as e:
            raise BrokerError(f"No last price for {option_symbol}") from e
        if price <= 0:
            raise BrokerError(f"No last price for {option_symbol}")
        return price

    async def open_positions(self) -> list[OpenPosition]:
        """Open option positions. Needs no prices, so exits work when quotes fail."""
        if self.is_paper:
            rows = get_db_connection().execute(
                """
                SELECT option_symbol, symbol_token, quantity, entry_price
                FROM paper_positions WHERE status = 'OPEN' ORDER BY id
                """
            ).fetchall()
            return [OpenPosition(r[0], r[1] or "", int(r[2]), float(r[3])) for r in rows]
        return [
            OpenPosition(p["tradingsymbol"], p["symboltoken"], int(p["netqty"]))
            for p in await self._live_positions()
            if int(p["netqty"]) != 0
        ]

    async def daily_pnl(self) -> float:
        """Today's realized plus unrealized P&L. Raises BrokerError if it is unknown."""
        if not self.is_paper:
            try:
                return sum(float(p["pnl"]) for p in await self._live_positions())
            except (KeyError, TypeError, ValueError) as e:
                raise BrokerError("Broker positions carry no usable P&L") from e

        realized = get_db_connection().execute(
            "SELECT COALESCE(SUM(pnl), 0) FROM paper_positions "
            "WHERE status = 'CLOSED' AND CAST(exit_time AS DATE) = ?",
            [datetime.now(IST).date()],
        ).fetchone()[0]
        total = float(realized)
        for p in await self.open_positions():
            price = await self.last_price(p.option_symbol, p.symbol_token)
            total += (price - p.entry_price) * p.quantity
        return total

    async def pending_orders(self) -> list[dict]:
        """Resting option orders. Paper orders fill or fail at once, so none rest."""
        if self.is_paper:
            return []
        response = await self.call("get_order_book")
        return [
            o
            for o in response.get("data") or []
            if self._is_agent_instrument(o)
            and str(o.get("status", "")).lower() not in FINISHED_ORDER_STATUSES
        ]

    async def _live_positions(self) -> list[dict]:
        response = await self.call("get_positions")
        return [p for p in response.get("data") or [] if self._is_agent_instrument(p)]

    @staticmethod
    def _is_agent_instrument(row: dict) -> bool:
        """Intraday stock options are the only thing this agent trades in live mode."""
        return (
            row.get("exchange") == "NFO"
            and row.get("producttype") == "INTRADAY"
            and underlying_of(row.get("tradingsymbol", "")) is not None
            and not is_nifty_option(row["tradingsymbol"])
        )

    async def paper_fill(
        self, args: dict, stop_loss: float | None = None, max_loss: float | None = None
    ) -> dict:
        """Simulate an order at the last traded price and record it.

        With stop_loss, a buy gets its stop in the same step, so that it never exists without
        one. The stop is raised if the position could otherwise lose more than max_loss there.
        """
        symbol = args["tradingsymbol"]
        side = args["transactiontype"].upper()
        quantity = int(args["quantity"])
        price = await self.last_price(symbol, args["symboltoken"])

        if args["ordertype"].upper() == "LIMIT":
            limit = float(args["price"])
            if (side == "BUY" and limit < price) or (side == "SELL" and limit > price):
                return {
                    "status": "NOT_FILLED",
                    "reason": f"Limit {limit} is away from the last price {price}. "
                    "Paper orders do not rest: place it again if you still want it.",
                }

        if stop_loss is not None:
            if max_loss is not None:
                stop_loss = max(stop_loss, round(price - max_loss / quantity, 2))
            if price <= stop_loss:
                return {
                    "status": "NOT_FILLED",
                    "reason": f"The last price {price} is already at the stop-loss {stop_loss}.",
                }

        # Nothing below waits, so no other task sees a position without its stop.
        result = record_paper_trade(
            symbol=underlying_of(symbol) or symbol,
            option_symbol=symbol,
            transaction_type=side,
            quantity=quantity,
            price=price,
            action="ENTRY" if side == "BUY" else "EXIT",
            symbol_token=args["symboltoken"],
        )
        if result["status"] != "success":
            return result
        fill = {
            "status": "PAPER_FILLED",
            "tradingsymbol": symbol,
            "transactiontype": side,
            "quantity": quantity,
            "fill_price": price,
        }
        if side == "BUY" and stop_loss is not None:
            set_stop_loss(symbol, stop_loss)
            fill["stop_loss"] = stop_loss
        elif side == "BUY":
            fill["next_step"] = "Call set_stop_loss now with your stop level for this option."
        return fill

    async def exit_if_stopped(self, position: OpenPosition) -> dict | None:
        """Sell a paper position whose last price is at or below its stop-loss."""
        if not self.is_paper:
            raise ValueError("Automatic stop exits are for paper mode only.")
        if current_stop(position.option_symbol) is None:
            return None
        price = await self.last_price(position.option_symbol, position.symbol_token)
        # Read the stop after the wait: the agent may have sold or moved it meanwhile.
        # Nothing below waits, so the position cannot change before the sale is recorded.
        stop = current_stop(position.option_symbol)
        if stop is None or price > stop:
            return None
        # The fill is the price seen, which can be below the stop, as in a real market.
        self._record_exit(position, price, "stop_loss")
        return {"option_symbol": position.option_symbol, "price": price, "stop_loss": stop}

    async def exit_on_signal(self, position: OpenPosition) -> bool:
        """Sell a paper position whose signal is over. False if it was sold meanwhile."""
        if not self.is_paper:
            raise ValueError("Automatic exits are for paper mode only.")
        price = await self.last_price(position.option_symbol, position.symbol_token)
        return self._record_exit(position, price, "signal_exit")

    @staticmethod
    def _record_exit(position: OpenPosition, price: float, reason: str) -> bool:
        result = record_paper_trade(
            symbol=underlying_of(position.option_symbol) or position.option_symbol,
            option_symbol=position.option_symbol,
            transaction_type="SELL",
            quantity=position.quantity,
            price=price,
            action="EXIT",
            exit_reason=reason,
        )
        return result["status"] == "success"

    async def square_off_all(self) -> dict:
        """Close every open position, without the LLM. Returns what was left open."""
        now = datetime.now(IST)
        market_open = (
            now.weekday() < SATURDAY and MARKET_OPEN <= now.time() <= MARKET_CLOSE
        )
        errors: list[str] = []
        remaining: list[str] | None = None

        for attempt in range(SQUARE_OFF_ATTEMPTS):
            if attempt:
                await asyncio.sleep(SQUARE_OFF_RETRY_SECONDS)
            errors = []
            try:
                if market_open:
                    # A resting order could fill later and reopen or reverse a position.
                    for order in await self.pending_orders():
                        await self.call(
                            "cancel_order",
                            order_id=order["orderid"],
                            variety=order.get("variety", "NORMAL"),
                        )
                positions = await self.open_positions()
                remaining = [p.option_symbol for p in positions]
            except BrokerError as e:
                errors.append(str(e))
                continue

            if not positions or not market_open:
                break
            for position in positions:
                try:
                    await self._close(position)
                except BrokerError as e:
                    errors.append(f"{position.option_symbol}: {e}")

            if self.is_paper:
                remaining = [p.option_symbol for p in await self.open_positions()]
                if not remaining:
                    break
        else:
            # Live orders fill asynchronously, so read the book once more.
            try:
                remaining = [p.option_symbol for p in await self.open_positions()]
            except BrokerError as e:
                errors.append(str(e))

        complete = remaining == []
        if not complete:
            logger.critical(
                "SQUARE-OFF INCOMPLETE. Still open: %s. Errors: %s. Close manually.",
                "unknown" if remaining is None else remaining,
                errors,
            )
        return {"complete": complete, "still_open": remaining, "errors": errors}

    async def _close(self, position: OpenPosition) -> None:
        order = {
            "variety": "NORMAL",
            "tradingsymbol": position.option_symbol,
            "symboltoken": position.symbol_token,
            "transactiontype": "SELL" if position.quantity > 0 else "BUY",
            "exchange": "NFO",
            "ordertype": "MARKET",
            "producttype": "INTRADAY",
            "duration": "DAY",
            "price": "0",
            "quantity": str(abs(position.quantity)),
        }
        if self.is_paper:
            await self.paper_fill(order)
        else:
            await self.call("place_order", **order)
