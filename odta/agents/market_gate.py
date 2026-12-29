"""Market Gate Agent - Prevents trading loop from starting outside market hours."""

import asyncio
import logging
from datetime import datetime
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event

from odta.agents.messages import text_content
from odta.constants import (
    IST,
    MARKET_OPEN,
    MARKET_CLOSE,
    SATURDAY,
    SUNDAY,
)
from odta.risk.position_book import BrokerError

logger = logging.getLogger("odta")


class MarketGateAgent(BaseAgent):
    """Non-LLM agent that waits for market to open before allowing trading loop.

    Runs AFTER pre-market pipeline, BEFORE trading loop.
    Sleeps until market opens (9:15 AM), then allows execution to proceed.
    If market is closed or it's weekend, it returns at once. SequentialAgent ignores
    escalate, so the loop controller is what keeps the trader from running then.

    It connects to the broker before it waits, because the Paytm Money connection records
    its own candles and must be listening when the market opens.
    """

    book: Any = None

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        now = datetime.now(IST)
        current_time_obj = now.time()
        current_weekday = now.weekday()

        # Check 1: Weekend - Skip trading entirely
        if current_weekday in (SATURDAY, SUNDAY):
            yield Event(
                author=self.name,
                content=text_content("Weekend detected. Skipping trading session."),
            )
            return

        # Check 2: After market close - Skip trading
        if current_time_obj > MARKET_CLOSE:
            yield Event(
                author=self.name,
                content=text_content(f"Market closed (current time: {now.strftime('%H:%M')} > 15:30). Skipping trading session."),
            )
            return

        if self.book is not None:
            try:
                await self.book.connect()
            except BrokerError as e:
                logger.warning("Broker connection failed, the trading loop will retry: %s", e)

        # Check 3: Before market open - Wait
        if current_time_obj < MARKET_OPEN:
            now = datetime.now(IST)  # connecting took some time
            seconds_until_open = max(0, (
                datetime.combine(now.date(), MARKET_OPEN) -
                datetime.combine(now.date(), now.time())
            ).total_seconds())

            yield Event(
                author=self.name,
                content=text_content(f"Market opens at 09:15. Current time: {now.strftime('%H:%M')}. "
                        f"Waiting {int(seconds_until_open)} seconds..."),
            )

            # Sleep until market opens
            await asyncio.sleep(seconds_until_open)

            yield Event(
                author=self.name,
                content=text_content("Market is now open. Proceeding to trading loop."),
            )
        else:
            # Market is already open
            yield Event(
                author=self.name,
                content=text_content(f"Market is open (current time: {now.strftime('%H:%M')}). Proceeding to trading loop."),
            )
