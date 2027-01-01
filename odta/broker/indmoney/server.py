"""INDmoney MCP server: live prices, option chain, candle history, simulated orders.

The tools, the checks and the order simulation are those of the Paytm Money server. Only
the data comes from somewhere else, and candles are read from INDmoney, not recorded.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from odta.broker.indmoney import session as ind_session
from odta.broker.indmoney.api import DataClient
from odta.broker.indmoney.instruments import load_master
from odta.broker.indmoney.session import IndmoneyError
from odta.broker.paytm import server as shared
from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN, SATURDAY

logger = logging.getLogger("odta.indmoney")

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

    async def chain(self, underlying: str, expiry: str, strikes: int) -> dict:
        """The shared chain. For NIFTY also the totals over every strike of that expiry."""
        found = await super().chain(underlying, expiry, strikes)
        if found["underlying"] == "NIFTY":
            try:
                found["all_strikes"] = await self._all_strikes(found["expiry"])
            except IndmoneyError as e:  # information only
                logger.warning("No totals for the whole NIFTY chain: %s", e)
        return found

    async def _all_strikes(self, expiry: str) -> dict | None:
        options = [o for o in self._master.options("NIFTY") if o.expiry.isoformat() == expiry]
        quotes = await self._quotes.quotes(options)
        oi = {"CE": {}, "PE": {}}
        for o in options:
            if quotes.get(o.token) and quotes[o.token]["oi"]:
                oi[o.option_type][o.strike] = quotes[o.token]["oi"]
        calls, puts = oi["CE"], oi["PE"]
        if not calls or not puts:
            return None
        return {
            "pcr": round(sum(puts.values()) / sum(calls.values()), 2),
            "largest_call_strike": max(calls, key=calls.get),
            "largest_put_strike": max(puts, key=puts.get),
        }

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

    async def build_up(self, underlyings: list[str]) -> dict:
        await self.connect()
        futures = {u: self._master.futures(u) for u in underlyings}
        options = {u: self._master.options(u) for u in underlyings}
        quotes = await self._quotes.quotes(
            [i for group in (*futures.values(), *options.values()) for i in group]
        )
        return {u: _build_up(futures[u], options[u], quotes) for u in underlyings}

    @staticmethod
    def _label(at: datetime) -> str:
        return at.strftime("%Y-%m-%dT%H:%M:%S+05:30")


def _build_up(futures: list, options: list, quotes: dict) -> dict:
    """Changes since yesterday's close. Contracts without a price or open interest are left out,
    and open interest is added over all expiries, so a rolled position does not count."""
    def known(instruments, side=None):
        rows = [quotes.get(i.token) for i in instruments if side in (None, i.option_type)]
        return [r for r in rows if r and r["oi"] is not None and r["change_oi"] is not None]

    near = quotes.get(futures[0].token) if futures else None
    before = near and near["ohlc"]["close"]
    rows, calls, puts = known(futures), known(options, "CE"), known(options, "PE")
    if not near or not before or not rows:
        return {"problem": "no futures price or open interest"}
    if not calls or not puts:
        return {"problem": "no option open interest"}
    total = {
        name: (sum(r["oi"] for r in part), sum(r["change_oi"] for r in part))
        for name, part in (("future", rows), ("call", calls), ("put", puts))
    }
    (oi, change), (call_oi, call_change), (put_oi, put_change) = total.values()
    nearest = min(i.expiry for i in options)
    largest = {
        side: max(
            (i for i in options if i.option_type == side and i.expiry == nearest),
            key=lambda i: (quotes.get(i.token) or {}).get("oi") or 0,
        ).strike
        for side in ("CE", "PE")
    }
    return {
        "future_price": near["last_price"],
        "future_change_percent": round(100 * (near["last_price"] / before - 1), 2),
        "future_oi": oi,
        "future_oi_change": change,
        "future_oi_change_percent": round(100 * change / (oi - change), 2) if oi != change else None,
        "call_oi_change": call_change,
        "put_oi_change": put_change,
        "pcr": round(put_oi / call_oi, 2) if call_oi else None,
        "largest_call_strike": largest["CE"],
        "largest_put_strike": largest["PE"],
    }


if __name__ == "__main__":
    shared.serve(IndmoneyBroker())
