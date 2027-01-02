"""A live chart page of the paper trades: entry, stop-loss, target and exit.

It also shows support and resistance, and warns of likely fake moves, in the configured indices,
the traded stocks and, if switched on, the watchlist.

It runs inside the agent's process, because DuckDB lets only one program open the database.
It only reads. A failure here is logged and shown on the page, and never stops trading.
"""

import asyncio
import json
import logging
import os
import threading
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb

from odta.broker.paytm.session import home
from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN
from odta.db.connection import get_db_connection
from odta.monitor.fake_moves import Bar, find_fake_moves, five_minute_bars
from odta.risk.instruments import stocks_named_in, underlying_of
from odta.risk.position_book import BrokerError
from odta.tools.paper_tracker import get_trades_for_chart

logger = logging.getLogger("odta")

REFRESH_SECONDS = 10
PAGE = Path(__file__).with_name("page.html")
STOP_SECONDS = 30  # a broker that does not answer must not keep the agent from ending
ALERT_MINUTES = 15  # how long a fake move stays highlighted
MAX_WATCHED = 8  # the watchlist is free text from the model, so it may name many stocks
LIBRARY = Path(__file__).with_name("vendor") / "lightweight-charts.js"
LIBRARY_TAG = '<script src="/lightweight-charts.js"></script>'
DATA_SLOT = "/*DATA*/null"

# Shown even without a trade in them. Brokers write the names differently.
INDICES = {"NIFTY 50": {"NIFTY50", "NIFTY"}, "NIFTY BANK": {"NIFTYBANK", "BANKNIFTY"}}


# The names that option symbols use for the indices
INDEX_UNDERLYINGS = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"}


def _minute(at: datetime) -> float:
    return round(at.hour * 60 + at.minute + at.second / 60, 2)


class ChartServer(ThreadingHTTPServer):
    # On Windows this option lets two programs share one port, so a busy port goes unnoticed.
    allow_reuse_address = os.name != "nt"


