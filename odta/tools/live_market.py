"""Live index, India VIX and market breadth values from NSE's own MCP server.

The server covers the cash market only. It has no option prices or open interest: those
come from the broker. It needs no key.
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from odta.constants import IST

logger = logging.getLogger("odta")

NSE_LIVE_URL = "https://mcp.nseindia.in/cmmkt/mcp"
# NSE took 7 to 36 seconds to answer when measured during market hours.
TIMEOUT_SECONDS = 30
# NSE updates the feed every minute. Older values are withheld, not passed on as live.
MAX_AGE = timedelta(minutes=5)

INDICES_TOOL = "cm_get_live_indices"
WRAP_TOOL = "cm_get_market_wrap"

INDICES = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"}
INDEX_FIELDS = ("last", "previousClose", "percChange", "open", "high", "low")


async def _call(session: ClientSession, tool: str, args: dict) -> dict:
    result = await session.call_tool(tool, args)
    text = "".join(c.text for c in result.content if c.type == "text")
    if result.isError:
        raise ValueError(f"{tool}: {text[:200]}")
    return json.loads(text)


async def _fetch() -> tuple[dict, dict]:
    """Return the index values and the market wrap. The wrap is empty if only it failed."""
    got: dict[str, dict] = {}

    async def get(session: ClientSession, tool: str, args: dict) -> None:
        got[tool] = await _call(session, tool, args)

    error: BaseException | None = None
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            async with streamable_http_client(NSE_LIVE_URL) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    results = await asyncio.gather(
                        get(session, INDICES_TOOL, {"group": "derivatives", "nameFilter": ""}),
                        get(session, WRAP_TOOL, {}),
                        return_exceptions=True,
                    )
                    error = next((r for r in results if r is not None), None)
    except Exception as e:
        error = e
    if INDICES_TOOL not in got:
        raise error or ValueError("NSE sent no index values")
    if error:
        logger.warning("NSE sent only part of the live market data: %r", error)
    return got[INDICES_TOOL], got.get(WRAP_TOOL, {})


def _nse_time(value: str) -> datetime:
    return IST.localize(datetime.strptime(value, "%d-%b-%Y %H:%M:%S"))


def _is_live(as_of: datetime) -> bool:
    return abs(datetime.now(IST) - as_of) <= MAX_AGE


def _summary(indices: dict, wrap: dict) -> dict:
    as_of = min(_nse_time(part["nseTimestamp"]) for part in (indices, wrap) if part)
    if not _is_live(as_of):
        return {
            "status": "error",
            "reason": f"NSE's latest values are from {as_of:%d-%b-%Y %H:%M} IST, so they are not live.",
        }

    by_name = {row["indexName"]: row for row in indices["indices"]["derivatives"]}
    result = {
        "status": "success",
        "as_of": f"{as_of:%H:%M} IST",
        # A field that NSE has not published is left out, never reported as zero.
        "indices": {
            name: {f: by_name[nse][f] for f in INDEX_FIELDS if f in by_name[nse]}
            for name, nse in INDICES.items()
            if nse in by_name
        },
    }
    if vix := wrap.get("vix"):
        result["india_vix"] = {"last": vix["last"], "percChange": vix["percChange"]}
    if sectors := wrap.get("sectoral"):
        result["sectors"] = {
            side: [{"name": s["name"], "percChange": s["percChange"]} for s in sectors[side]]
            for side in ("gainers", "losers")
        }
    # Stock counts come from a separate feed, with its own time.
    stocks = wrap.get("stocks")
    if stocks and _is_live(datetime.fromisoformat(stocks["updatedAt"])):
        result["breadth"] = {k: stocks[k] for k in ("advanced", "declined", "unchanged")}
    if warnings := [w for w in (indices.get("warning"), wrap.get("warning")) if w]:
        result["warnings"] = warnings
    return result


async def get_live_market() -> dict:
    """Get today's live market direction from NSE: NIFTY, BANKNIFTY, India VIX and breadth.

    Use it for the market as it is now. get_market_regime uses daily closes only, so it does
    not include today's move. It has no option prices or open interest.

    Returns:
        dict with as_of, indices (last, previousClose, percChange, open, high, low),
        india_vix, sectors (top gainers and losers) and breadth (stocks advanced, declined).
        A missing part has no live data. status is "error" if NSE is unreachable or its
        data is old.
    """
    try:
        return _summary(*await _fetch())
    except Exception as e:  # Market context must never stop the trading loop.
        logger.warning("NSE live market data is not available: %r", e)
        return {"status": "error", "reason": "NSE live market data is not available right now."}
