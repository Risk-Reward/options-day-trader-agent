"""Option contract lookups used by the risk checks."""

import re

from odta.db.connection import get_db_connection

# What follows the underlying in an Angel One option symbol: expiry, strike, CE/PE.
# Example: RELIANCE + 27FEB26 + 3000 + CE
_CONTRACT = re.compile(r"^\d{2}[A-Z]{3}\d+(\.\d+)?(CE|PE)$")


def underlying_of(option_symbol: str) -> str | None:
    """Return the F&O stock behind an option symbol, or None if it is not a stock option.

    Matching against fno_stocks is needed because a symbol cannot be split by
    pattern alone (360ONE contains digits) and a ticker can itself end in CE (RELIANCE).
    """
    option_symbol = option_symbol.upper()
    rows = get_db_connection().execute("SELECT symbol FROM fno_stocks").fetchall()
    matches = [
        symbol
        for (symbol,) in rows
        if option_symbol.startswith(symbol.upper())
        and _CONTRACT.match(option_symbol[len(symbol):])
    ]
    return max(matches, key=len) if matches else None


def lot_size_of(underlying: str) -> int:
    """Return the lot size in shares, or 0 if it is not populated."""
    row = get_db_connection().execute(
        "SELECT lot_size FROM fno_stocks WHERE symbol = ?", [underlying]
    ).fetchone()
    return int(row[0] or 0) if row else 0


def largest_lot_size() -> int:
    """Return the largest lot size in the database, or 0 if none is populated."""
    row = get_db_connection().execute("SELECT MAX(lot_size) FROM fno_stocks").fetchone()
    return int(row[0] or 0)
