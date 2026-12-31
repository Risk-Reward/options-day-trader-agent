"""INDmoney MCP server: live prices, option chain, candle history, simulated orders.

The tools, the checks and the order simulation are those of the Paytm Money server. Only
the data comes from somewhere else, and candles are read from INDmoney, not recorded.
"""

import asyncio
from datetime import datetime, timedelta

from odta.broker.indmoney import session as ind_session
from odta.broker.indmoney.api import DataClient
from odta.broker.indmoney.instruments import load_master
from odta.broker.indmoney.session import IndmoneyError
from odta.broker.paytm import server as shared
from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN, SATURDAY

MAX_CANDLE_DAYS = 31
LATE_AFTER = timedelta(minutes=3)


class IndmoneyBroker(shared.PaytmBroker):
    name = "INDmoney"

    async def connect(self) -> None:
        async with self._lock:
            if self._quotes is None:
                token = ind_session.load()
                self._master = await asyncio.to_thread(load_master, token)
                self._quotes = DataClient(token)

    async def _watch(self, instrument) -> None:
        """Nothing to record: INDmoney has candle history."""

    async def candles(self, token: str, interval: str, start: str, end: str) -> dict:
        minutes, first, last = self._candle_request(interval, start, end)
        if last - first > timedelta(days=MAX_CANDLE_DAYS):
            raise IndmoneyError(f"Ask for at most {MAX_CANDLE_DAYS} days of candles.")
        await self.connect()
        instrument = self._master.by_token.get(token)
        if instrument is None:
            raise IndmoneyError(f"Unknown symboltoken {token}. Use search_scrip to find it.")
        now = datetime.now(IST)
        # The candle that starts at the end time is part of the answer.
        until = min(IST.localize(last) + timedelta(minutes=1), now)
        rows = await self._quotes.candles(token, minutes, IST.localize(first), until)

        length = timedelta(minutes=minutes)
        forming = rows[-1][0] if rows and now < rows[-1][0] + length else None
        notes = []
        if not rows:
            notes.append(f"INDmoney has no candles for {instrument.symbol} in this period.")
        elif (
            until == now
            and now.weekday() < SATURDAY
            and MARKET_OPEN <= now.time() < MARKET_CLOSE
            and now - rows[-1][0] > length + LATE_AFTER
        ):
            notes.append(
                f"The last candle is from {rows[-1][0].strftime('%d %b %H:%M')}. Either nothing "
                "traded since, or INDmoney's candles are late. Check get_ltp_data."
            )
        return {
            "status": True,
            "tradingsymbol": instrument.symbol,
            "data": [[self._label(row[0]), *row[1:]] for row in rows],
            "incomplete_candles": [],
            "forming_candle": self._label(forming) if forming else None,
            "notes": notes,
        }

    @staticmethod
    def _label(at: datetime) -> str:
        return at.strftime("%Y-%m-%dT%H:%M:%S+05:30")


if __name__ == "__main__":
    shared.serve(IndmoneyBroker())
