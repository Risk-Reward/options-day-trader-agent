"""A local stand-in for Paytm Money: login, instrument list, prices and the live feed.

Its answers follow Paytm Money's published Python client. They were not recorded from the
real service. Only the instrument list was checked against the real file.
"""

import json
import struct
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from odta.constants import IST

EXPIRY = datetime.now(IST).date() + timedelta(days=20)
LATER = EXPIRY + timedelta(days=30)
EXPIRED = datetime.now(IST).date() - timedelta(days=1)

HEADER = ("security_id,symbol,name,series,tick_size,lot_size,instrument_type,segment,exchange,"
          "upper_limit,lower_limit,expiry_date,strike_price,freeze_quantity")


def symbol(strike="1500", side="CE", expiry=EXPIRY, stock="RELIANCE") -> str:
    return f"{stock}{expiry.strftime('%d%b%y').upper()}{strike}{side}"


def master_csv() -> str:
    lines = [
        HEADER,
        "13,NIFTY,Nifty 50,X,0.05,1,I,E,NSE,0,0,,0,0",
        "13,ABB,ABB India Limited,EQ,0.05,1,ES,E,NSE,0,0,,0,0",
        "2885,RELIANCE,Reliance Industries Limited,EQ,0.05,1,ES,E,NSE,0,0,,0,0",
        "9999,RELIANCE,Reliance Industries Limited,BL,0.05,1,ES,E,NSE,0,0,,0,0",
        "500325,RELIANCE,Reliance Industries Limited,A,0.05,1,ES,E,BSE,0,0,,0,0",
        "16669,BAJAJ-AUTO,Bajaj Auto Limited,EQ,0.05,1,ES,E,NSE,0,0,,0,0",
    ]
    token = 40000
    for stock, strikes in {
        "RELIANCE": [1400 + 10 * i for i in range(31)] + [1502.5],
        "BAJAJ-AUTO": [9000],
    }.items():
        for expiry in (EXPIRED, EXPIRY, LATER):
            for strike in strikes:
                for side in ("CALL", "PUT"):
                    token += 1
                    name = f"{stock} {expiry.strftime('%d %b').upper()} {strike} {side}"
                    lines.append(
                        f"{token},{stock}-{expiry.strftime('%b%Y')}-{strike}-{side[0]}E,{name},XX,"
                        f"0.05,500,OPTSTK,D,NSE,0,0,{expiry.isoformat()} 14:00:00,{float(strike)},0"
                    )
    return "\n".join(lines) + "\n"


def quote_packet(security_id, price, volume, trade_time, high, low) -> bytes:
    body = bytearray(66)
    struct.pack_into("<fII", body, 0, price, trade_time, security_id)
    struct.pack_into("<I", body, 22, volume)
    struct.pack_into("<ffff", body, 34, price, price, high, low)
    return b"\x3e" + bytes(body)


def index_packet(security_id, price, high, low) -> bytes:
    body = bytearray(42)
    struct.pack_into("<fI", body, 0, price, security_id)
    struct.pack_into("<ffff", body, 10, price, price, high, low)
    return b"\x41" + bytes(body)


class FakePaytm:
    def __init__(self):
        self.option_price = 100.0
        self.prices = {"13:INDEX": 24000.0, "13:EQUITY": 5000.0, "2885:EQUITY": 1501.0,
                       "16669:EQUITY": 9010.0}
        self.read_token = "read-token"
        self.requests: list[tuple[str, str]] = []
        self.subscribed: list[dict] = []
        self.feed_paths: list[str] = []
        self.sockets = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, status, body, kind="application/json"):
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(("POST", self.path))
                if self.path != "/accounts/v2/gettoken" or body["request_token"] != "good":
                    return self._answer(400, {"message": "bad request token"})
                self._answer(200, {"access_token": "order-token", "read_access_token":
                                   fake.read_token, "public_access_token": "feed-token"})

            def do_GET(self):
                url = urlparse(self.path)
                fake.requests.append(("GET", url.path))
                if url.path == "/data/v1/scrips/security_master.csv":
                    return self._answer(200, master_csv(), "text/csv")
                if self.headers.get("x-jwt-token") != fake.read_token:
                    return self._answer(401, {"message": "Unauthorized"})
                rows = []
                for preference in parse_qs(url.query)["pref"][0].split(","):
                    _, number, kind = preference.split(":")
                    price = fake.prices.get(f"{number}:{kind}", fake.option_price)
                    rows.append({
                        "security_id": int(number), "last_price": price, "oi": 1000,
                        "change_oi": 10, "volume_traded": 5000,
                        "ohlc": {"open": price, "high": price, "low": price, "close": price},
                        "depth": {"buy": [{"price": price - 0.5, "quantity": 1}],
                                  "sell": [{"price": price + 0.5, "quantity": 1}]},
                    })
                self._answer(200, {"data": rows})

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._ws = serve(self._feed, "127.0.0.1", 0)
        self.http_url = f"http://127.0.0.1:{self._http.server_port}"
        self.ws_url = f"ws://127.0.0.1:{self._ws.socket.getsockname()[1]}/feed?x_jwt_token="
        for server in (self._http, self._ws):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def _feed(self, socket):
        self.feed_paths.append(socket.request.path)
        self.sockets.append(socket)
        try:
            for message in socket:
                for p in json.loads(message):
                    self.subscribed.append(p)
                    number = int(p["scripId"])
                    price = self.prices.get(f"{number}:{p['scripType']}", self.option_price)
                    if p["scripType"] == "INDEX":
                        socket.send(index_packet(number, price, price, price))
                    else:
                        socket.send(quote_packet(number, price, 1000, 1, price, price))
        except ConnectionClosed:
            pass

    def close(self):
        self._http.shutdown()
        self._ws.shutdown()
