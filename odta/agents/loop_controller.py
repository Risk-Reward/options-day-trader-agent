import asyncio
import logging
from datetime import datetime
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions

from odta.constants import (
    IST,
    StateKeys,
    DEFAULT_MONITORING_INTERVAL,
    OPEN_POSITION_MONITORING_INTERVAL,
    MARKET_OPEN,
    MARKET_CLOSE,
    SATURDAY,
    SUNDAY,
    parse_time_str,
)
from odta.models.config import GuardrailsConfig
from odta.risk.position_book import BrokerError

logger = logging.getLogger("odta")

# End the session when P&L stays unknown this many checks in a row.
MAX_FAILED_CHECKS = 3


class LoopController(BaseAgent):
    """Non-LLM agent that checks market hours and P&L limits.

    Runs BEFORE each trader iteration, so the trader never runs outside market hours
    or after a limit is hit. From the second iteration on, it sleeps first.
    """

    guardrails: GuardrailsConfig
    risk_manager: Any

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        delta: dict = {StateKeys.LOOP_STARTED: True}

        if state.get(StateKeys.LOOP_STARTED):
            await asyncio.sleep(self._sleep_seconds(state))

        reason = self._closed_reason(datetime.now(IST))
        if reason is None:
            self.risk_manager.reset_in_flight()
            try:
                await self.risk_manager.refresh(delta)
                delta[StateKeys.FAILED_CHECKS] = 0
                if delta[StateKeys.DAILY_PNL] <= -self.guardrails.max_daily_loss:
                    reason = "max_loss_breached"
            except BrokerError as e:
                failed = state.get(StateKeys.FAILED_CHECKS, 0) + 1
                delta[StateKeys.FAILED_CHECKS] = failed
                logger.warning("P&L check failed (%d in a row): %s", failed, e)
                if failed >= MAX_FAILED_CHECKS:
                    reason = "pnl_unavailable"

        if reason:
            delta[StateKeys.STOP_REASON] = reason
            delta[StateKeys.PHASE] = "eod"
        else:
            delta[StateKeys.PHASE] = "trading"

        yield Event(
            author=self.name,
            invocation_id=ctx.invocation_id,
            actions=EventActions(escalate=reason is not None, state_delta=delta),
        )

    def _closed_reason(self, now: datetime) -> str | None:
        if now.weekday() in (SATURDAY, SUNDAY):
            return "weekend"
        if now.time() < MARKET_OPEN:
            return "market_not_open"
        if now.time() > MARKET_CLOSE:
            return "market_closed"
        if now.strftime("%H:%M") >= self.guardrails.square_off_time:
            return "square_off_time"
        return None

    def _sleep_seconds(self, state) -> float:
        """Check more often with a position open, and never sleep past square-off."""
        # The count is stale after a failed check, so treat that as an open position.
        exposed = state.get(StateKeys.OPEN_POSITIONS_COUNT, 0) or state.get(
            StateKeys.FAILED_CHECKS, 0
        )
        interval = OPEN_POSITION_MONITORING_INTERVAL if exposed else DEFAULT_MONITORING_INTERVAL
        now = datetime.now(IST)
        square_off = IST.localize(
            datetime.combine(now.date(), parse_time_str(self.guardrails.square_off_time))
        )
        return max(0, min(interval, (square_off - now).total_seconds()))
