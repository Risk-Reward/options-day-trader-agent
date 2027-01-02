"""The zone desk: order blocks, liquidity and traps on every F&O share, in the browser.

    python -m odta.zones.server            this computer, and a phone on the same Wi-Fi with the PIN
    python -m odta.zones.server --local    this computer only
    python -m odta.zones.server --save DIR a copy of the page with today's prices, then stop

It shows prices, and the signals that the agent wrote. It has no order call, and it runs apart from
the trading agent, so a failure here cannot stop trading.
"""

import argparse
import hmac
import ipaddress
import json
import logging
import os
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from odta.broker.paytm.session import home
from odta.zones import agent
from odta.zones.desk import RULES_TESTED, Desk, current_time, is_open

logger = logging.getLogger("odta.zones")

PORT = 8770
PAGE = Path(__file__).parent / "web"  # built from app/ with `npm run build`
KINDS = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".woff2": "font/woff2",
}
COPY_SHARES = 12  # in one file of a saved copy
COOKIE = "zone_desk"
MAX_WRONG, WAIT_SECONDS = 5, 300
MAX_PIN_LENGTH = 20


class Door:
    """Lets this computer in, and others with the PIN. Five wrong PINs close it for five minutes."""

    def __init__(self):
        self.pin = self._secret("zones_pin.txt", lambda: f"{secrets.randbelow(10**6):06d}")
        self._key = self._secret("zones_key.txt", lambda: secrets.token_urlsafe(32))
        self._wrong: list[float] = []
        self._lock = threading.Lock()

    @staticmethod
    def _secret(name: str, create) -> str:
        path = home() / name
        if path.exists() and (known := path.read_text(encoding="utf-8").strip()):
            return known
        value = create()
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
        return value

    def open_to(self, address: str, host: str, cookies: str) -> bool:
        # The name is checked too, so that a website cannot reach this page through the browser here
        local_name = host.rsplit(":", 1)[0] in ("localhost", "127.0.0.1")
        if ipaddress.ip_address(address).is_loopback and local_name:
            return True
        given = [c.strip().partition("=")[2] for c in cookies.split(";")
                 if c.strip().startswith(f"{COOKIE}=")]
        return any(hmac.compare_digest(g.encode(), self._key.encode()) for g in given)

    def try_pin(self, pin: str) -> tuple[int, str | None]:
        """The HTTP status, and the cookie if the PIN is right."""
        with self._lock:
            now = time.monotonic()
            self._wrong = [t for t in self._wrong if now - t < WAIT_SECONDS]
            if len(self._wrong) >= MAX_WRONG:
                return 429, None
            if hmac.compare_digest(pin.encode(), self.pin.encode()):
                return 204, f"{COOKIE}={self._key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"
            self._wrong.append(now)
            return 403, None


def agents_view() -> dict:
    """The agent's signals, read anew for each request."""
    now = current_time()
    return agent.safely(now, is_open(now), RULES_TESTED)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option lets two programs share one port, so a second start goes unnoticed
    allow_reuse_address = os.name != "nt"


def file_name(symbol: str) -> str:
    return symbol.replace("&", "_")


def handler(desk: Desk, door: Door):
    class Handler(BaseHTTPRequestHandler):
        timeout = 20

        def do_GET(self):
            path = urllib.parse.unquote(self.path.split("?")[0])
            # The page itself holds no data, and asks for the PIN
            files = {f.name: f for f in PAGE.iterdir() if f.suffix in KINDS}
            if file := files.get(path.removeprefix("/") or "index.html"):
                return self._send(file.read_bytes(), KINDS[file.suffix])
            if not path.startswith("/data/"):
                return self._end(404)
            if not door.open_to(
                self.client_address[0], self.headers.get("Host", ""), self.headers.get("Cookie", "")
            ):
                return self._end(401)
            board = desk.board()
            if path == "/data/board.json":
                return self._json(board | {"agent": agents_view()})
            names = [r["symbol"] for r in board["rows"]] + (["NIFTY"] if board["ready"] else [])
            symbol = next((s for s in names if path == f"/data/s/{file_name(s)}.json"), None)
            if symbol is None:
                return self._end(404)
            try:
                found = desk.share(symbol)
            except Exception:
                logger.exception("%s could not be shown", symbol)
                return self._end(500)
            self._json(found)

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if self.path != "/login" or not length.isdigit() or int(length) > MAX_PIN_LENGTH:
                return self._end(404)
            status, cookie = door.try_pin(self.rfile.read(int(length)).decode("utf-8", "replace"))
            self._end(status, cookie)

        def _json(self, value):
            self._send(json.dumps(value, allow_nan=False).encode(), "application/json")

        def _send(self, body: bytes, kind: str):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _end(self, status: int, cookie: str | None = None):
            self.send_response(status)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return Handler


def save_copy(desk: Desk, folder: Path) -> None:
    """The page with its prices as plain files, to look at without this program."""
    shutil.copytree(PAGE, folder, dirs_exist_ok=True)
    data = folder / "data"
    data.mkdir(exist_ok=True)
    view = agents_view()
    if not view.get("checked"):
        view = {"problem": "The agent's signals are only in the live app, on the computer that runs it.",
                "conclusion": view["conclusion"]}
    board = desk.board() | {"agent": view}
    symbols = ["NIFTY", *(r["symbol"] for r in board["rows"])]
    groups = [symbols[i:i + COPY_SHARES] for i in range(0, len(symbols), COPY_SHARES)]
    for number, group in enumerate(groups):
        text = json.dumps({file_name(s): desk.share(s) for s in group}, separators=(",", ":"))
        (data / f"shares-{number}.json").write_text(text, encoding="utf-8")
    board = board | {"files": {file_name(s): n for n, group in enumerate(groups) for s in group}}
    (data / "board.json").write_text(json.dumps(board), encoding="utf-8")


def wifi_address() -> str | None:
    """This computer's address on the local network. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Order blocks on every F&O share")
    parser.add_argument("--local", action="store_true", help="this computer only, no phone")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--save", type=Path, metavar="DIR", help="save a copy and stop")
    options = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    desk = Desk()
    if options.save:
        desk.load()
        save_copy(desk, options.save)
        return 0
    door = Door()
    try:
        server = Server(
            ("127.0.0.1" if options.local else "0.0.0.0", options.port), handler(desk, door)
        )
    except OSError as e:
        print(f"The zone desk cannot start on port {options.port}. Is it already open? ({e})")
        return 1
    threading.Thread(target=desk.run, daemon=True).start()
    here = f"http://localhost:{options.port}"
    print(f"Zone desk is running. On this laptop: {here}")
    if not options.local and (address := wifi_address()):
        print(f"On your phone, on the same Wi-Fi: http://{address}:{options.port}   PIN: {door.pin}")
        print("If Windows asks about the firewall, allow private networks.")
    print("Keep this window open. Close it to stop.")
    if not options.no_browser:
        webbrowser.open(here)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
