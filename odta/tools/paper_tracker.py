from datetime import datetime

from odta.constants import IST
from odta.db.connection import get_db_connection


def _number(value) -> float | None:
    return None if value is None else float(value)


def get_paper_positions() -> dict:
    """Get current paper trading positions and P&L.

    Use this instead of get_positions when in paper trading mode.
    Returns simulated positions tracked locally.

    Returns:
        dict with open positions (with their stop-loss and target, null if not set),
        closed positions today, and total P&L
    """
    conn = get_db_connection()
    today = datetime.now(IST).date()

    open_positions = conn.execute(
        """
        SELECT symbol, option_symbol, transaction_type, quantity, entry_price, entry_time,
               s.stop_loss, s.target
        FROM paper_positions p
        LEFT JOIN (
            SELECT position_id, stop_loss, target FROM paper_stops
            QUALIFY row_number() OVER (PARTITION BY position_id ORDER BY id DESC) = 1
        ) s ON s.position_id = p.id
        WHERE status = 'OPEN'
    """
    ).fetchall()

    closed_today = conn.execute(
        """
        SELECT symbol, option_symbol, entry_price, exit_price, quantity, pnl, exit_reason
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
                "stop_loss": _number(p[6]), "target": _number(p[7]),
            }
            for p in open_positions
        ],
        "closed_today": [
            {
                "symbol": c[0], "option_symbol": c[1], "entry": float(c[2]),
                "exit": float(c[3]), "qty": c[4], "pnl": float(c[5]),
                "exit_reason": c[6],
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
    exit_reason: str | None = None,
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
        exit_reason: "stop_loss" if the system sold at the stop.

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
            UPDATE paper_positions SET exit_price = ?, exit_time = ?, status = 'CLOSED', pnl = ?,
                exit_reason = ?
            WHERE id = ?
        """,
            [price, now, pnl, exit_reason, position[0]],
        )

    return {"status": "success", "action": action}


def set_stop_loss(option_symbol: str, stop_loss: float, target: float = 0) -> dict:
    """Record the stop-loss level of an open paper position, and mark it on the live chart.

    Call it right after a BUY fills, and again each time you move the stop. The system
    checks the option's price about every 10 seconds and sells the position when it is at or
    below the level. The fill can be below the level if the price falls fast.

    Args:
        option_symbol: Option symbol of the open position.
        stop_loss: Option premium at which you will exit, not a price of the stock.
        target: Option premium at which you will take profit. 0 if there is none.

    Returns:
        dict with status
    """
    conn = get_db_connection()
    position = conn.execute(
        """
        SELECT id FROM paper_positions
        WHERE UPPER(option_symbol) = ? AND status = 'OPEN' ORDER BY id DESC LIMIT 1
        """,
        [option_symbol.strip().upper()],
    ).fetchone()
    if not position:
        return {"status": "error", "reason": f"No open position in {option_symbol}"}
    if not stop_loss > 0:
        return {"status": "error", "reason": "stop_loss must be an option premium above 0"}
    if target and not target > stop_loss:
        return {"status": "error", "reason": "target must be above stop_loss"}
    conn.execute(
        "INSERT INTO paper_stops (position_id, set_at, stop_loss, target) VALUES (?, ?, ?, ?)",
        [position[0], datetime.now(IST).replace(tzinfo=None), stop_loss, target or None],
    )
    return {"status": "success", "option_symbol": option_symbol, "stop_loss": stop_loss}


def current_stop(option_symbol: str) -> float | None:
    """The latest stop-loss of the open position, or None if it has none or is closed."""
    row = get_db_connection().execute(
        """
        SELECT s.stop_loss FROM paper_stops s JOIN paper_positions p ON p.id = s.position_id
        WHERE p.option_symbol = ? AND p.status = 'OPEN' ORDER BY s.id DESC LIMIT 1
        """,
        [option_symbol],
    ).fetchone()
    return _number(row[0]) if row else None


def get_trades_for_chart() -> list[dict]:
    """Today's trades and any still open, each with every stop-loss level it has had."""
    conn = get_db_connection()
    rows = conn.execute(
        """
        SELECT id, symbol, option_symbol, symbol_token, quantity, entry_price, entry_time,
               exit_price, exit_time, pnl, exit_reason
        FROM paper_positions
        WHERE trade_date = ? OR status = 'OPEN' ORDER BY id
        """,
        [datetime.now(IST).date()],
    ).fetchall()
    trades = []
    for r in rows:
        stops = conn.execute(
            "SELECT set_at, stop_loss, target FROM paper_stops WHERE position_id = ? ORDER BY id",
            [r[0]],
        ).fetchall()
        trades.append(
            {
                "id": r[0], "symbol": r[1], "option_symbol": r[2], "token": r[3] or "",
                "quantity": int(r[4]), "entry_price": float(r[5]), "entry_time": r[6],
                "exit_price": _number(r[7]), "exit_time": r[8], "pnl": _number(r[9]),
                "exit_reason": r[10],
                "stops": [
                    {"time": s[0], "stop_loss": float(s[1]), "target": _number(s[2])}
                    for s in stops
                ],
            }
        )
    return trades
