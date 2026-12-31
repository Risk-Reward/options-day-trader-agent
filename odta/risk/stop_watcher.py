"""Sells a paper position when its option trades at or below the recorded stop-loss.

It runs next to the agent, so an exit does not wait for the trader's next turn, which can be a
minute or more away. Paper mode only: it records a simulated sale and sends no order.
"""

import asyncio
import logging
from datetime import datetime

from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN, SATURDAY
from odta.risk.position_book import BrokerError

logger = logging.getLogger("odta")

CHECK_SECONDS = 10


class StopWatcher:
    def __init__(self, book, check_seconds: float = CHECK_SECONDS):
        if not book.is_paper:
            raise ValueError("Automatic stop exits are for paper mode only.")
        self._book = book
        self._check_seconds = check_seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await self.check()
            except Exception:
                logger.exception("Stop-loss check failed, trying again")
            await asyncio.sleep(self._check_seconds)

    async def check(self) -> list[dict]:
        """Sell every position that is at or below its stop. Returns the sales."""
        now = datetime.now(IST)
        if now.weekday() >= SATURDAY or not MARKET_OPEN <= now.time() < MARKET_CLOSE:
            return []  # outside market hours the last price is old
        # The agent opens the broker connection. Opening it here could tie it to this task.
        if not self._book.is_connected:
            return []
        sales = []
        for position in await self._book.open_positions():
            try:
                sale = await self._book.exit_if_stopped(position)
            except BrokerError as e:
                logger.warning("Cannot check the stop of %s: %s", position.option_symbol, e)
                continue
            if sale:
                sales.append(sale)
                text = (
                    f"{sale['option_symbol']} sold at {sale['price']:,.2f}, "
                    f"stop {sale['stop_loss']:,.2f}"
                )
                logger.warning("STOP-LOSS HIT. %s", text)
                print(f"\n*** STOP-LOSS HIT *** {text}\n")
        return sales
