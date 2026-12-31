"""Option contract lookups used by the risk checks."""

import re

from odta.db.connection import get_db_connection

# What follows the underlying in an Angel One option symbol: expiry, strike, CE/PE.
# Example: RELIANCE + 27FEB26 + 3000 + CE
_CONTRACT = re.compile(r"^\d{2}[A-Z]{3}\d+(\.\d+)?(CE|PE)$")


def is_nifty_option(option_symbol: str) -> bool:
    symbol = option_symbol.upper()
    return symbol.startswith("NIFTY") and bool(_CONTRACT.match(symbol[len("NIFTY"):]))


def underlying_of(option_symbol: str) -> str | None:
    """Return the F&O stock or NIFTY behind an option symbol, or None if it has neither.

    This only reads the symbol. Whether the agent may trade it is decided in callbacks.py.

    Matching against fno_stocks is needed because a symbol cannot be split by
    pattern alone (360ONE contains digits) and a ticker can itself end in CE (RELIANCE).
    """
    option_symbol = option_symbol.upper()
    if is_nifty_option(option_symbol):
        return "NIFTY"
    rows = get_db_connection().execute("SELECT symbol FROM fno_stocks").fetchall()
    matches = [
        symbol
        for (symbol,) in rows
        if option_symbol.startswith(symbol.upper())
        and _CONTRACT.match(option_symbol[len(symbol):])
    ]
    return max(matches, key=len) if matches else None


def lot_size_of(option_symbol: str) -> int:
    """Return the contract's lot size in shares, or 0 if it is not known.

    NSE changes lot sizes from one expiry month to the next, so the month matters.
    fno_stocks.lot_size is used only if the stock has no monthly lot sizes at all.
    """
    underlying = underlying_of(option_symbol)
    if underlying is None:
        return 0
    expiry_month = option_symbol[len(underlying):].upper()[2:7]  # 24FEB26... -> FEB26
    conn = get_db_connection()
    lots = dict(
        conn.execute(
            "SELECT expiry_month, lot_size FROM fno_lots WHERE symbol = ?", [underlying]
        ).fetchall()
    )
    if lots:
        return lots.get(expiry_month, 0)
    row = conn.execute(
        "SELECT lot_size FROM fno_stocks WHERE symbol = ?", [underlying]
    ).fetchone()
    return int(row[0] or 0) if row else 0


def largest_lot_size() -> int:
    """Return the largest lot size in the database, or 0 if none is populated."""
    row = get_db_connection().execute(
        "SELECT MAX(lot_size) FROM "
        "(SELECT lot_size FROM fno_stocks UNION ALL SELECT lot_size FROM fno_lots)"
    ).fetchone()
    return int(row[0] or 0)


def stocks_named_in(text: str) -> list[str]:
    """The F&O stocks that a free text names in capitals, in order of appearance."""
    rows = get_db_connection().execute("SELECT symbol FROM fno_stocks").fetchall()
    known = {symbol for (symbol,) in rows}
    words = re.findall(r"[A-Z0-9&]+(?:-[A-Z0-9]+)*", text)
    return list(dict.fromkeys(w for w in words if w in known))
