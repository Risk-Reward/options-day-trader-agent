import logging
from datetime import datetime

from odta.constants import IST, StateKeys
from odta.db.connection import get_db_connection
from odta.models.config import GuardrailsConfig
from odta.risk.instruments import is_nifty_option, lot_size_of, underlying_of
from odta.risk.position_book import BrokerError, PositionBook, parse_tool_response

logger = logging.getLogger("odta")

ORDER_TOOLS = {"place_order", "modify_order"}

# These act outside the checks below: a GTT rule fires later with no check at all,
# and converting a position to carry-forward would escape the square-off.
BLOCKED_TOOLS = {"create_gtt_rule", "convert_position"}


def _reject(reason: str) -> dict:
    return {"status": "REJECTED", "reason": reason}


class RiskManager:
    """Enforces the guardrails on every order the LLM tries to place.

    before_tool returns None to allow a call, or a dict to reject it. ADK then skips
    the tool, and the LLM sees the dict as the result.
    """

    def __init__(
        self,
        book: PositionBook,
        guardrails: GuardrailsConfig,
        nifty_only: bool = False,
        nifty_signals=None,
    ):
        """nifty_only: buy NIFTY options and nothing else, and only what nifty_signals allows.
        Without nifty_signals, no NIFTY option can be bought."""
        if nifty_only and not book.is_paper:
            raise ValueError("NIFTY options are for paper mode only.")
        self._book = book
        self._guardrails = guardrails
        self._nifty_only = nifty_only
        self._nifty_signals = nifty_signals
        self._used_signals: set[str] = set()
        # Orders allowed but not yet answered, by function call id. ADK runs the tool
        # calls of one LLM turn in parallel, so each check must see the others.
        self._in_flight: dict[str, tuple[str, str]] = {}

    def reset_in_flight(self) -> None:
        """Forget orders whose tool call raised. Call only when no tool is running."""
        self._in_flight.clear()

    async def before_tool(self, tool, args: dict, tool_context) -> dict | None:
        if tool.name in BLOCKED_TOOLS:
            return _reject(f"{tool.name} is not allowed: it would bypass the risk limits.")
        if tool.name not in ORDER_TOOLS:
            return None
        if tool.name == "modify_order" and self._book.is_paper:
            return _reject("Paper orders fill or fail at once, so there is none to modify.")

        rejection = self._check_contract(args)
        if rejection:
            return rejection

        # Reserve before the first await, so that a parallel order sees this one.
        call_id = tool_context.function_call_id
        symbol = args["tradingsymbol"].upper()
        side = args["transactiontype"].upper()
        if any(s == symbol for s, _ in self._in_flight.values()):
            return _reject(f"Another order for {symbol} is already being placed.")
        self._in_flight[call_id] = (symbol, side)

        allowed = False
        try:
            if side == "SELL":
                rejection = await self._check_exit(symbol, args)
            else:
                rejection = await self._check_entry(tool.name, call_id, symbol, args, tool_context)
            allowed = rejection is None
            return rejection
        except BrokerError as e:
            return _reject(f"Cannot verify risk limits: {e}")
        finally:
            if not allowed:
                self._in_flight.pop(call_id, None)

    async def after_tool(self, tool, args: dict, tool_context, tool_response) -> dict | None:
        """Record paper fills, and refresh the P&L and position count."""
        # ADK also calls this for rejected calls, which hold no reservation.
        if tool.name not in ORDER_TOOLS or tool_context.function_call_id not in self._in_flight:
            return None

        result = None
        try:
            if self._book.is_paper:
                parse_tool_response(tool_response)
                buying = args["transactiontype"].upper() == "BUY"
                signal = self._signal_for(args["tradingsymbol"]) if buying else None
                if self._nifty_only and buying and signal is None:
                    raise BrokerError("The signal is no longer valid.")
                stop = signal["stop_premium"] if signal else None
                result = await self._book.paper_fill(
                    args, stop, self._guardrails.max_daily_loss if signal else None
                )
                if signal and result["status"] == "PAPER_FILLED":
                    self._used_signals.add(signal["id"])
        except BrokerError as e:
            result = {"status": "NOT_FILLED", "reason": str(e)}
        finally:
            self._in_flight.pop(tool_context.function_call_id, None)

        try:
            await self.refresh(tool_context.state)
        except BrokerError as e:
            logger.warning("P&L refresh after order failed: %s", e)
        return result

    async def refresh(self, state) -> None:
        """Write the current position count and P&L to session state."""
        state[StateKeys.OPEN_POSITIONS_COUNT] = len(await self._book.open_positions())
        state[StateKeys.DAILY_PNL] = await self._book.daily_pnl()

    def _is_tradable(self, symbol: str, args: dict) -> bool:
        if underlying_of(symbol) is None:
            return False
        # A paper position of the other kind, left from before a config change, can be closed.
        if self._book.is_paper and str(args.get("transactiontype", "")).upper() == "SELL":
            return True
        return is_nifty_option(symbol) == self._nifty_only

    def _check_contract(self, args: dict) -> dict | None:
        """Checks that need only the order itself. They apply to entries and exits."""
        symbol = args.get("tradingsymbol", "")
        if not self._is_tradable(symbol, args):
            if self._nifty_only:
                return _reject(
                    f"{symbol or 'no symbol'} REJECTED: only NIFTY index options can be traded. "
                    "Use an option_symbol from get_nifty_signal."
                )
            return _reject(
                f"EQUITY ORDER REJECTED: {symbol or 'no symbol'}. "
                "This system ONLY trades stock OPTIONS (CE/PE contracts). "
                "Use search_scrip on NFO to find option contracts for the underlying stock."
            )

        required = {
            "exchange": ("NFO",),
            "producttype": ("INTRADAY",),
            "variety": ("NORMAL",),
            "ordertype": ("MARKET", "LIMIT"),
            "transactiontype": ("BUY", "SELL"),
        }
        for name, allowed in required.items():
            if str(args.get(name, "")).upper() not in allowed:
                return _reject(f"{name} must be {' or '.join(allowed)}.")

        lot_size = lot_size_of(symbol)
        if lot_size <= 0:
            return _reject(
                f"The lot size of {symbol} is not known. Pick another expiry or stock."
            )
        try:
            quantity = int(args.get("quantity", 0))
        except (TypeError, ValueError):
            quantity = 0
        if quantity <= 0 or quantity % lot_size:
            return _reject(
                f"Quantity is in shares and must be a multiple of the lot size ({lot_size})."
            )
        return None

    async def _check_exit(self, symbol: str, args: dict) -> dict | None:
        """A sell must close exactly what is held. No limit may block it."""
        held = sum(
            p.quantity
            for p in await self._book.open_positions()
            if p.option_symbol.upper() == symbol
        )
        if held <= 0:
            return _reject(f"No open position in {symbol}. Selling options to open is not allowed.")
        if int(args["quantity"]) != held:
            return _reject(f"Close the full position: sell {held}.")
        return await self._check_no_pending(symbol, args)

    async def _check_entry(
        self, tool_name: str, call_id: str, symbol: str, args: dict, tool_context
    ) -> dict | None:
        limits = self._guardrails
        underlying = underlying_of(symbol)

        if datetime.now(IST).strftime("%H:%M") >= limits.square_off_time:
            return _reject(
                f"Past square-off time ({limits.square_off_time}). No new BUY orders allowed."
            )
        if self._nifty_only and self._signal_for(symbol) is None:
            return _reject(
                f"No current signal for {symbol}. NIFTY options can be bought only within a few "
                "minutes of an ENTER from get_nifty_signal, once per signal."
            )
        if _is_banned(underlying):
            return _reject(f"{underlying} is in the F&O ban list. Cannot trade banned securities.")

        max_quantity = lot_size_of(symbol) * limits.max_lots_per_order
        if int(args["quantity"]) > max_quantity:
            return _reject(
                f"Max {limits.max_lots_per_order} lot(s) per order: {max_quantity} shares."
            )

        await self.refresh(tool_context.state)
        daily_pnl = tool_context.state[StateKeys.DAILY_PNL]
        if daily_pnl <= -limits.max_daily_loss:
            return _reject(
                f"Daily loss limit (Rs {limits.max_daily_loss}) breached. "
                f"Current P&L: Rs {daily_pnl:.0f}. No new positions allowed."
            )

        rejection = await self._check_no_pending(symbol, args)
        if rejection:
            return rejection

        # Count these before reading positions, so that an order filling meanwhile is not missed.
        other_buys = [
            s for i, (s, side) in self._in_flight.items() if i != call_id and side == "BUY"
        ]
        positions = await self._book.open_positions()
        if any(p.option_symbol.upper() == symbol for p in positions):
            return _reject(f"{symbol} is already open. Adding to a position is not allowed.")

        if tool_name == "place_order":
            pending = [
                o
                for o in await self._book.pending_orders()
                if str(o.get("transactiontype", "")).upper() == "BUY"
            ]
            if len(positions) + len(pending) + len(other_buys) >= limits.max_open_positions:
                return _reject(
                    f"Max positions ({limits.max_open_positions}) already open. "
                    "Close an existing position first."
                )
        return None

    def has_unused_signal(self) -> bool:
        signals = self._nifty_signals.entries() if self._nifty_signals else []
        return any(s["id"] not in self._used_signals for s in signals)

    def _signal_for(self, symbol: str) -> dict | None:
        """The signal that allows this entry, unless it was used already."""
        signals = self._nifty_signals.entries() if self._nifty_signals else []
        return next(
            (
                s for s in signals
                if s["option_symbol"] == symbol.upper() and s["id"] not in self._used_signals
            ),
            None,
        )

    async def _check_no_pending(self, symbol: str, args: dict) -> dict | None:
        """Two resting orders on one contract could both fill."""
        for order in await self._book.pending_orders():
            if (
                order.get("tradingsymbol", "").upper() == symbol
                and order.get("orderid") != args.get("orderid")
            ):
                return _reject(f"An order for {symbol} is already pending. Cancel it first.")
        return None


def _is_banned(underlying: str) -> bool:
    """Check if a stock is in today's ban list."""
    row = get_db_connection().execute(
        "SELECT 1 FROM ban_list WHERE UPPER(symbol) = ? AND ban_date = ?",
        [underlying.upper(), datetime.now(IST).date()],
    ).fetchone()
    return row is not None
