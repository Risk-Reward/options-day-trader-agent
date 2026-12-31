"""Square-off agent - closes every open position after the trading loop."""

from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions

from odta.agents.messages import text_content
from odta.constants import StateKeys
from odta.risk.position_book import BrokerError


class SquareOffAgent(BaseAgent):
    """Non-LLM agent. Runs AFTER the trading loop, BEFORE the EOD agent."""

    book: Any
    nifty_signals: Any = None  # kept here for main.py, like the book

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        result = await self.book.square_off_all()

        if result["complete"]:
            summary = "All positions are closed."
        else:
            still_open = result["still_open"]
            names = "unknown" if still_open is None else ", ".join(still_open)
            summary = f"SQUARE-OFF INCOMPLETE. Still open: {names}. Close manually."

        state = {
            StateKeys.PHASE: "eod",
            StateKeys.STOP_REASON: ctx.session.state.get(StateKeys.STOP_REASON, "loop_ended"),
            StateKeys.SQUARE_OFF_RESULT: summary,
        }
        if result["still_open"] is not None:
            state[StateKeys.OPEN_POSITIONS_COUNT] = len(result["still_open"])
        try:
            state[StateKeys.DAILY_PNL] = await self.book.daily_pnl()
        except BrokerError:
            pass  # keep the last known P&L

        yield Event(
            author=self.name,
            invocation_id=ctx.invocation_id,
            content=text_content(summary),
            actions=EventActions(state_delta=state),
        )
