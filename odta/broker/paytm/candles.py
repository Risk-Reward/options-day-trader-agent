"""Candles built from Paytm Money's live price feed.

Paytm Money has no candle history, so one-minute bars are recorded here from live ticks
and kept in a small SQLite file. Each trading day recorded is there for the next one.
"""

import asyncio
import json
import logging
import sqlite3
import struct
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote

import websockets

from odta.broker.paytm.session import LoginRequired
from odta.constants import IST, MARKET_CLOSE, MARKET_OPEN, SATURDAY

logger = logging.getLogger("odta.paytm")

FEED_URL = "wss://developer-ws.paytmmoney.com/broadcast/user/v1/data?x_jwt_token="
SUBSCRIBE_BATCH = 50
FLUSH_SECONDS = 5
STALL_SECONDS = 30  # NIFTY alone ticks every second in market hours
MAX_RETRY_SECONDS = 30
COVERAGE_TOLERANCE = timedelta(seconds=2 * FLUSH_SECONDS)

# Packet type -> size after the type byte (layouts from Paytm Money's own Python client)
LTP, QUOTE, FULL, INDEX_LTP, INDEX_QUOTE, INDEX_FULL = 61, 62, 63, 64, 65, 66
PACKET_SIZES = {LTP: 22, QUOTE: 66, FULL: 174, INDEX_LTP: 22, INDEX_QUOTE: 42, INDEX_FULL: 38}

STAMP = "%Y-%m-%d %H:%M:%S"


@dataclass
class Tick:
    token: str
    price: float
    day_high: float
    day_low: float
    volume: int = 0  # shares traded so far today
    trade_time: int = 0


def parse_packets(message: bytes) -> list[Tick]:
    """Read the quote packets out of one feed message."""
    ticks = []
    position = 0
    while position < len(message):
        kind = message[position]
        position += 1
        size = PACKET_SIZES.get(kind)
        if size is None or position + size > len(message):
            logger.warning("Unreadable feed packet (type %d), rest of the message skipped", kind)
            break
        if kind == QUOTE:
            price, trade_time, security_id = struct.unpack_from("<fII", message, position)
            (volume,) = struct.unpack_from("<I", message, position + 22)
            high, low = struct.unpack_from("<ff", message, position + 42)
            ticks.append(
                Tick(str(security_id), round(price, 2), round(high, 2), round(low, 2),
                     volume, trade_time)
            )
        elif kind == INDEX_QUOTE:
            price, security_id = struct.unpack_from("<fI", message, position)
            high, low = struct.unpack_from("<ff", message, position + 18)
            ticks.append(Tick(f"I{security_id}", round(price, 2), round(high, 2), round(low, 2)))
        position += size
    return ticks