class TradeMonitor:
    def __init__(
        self, book, config, read_watchlist=None, refresh_seconds: float = REFRESH_SECONDS
    ):
        """read_watchlist is an async function that returns the agent's watchlist text."""
        self._read_watchlist = read_watchlist
        self._warned: set[tuple] = set()
        self._book = book
        self._config = config
        self._refresh_seconds = refresh_seconds
        self._candles: dict[str, tuple[str, list[Bar]]] = {}  # token -> (minute read, candles)
        self._tokens: dict[str, str] = {}
        self._json = b"null"
        self._server: ChartServer | None = None
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()

    # --- lifecycle -------------------------------------------------------------------

    def start(self) -> None:
        host, port = self._config.monitor.host, self._config.monitor.port
        try:
            self._server = ChartServer((host, port), self._handler())
        except OSError as e:
            logger.warning("Live chart page not started on %s:%s: %s", host, port, e)
        else:
            self._server.daemon_threads = True
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
            logger.info("Live chart: http://127.0.0.1:%d", self._server.server_port)
            print(f"Live chart: http://127.0.0.1:{self._server.server_port}")
        self._task = asyncio.create_task(self._run())

    @property
    def port(self) -> int | None:
        return self._server.server_port if self._server else None

    async def stop(self) -> None:
        """Read once more, so that the saved chart has the final exits, and close the page."""
        self._stopping.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, STOP_SECONDS)
            except TimeoutError:
                logger.warning("The last chart update took too long, so it may lack the last exit")
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        print(f"Chart of the day: {self.saved_page()}")

    @staticmethod
    def saved_page() -> Path:
        folder = home() / "charts"
        folder.mkdir(exist_ok=True)
        return folder / f"{datetime.now(IST).date().isoformat()}.html"

    async def _run(self) -> None:
        while True:
            last_time = self._stopping.is_set()
            try:
                self._publish(await self.snapshot())
            except Exception:
                logger.exception("The live chart could not be updated")
            if last_time:
                return
            try:
                await asyncio.wait_for(self._stopping.wait(), self._refresh_seconds)
            except TimeoutError:
                pass

    def _publish(self, data: dict) -> None:
        self._json = json.dumps(data).encode()
        saved = json.dumps(data | {"saved": True}).replace("<", "\\u003c")
        # The saved page carries the library, so that it also opens without the agent
        library = f"<script>{LIBRARY.read_text(encoding='utf-8')}</script>"
        page = PAGE.read_text(encoding="utf-8").replace(DATA_SLOT, saved)
        page = page.replace(LIBRARY_TAG, library)
        path = self.saved_page()
        partial = path.with_suffix(".part")
        partial.write_text(page, encoding="utf-8")
        partial.replace(path)

    def _handler(self):
        monitor = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/data.json":
                    body, kind = monitor._json, "application/json"
                elif self.path == "/":
                    body, kind = PAGE.read_bytes(), "text/html; charset=utf-8"
                elif self.path == "/lightweight-charts.js":
                    body, kind = LIBRARY.read_bytes(), "text/javascript; charset=utf-8"
                else:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        return Handler

    # --- data ------------------------------------------------------------------------

    async def snapshot(self) -> dict:
        """Everything the page shows. Missing prices are listed under problems."""
        now = datetime.now(IST)
        problems: list[str] = []
        rows = get_trades_for_chart()
        # The agent opens the broker connection. Opening it here could tie it to this task.
        connected = self._book.is_connected
        if not connected:
            problems.append("Waiting for the agent to connect to the broker.")

        trades = [await self._trade(r, now, connected, problems) for r in rows]
        markets = []
        if connected:
            settings = self._config.monitor
            names = settings.indices + [t["market"] for t in trades]
            if settings.watchlist and self._read_watchlist:
                names += stocks_named_in(str(await self._read_watchlist() or ""))[:MAX_WATCHED]
            for name in dict.fromkeys(names):
                try:
                    markets.append(await self._market(name, now))
                except BrokerError as e:
                    problems.append(f"{name}: {e}")

        alerts = self._warn_of_fake_moves(markets, _minute(now))
        unpriced = [t["option"] for t in trades if t["pnl"] is None]
        return {
            "date": now.date().isoformat(),
            "updated": now.strftime("%H:%M:%S"),
            "updated_epoch": now.timestamp(),
            "now": _minute(now),
            "refresh_seconds": self._refresh_seconds,
            "square_off": self._config.guardrails.square_off_time,
            "max_daily_loss": self._config.guardrails.max_daily_loss,
            "pnl": None if unpriced else round(sum(t["pnl"] for t in trades), 2),
            "trades": trades[::-1],  # newest first
            "markets": markets,
            "alerts": alerts,
            "index_options": self._trades_index_options(),
            "problems": problems,
        }

    def _warn_of_fake_moves(self, markets: list[dict], now_minute: float) -> list[dict]:
        """Recent fake moves, newest first. Each is also printed and logged once."""
        alerts = []
        for market in markets:
            for move in market["fake_moves"]:
                known_at = move["confirmed_minute"]
                if now_minute - known_at > ALERT_MINUTES:
                    continue
                low = move["side"] == "support"
                text = (
                    f"{market['symbol']}: price went {'below support' if low else 'above resistance'}"
                    f" at {move['level']:,.2f}, to {move['extreme']:,.2f}, and closed back"
                    f" {'above' if low else 'below'} it by {known_at // 60:02d}:{known_at % 60:02d}."
                    f" The {'breakdown' if low else 'breakout'} looks fake."
                )
                alerts.append({"minute": known_at, "text": text})
                key = (market["symbol"], move["side"], known_at)
                if key not in self._warned:
                    self._warned.add(key)
                    logger.warning("LIKELY FAKE MOVE. %s", text)
                    print(f"\n*** LIKELY FAKE MOVE *** {text}\n")
        return sorted(alerts, key=lambda a: -a["minute"])

    async def _trade(self, row: dict, now: datetime, connected: bool, problems: list) -> dict:
        is_open = row["exit_time"] is None
        last, candles, pnl = None, [], row["pnl"]
        if connected:
            if is_open:
                try:
                    last = await self._book.last_price(row["option_symbol"], row["token"])
                    pnl = round((last - row["entry_price"]) * row["quantity"], 2)
                except BrokerError as e:
                    problems.append(str(e))
            try:
                candles = await self._read_candles("NFO", row["token"], now)
            except BrokerError as e:
                problems.append(f"{row['option_symbol']}: {e}")

        def minute(at: datetime) -> float:
            # A trade left open from an earlier day starts at today's open.
            today = at.date() == now.date()
            return _minute(at) if today else MARKET_OPEN.hour * 60 + MARKET_OPEN.minute

        stop = row["stops"][-1]["stop_loss"] if row["stops"] else None
        return {
            "id": row["id"],
            "option": row["option_symbol"],
            "symbol": row["symbol"],
            "market": INDEX_UNDERLYINGS.get(row["symbol"], row["symbol"]),
            "quantity": row["quantity"],
            "entry": row["entry_price"],
            "entry_minute": minute(row["entry_time"]),
            "exit": row["exit_price"],
            "exit_reason": row["exit_reason"],
            "exit_minute": None if is_open else minute(row["exit_time"]),
            "stops": [
                {"minute": minute(s["time"]), "stop": s["stop_loss"], "target": s["target"]}
                for s in row["stops"]
            ],
            "last": last,
            "pnl": pnl,
            "stop_hit": bool(is_open and stop and last and last <= stop),
            "candles": [self._candle(b) for b in candles],
        }

    async def _market(self, name: str, now: datetime) -> dict:
        bars = await self._read_candles("NSE", await self._token(name), now)
        moves = find_fake_moves(five_minute_bars(bars, _minute(now)))
        return {
            "symbol": name,
            "candles": [self._candle(b) for b in bars],
            "fake_moves": [asdict(m) for m in moves],
            "previous_day": self._previous_day(name, now),
        }

    @staticmethod
    def _trades_index_options() -> bool:
        """Whether the risk checks accept a NIFTY option. The page says so if they do not."""
        return underlying_of("NIFTY26JAN2725000CE") is not None

    @staticmethod
    def _previous_day(name: str, now: datetime) -> dict | None:
        """High and low of the last trading day in the market database."""
        table, column = (
            ("index_ohlcv", "index_name") if name in INDICES else ("daily_ohlcv", "symbol")
        )
        try:
            row = get_db_connection().execute(
                f"SELECT date, high, low FROM {table} WHERE UPPER({column}) = ? AND date < ? "
                "ORDER BY date DESC LIMIT 1",
                [name, now.date()],
            ).fetchone()
        except duckdb.Error as e:
            logger.debug("No previous day for %s: %s", name, e)
            return None
        if not row or not row[1] or not row[2]:
            return None
        return {"date": str(row[0])[:10], "high": float(row[1]), "low": float(row[2])}

    async def _token(self, name: str) -> str:
        """The broker's token of an index, or of the share behind an option."""
        if name not in self._tokens:
            wanted = INDICES.get(name, {name, f"{name}-EQ"})
            search = "NIFTY" if name in INDICES else name
            found = await self._book.call("search_scrip", exchange="NSE", searchscrip=search)
            for row in found.get("data") or []:
                if row["tradingsymbol"].upper().replace(" ", "") in wanted:
                    self._tokens[name] = row["symboltoken"]
                    break
            else:
                raise BrokerError("not found at the broker")
        return self._tokens[name]

    async def _read_candles(self, exchange: str, token: str, now: datetime) -> list[Bar]:
        """One-minute candles of today, read from the broker at most once a minute."""
        stamp = now.strftime("%Y-%m-%d %H:%M")
        if token in self._candles and self._candles[token][0] == stamp:
            return self._candles[token][1]
        day = now.strftime("%Y-%m-%d")
        response = await self._book.call(
            "get_candle_data",
            exchange=exchange,
            symboltoken=token,
            interval="ONE_MINUTE",
            fromdate=f"{day} {MARKET_OPEN.strftime('%H:%M')}",
            todate=f"{day} {MARKET_CLOSE.strftime('%H:%M')}",
        )
        incomplete = set(response.get("incomplete_candles") or [])
        try:
            bars = [
                Bar(int(_minute(datetime.fromisoformat(r[0]))), *map(float, r[1:5]),
                    complete=r[0] not in incomplete)
                for r in response.get("data") or []
            ]
        except (IndexError, TypeError, ValueError) as e:
            raise BrokerError("unreadable candles") from e
        self._candles[token] = (stamp, bars)
        return bars

    @staticmethod
    def _candle(bar: Bar) -> list:
        return [bar.minute, bar.open, bar.high, bar.low, bar.close, int(bar.complete)]
