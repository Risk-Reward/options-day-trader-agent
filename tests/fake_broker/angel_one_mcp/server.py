"""Offline stand-in for the Angel One MCP server. It copies its dry-run answers."""

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("fake-angel-one")


@mcp.tool()
async def get_ltp_data(exchange: str, tradingsymbol: str, symboltoken: str) -> dict:
    price = float(Path(os.environ["FAKE_BROKER_PRICE_FILE"]).read_text())
    return {"status": True, "data": {"tradingsymbol": tradingsymbol, "ltp": price}}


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
    limit = int(os.environ["MAX_ORDER_QUANTITY"])
    if int(quantity) > limit:
        return {"error": f"Order quantity {quantity} exceeds maximum allowed {limit}"}
    assert os.environ["DRY_RUN_MODE"] == "true"
    return {"status": "dry_run", "message": "Order would be placed"}


if __name__ == "__main__":
    mcp.run()
