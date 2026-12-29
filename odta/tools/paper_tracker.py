from datetime import datetime

from odta.constants import IST
from odta.db.connection import get_db_connection


def get_paper_positions() -> dict:
    """Get current paper trading positions and P&L.

    Use this instead of get_positions when in paper trading mode.
    Returns simulated positions tracked locally.

    Returns:
        dict with open positions, closed positions today, and total P&L
    """
    conn = get_db_connection()
    today = datetime.now(IST).date()

    open_positions = conn.execute(
        """
        SELECT symbol, option_symbol, transaction_type, quantity, entry_price, entry_time
        FROM paper_positions
        WHERE status = 'OPEN'
    """
    ).fetchall()

    closed_today = conn.execute(
        """
        SELECT symbol, option_symbol, entry_price, exit_price, quantity, pnl
        FROM paper_positions
        WHERE CAST(exit_time AS DATE) = ? AND status = 'CLOSED'
    """,
        [today],
    ).fetchall()

    total_pnl = sum(c[5] for c in closed_today if c[5]) if closed_today else 0

    return {
        "status": "success",
        "open_positions": [
            {
                "symbol": p[0], "option_symbol": p[1], "type": p[2],
                "qty": p[3], "entry_price": float(p[4]), "entry_time": str(p[5]),
            }
            for p in open_positions
        ],
        "closed_today": [
            {
                "symbol": c[0], "option_symbol": c[1], "entry": float(c[2]),
                "exit": float(c[3]), "qty": c[4], "pnl": float(c[5]),
            }
            for c in closed_today
        ],
        "open_count": len(open_positions),
        "realized_pnl": float(total_pnl),
    }


def record_paper_trade(
    symbol: str,
    option_symbol: str,
    transaction_type: str,
    quantity: int,
    price: float,
    action: str,
    symbol_token: str = "",
) -> dict:
    """Record a paper trade entry or exit.

    Called by the risk manager when place_order succeeds in paper mode.

    Args:
        symbol: Stock symbol.
        option_symbol: Full option symbol.
        transaction_type: BUY or SELL.
        quantity: Number of shares.
        price: Execution price.
        action: "ENTRY" or "EXIT"
        symbol_token: Broker token of the option, used to look up its price.

    Returns:
        dict with status
    """
    conn = get_db_connection()
    now = datetime.now(IST).replace(tzinfo=None)

    if action == "ENTRY":
        conn.execute(
            """
            INSERT INTO paper_positions
            (trade_date, symbol, option_symbol, transaction_type, quantity, entry_price, entry_time, symbol_token, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')
        """,
            [
                now.date(), symbol, option_symbol,
                transaction_type, quantity, price, now, symbol_token,
            ],
        )
    elif action == "EXIT":
        position = conn.execute(
            """
            SELECT id, entry_price, quantity FROM paper_positions
            WHERE option_symbol = ? AND status = 'OPEN'
            ORDER BY entry_time DESC LIMIT 1
        """,
            [option_symbol],
        ).fetchone()

        if not position:
            return {"status": "error", "reason": f"No open position in {option_symbol}"}
        # Convert Decimal to float to avoid type errors
        entry_price = float(position[1])
        quantity = float(position[2])
        pnl = (price - entry_price) * quantity
        conn.execute(
            """
            UPDATE paper_positions SET exit_price = ?, exit_time = ?, status = 'CLOSED', pnl = ?
            WHERE id = ?
        """,
            [price, now, pnl, position[0]],
        )

    return {"status": "success", "action": action}