class CandleStore:
    """One-minute bars, and the periods in which each instrument was being recorded."""

    def __init__(self, path: Path | str):
        self._db = sqlite3.connect(path, timeout=10)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS bars (
                token TEXT, minute TEXT, open REAL, high REAL, low REAL, close REAL,
                volume INTEGER, PRIMARY KEY (token, minute)
            );
            CREATE TABLE IF NOT EXISTS coverage (
                token TEXT, start TEXT, end TEXT, PRIMARY KEY (token, start)
            );
            """
        )
        self._last: dict[str, Tick] = {}
        self._bars: dict[tuple[str, str], list] = {}
        self._covered_from: dict[str, str] = {}

    def on_tick(self, tick: Tick, now: datetime) -> None:
        previous = self._last.get(tick.token)
        self._last[tick.token] = tick
        if previous is None:
            # The first packet repeats the last trade, which may be hours old.
            self._covered_from[tick.token] = now.strftime(STAMP)
            return
        is_index = tick.token.startswith("I")
        if not is_index and (tick.volume, tick.trade_time) == (
            previous.volume, previous.trade_time
        ):
            return  # only the order book moved
        if not MARKET_OPEN <= now.time() < MARKET_CLOSE:
            return

        # Trades between two packets can set a new day high or low that neither price shows.
        high = max(tick.price, tick.day_high if tick.day_high > previous.day_high else 0)
        low = min(tick.price, tick.day_low if 0 < tick.day_low < previous.day_low else tick.price)
        volume = max(0, tick.volume - previous.volume)
        key = (tick.token, now.strftime("%Y-%m-%d %H:%M"))
        bar = self._bars.get(key)
        if bar is None:
            # After a restart within the minute, carry on with the stored bar.
            row = self._db.execute(
                "SELECT open, high, low, close, volume FROM bars WHERE token = ? AND minute = ?",
                key,
            ).fetchone()
            bar = self._bars[key] = list(row) if row else [tick.price, high, low, tick.price, 0]
        bar[1] = max(bar[1], high)
        bar[2] = min(bar[2], low)
        bar[3] = tick.price
        bar[4] += volume

    def instruments_seen(self) -> int:
        """How many instruments have sent a price since the last connection."""
        return len(self._last)

    def flush(self, now: datetime) -> None:
        stamp = now.strftime(STAMP)
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO bars VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(*key, *bar) for key, bar in self._bars.items()],
            )
            self._db.executemany(
                "INSERT OR REPLACE INTO coverage VALUES (?, ?, ?)",
                [(token, start, stamp) for token, start in self._covered_from.items()],
            )
        minute = now.strftime("%Y-%m-%d %H:%M")
        self._bars = {k: v for k, v in self._bars.items() if k[1] >= minute}

    def disconnected(self, now: datetime) -> None:
        """End the recorded period, so that the gap shows as a gap."""
        self.flush(now)
        self._last.clear()
        self._covered_from.clear()

    def candles(
        self, token: str, minutes: int, start: datetime, end: datetime, now: datetime
    ) -> dict:
        """Bars of the given length, aligned to 09:15, as [time, open, high, low, close, volume]."""
        self.flush(now)
        rows = self._db.execute(
            "SELECT minute, open, high, low, close, volume FROM bars "
            "WHERE token = ? AND minute BETWEEN ? AND ? ORDER BY minute",
            (token, start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")),
        ).fetchall()
        spans = [
            (datetime.strptime(a, STAMP), datetime.strptime(b, STAMP))
            for a, b in self._db.execute(
                "SELECT start, end FROM coverage WHERE token = ? AND end >= ?",
                (token, start.strftime("%Y-%m-%d 00:00:00")),
            )
        ]

        data: list[list] = []
        starts: list[datetime] = []
        for minute, open_, high, low, close, volume in rows:
            at = datetime.strptime(minute, "%Y-%m-%d %H:%M")
            day_open = datetime.combine(at.date(), MARKET_OPEN)
            offset = int((at - day_open).total_seconds() // 60) // minutes * minutes
            bar_start = day_open + timedelta(minutes=offset)
            if starts and starts[-1] == bar_start:
                bar = data[-1]
                bar[2] = max(bar[2], high)
                bar[3] = min(bar[3], low)
                bar[4] = close
                bar[5] += volume
            else:
                starts.append(bar_start)
                data.append([self._label(bar_start), open_, high, low, close, volume])

        clock = now.replace(tzinfo=None)
        incomplete, forming = [], None
        for bar_start in starts:
            bar_end = min(
                bar_start + timedelta(minutes=minutes),
                datetime.combine(bar_start.date(), MARKET_CLOSE),
            )
            if clock < bar_end:
                forming = self._label(bar_start)
                bar_end = clock
            # The feed may deliver its first packet a moment after the open.
            if not any(
                a <= bar_start + timedelta(seconds=1) and b >= bar_end - COVERAGE_TOLERANCE
                for a, b in spans
            ):
                incomplete.append(self._label(bar_start))
        return {"data": data, "incomplete_candles": incomplete, "forming_candle": forming}

    @staticmethod
    def _label(at: datetime) -> str:
        return at.strftime("%Y-%m-%dT%H:%M:%S+05:30")

    def close(self) -> None:
        self._db.close()


def _market_is_open(now: datetime) -> bool:
    return now.weekday() < SATURDAY and time(9, 16) <= now.time() < MARKET_CLOSE


class PriceFeed:
    """Keeps the live feed connected and records it."""

    def __init__(self, store: CandleStore, feed_token: str, url: str = FEED_URL):
        self._store = store
        self._url = url + quote(feed_token, safe="")
        self._preferences: dict[str, dict] = {}
        self._socket = None
        self.problem: str | None = "The live price feed has not connected yet."

    async def record(self, instruments: list) -> None:
        """Start recording these instruments, now and after every reconnect."""
        new = {
            i.token: {
                "actionType": "ADD",
                "modeType": "QUOTE",
                "scripType": i.kind,
                "exchangeType": "NSE",
                "scripId": i.security_id,
            }
            for i in instruments
            if i.token not in self._preferences
        }
        self._preferences.update(new)
        if new and self._socket is not None:
            try:
                await self._subscribe(self._socket, list(new.values()))
            except websockets.ConnectionClosed:
                pass  # run() reconnects and subscribes to everything again

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        retry = 1
        while True:
            started = loop.time()
            try:
                # Paytm Money's client sends no pings, so a missing pong proves nothing.
                async with websockets.connect(self._url, ping_interval=None) as socket:
                    await self._subscribe(socket, list(self._preferences.values()))
                    self._socket = socket
                    self.problem = None
                    logger.info("Live feed connected, %d instruments", len(self._preferences))
                    await self._read(socket)
            except websockets.InvalidStatus as e:
                status = e.response.status_code
                self.problem = f"The live feed refused the connection (HTTP {status})."
                if status in (401, 403):
                    self.problem = str(LoginRequired(self.problem))
                    logger.error(self.problem)
                    return
            except (OSError, TimeoutError, websockets.WebSocketException) as e:
                self.problem = f"The live feed is disconnected ({type(e).__name__})."
            finally:
                self._socket = None
                self._store.disconnected(datetime.now(IST))
            if loop.time() - started > 2 * MAX_RETRY_SECONDS:
                retry = 1
            logger.warning("%s Next try in %d s.", self.problem, retry)
            await asyncio.sleep(retry)
            retry = min(retry * 2, MAX_RETRY_SECONDS)

    @staticmethod
    async def _subscribe(socket, preferences: list[dict]) -> None:
        for start in range(0, len(preferences), SUBSCRIBE_BATCH):
            await socket.send(json.dumps(preferences[start:start + SUBSCRIBE_BATCH]))

    async def _read(self, socket) -> None:
        loop = asyncio.get_running_loop()
        last_message = last_flush = loop.time()
        while True:
            try:
                message = await asyncio.wait_for(socket.recv(), FLUSH_SECONDS)
            except TimeoutError:
                message = None
            now = datetime.now(IST)
            if isinstance(message, bytes):
                last_message = loop.time()
                for tick in parse_packets(message):
                    self._store.on_tick(tick, now)
            elif message:
                logger.warning("Live feed message: %s", message[:200])
                self.problem = f"The live feed reported: {message[:200]}"
            if loop.time() - last_message > STALL_SECONDS and _market_is_open(now):
                raise TimeoutError("no prices")
            if loop.time() - last_flush >= FLUSH_SECONDS:
                self._store.flush(now)
                last_flush = loop.time()
