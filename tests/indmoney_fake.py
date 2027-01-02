"""A local stand-in for INDmoney's API.

Its answers follow https://api-docs.indstocks.com. They were not recorded from the real
service. The documentation shows no F&O instrument row, so that row's texts are a guess.
"""

import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from odta.constants import IST

EXPIRY = datetime.now(IST).date() + timedelta(days=20)
EXPIRED = datetime.now(IST).date() - timedelta(days=1)
COLUMNS = ("EXCH,SEGMENT,SECURITY_ID,INSTRUMENT_NAME,EXPIRY_CODE,TRADING_SYMBOL,LOT_UNITS,"
           "CUSTOM_SYMBOL,EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE,TICK_SIZE,EXPIRY_FLAG,"
           "SEM_EXCH_INSTRUMENT_TYPE,SERIES,SYMBOL_NAME,UNDERLYING_SCRIP_NAME").split(",")

SHARES = {"2885": "RELIANCE", "2031": "M&M", "13285": "M&MFIN", "13061": "360ONE"}


def symbol(strike="1500", side="CE", expiry=EXPIRY, stock="RELIANCE") -> str:
    return f"{stock}{expiry.strftime('%d%b%y').upper()}{strike}{side}"


def _csv(rows: list[dict]) -> str:
    lines = [",".join(COLUMNS)]
    lines += [",".join(str(row.get(c, "")) for c in COLUMNS) for row in rows]
    return "\n".join(lines) + "\n"


def equity_csv(ticker_column="SYMBOL_NAME") -> str:
    other = {"SYMBOL_NAME": "TRADING_SYMBOL", "TRADING_SYMBOL": "SYMBOL_NAME"}[ticker_column]
    rows = [
        {"EXCH": "NSE", "SEGMENT": "E", "SECURITY_ID": number, "INSTRUMENT_NAME": "EQUITY",
         "SERIES": "EQ", ticker_column: name, other: f"{name} LIMITED"}
        for number, name in SHARES.items()
    ]
    rows.append(rows[0] | {"EXCH": "BSE", "SECURITY_ID": "500325"})
    rows.append(rows[0] | {"SERIES": "BL", "SECURITY_ID": "9999"})
    return _csv(rows)


def fno_csv(symbol_format="{t}{d:%y}{m}{d:%d}{k}{s}", expiry_format="%Y-%m-%d %H:%M:%S") -> str:
    rows, number = [], 40000
    contracts = {"RELIANCE": [1400 + 10 * i for i in range(31)] + [1502.5], "M&MFIN": [300],
                 "360ONE": [1000]}
    for stock, strikes in contracts.items():
        for expiry in (EXPIRED, EXPIRY):
            for strike in strikes:
                for side in ("CE", "PE"):
                    number += 1
                    text = symbol_format.format(
                        t=stock, d=expiry, m=expiry.strftime("%b").upper(), k=strike, s=side)
                    rows.append({
                        "EXCH": "NSE", "SEGMENT": "D", "SECURITY_ID": number,
                        "INSTRUMENT_NAME": "OPTSTK", "TRADING_SYMBOL": text, "LOT_UNITS": 500,
                        "EXPIRY_DATE": expiry.strftime(expiry_format),
                        "STRIKE_PRICE": f"{strike:.5f}", "OPTION_TYPE": side})
    # The form that the real list had on 31 December 2026: no expiry day in the trading symbol
    for expiry in (EXPIRY, EXPIRY + timedelta(days=7)):
        for strike in range(23000, 25001, 50):
            for side in ("CE", "PE"):
                number += 1
                rows.append(rows[0] | {
                    "INSTRUMENT_NAME": "OPTIDX", "SECURITY_ID": number, "LOT_UNITS": 65,
                    "TRADING_SYMBOL": f"NIFTY-{expiry:%b%Y}-{strike}-{side}",
                    "EXPIRY_DATE": expiry.strftime(expiry_format),
                    "STRIKE_PRICE": f"{strike:.5f}", "OPTION_TYPE": side})
    # A guess, by the form of the option rows: no futures row of the real list has been seen
    for number, (name, kind) in enumerate({"RELIANCE": "FUTSTK", "NIFTY": "FUTIDX",
                                           "BANKNIFTY": "FUTIDX"}.items()):
        for n, expiry in enumerate((EXPIRED, EXPIRY, EXPIRY + timedelta(days=28))):
            rows.append(rows[0] | {
                "INSTRUMENT_NAME": kind, "SECURITY_ID": 90000 + 10 * number + n, "OPTION_TYPE": "XX",
                "TRADING_SYMBOL": f"{name}-{expiry:%b%Y}-FUT", "STRIKE_PRICE": "-0.01000",
                "EXPIRY_DATE": expiry.strftime(expiry_format)})
    rows.append(rows[-10] | {"SECURITY_ID": 1, "TRADING_SYMBOL": "BANKNIFTY-Jan2027-50000-CE"})
    rows.append(rows[-11] | {"SECURITY_ID": 2, "TRADING_SYMBOL": "NIFTY-Xyz2027-25100-CE"})
    return _csv(rows)


def index_csv() -> str:
    # NSE has more than 100 indices whose names start with NIFTY
    names = [f"NIFTY TEST {i}" for i in range(120)] + ["NIFTY 50", "NIFTY BANK", "INDIA VIX"]
    ids = {"NIFTY 50": 40000001}
    lines = ["EXCH,SEGMENT,SECURITY_ID"]
    lines += [f"NSE,{n},{ids.get(n, 40000200 + i)}" for i, n in enumerate(names)]
    return "\n".join([*lines, "BSE,SENSEX,40000129"]) + "\n"


def texts() -> dict:
    return {"equity": equity_csv(), "fno": fno_csv(), "index": index_csv()}


class FakeIndmoney:
    def __init__(self):
        self.option_price = 100.0
        self.prices = {"NIDX_40000001": 24000.0, "NSE_2885": 1501.0}
        self.quotes: dict[str, dict] = {}  # code -> fields that differ
        self.tokens = {"token"}
        self.candles: dict[str, list] = {}  # code -> [(datetime, open, high, low, close, volume)]
        self.requests: list[tuple[str, str]] = []
        self.locked = False
        self.broken = {"/user/profile"}  # seen on the real service
        self.windows: list[tuple[int, int]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, status, body):
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(("POST", self.path))
                if self.path != "/generate/token" or self.headers["x-api-key"] != "client":
                    return self._answer(403, {"message": "Invalid client"})
                if fake.locked:
                    return self._answer(400, {"message": "Too many failed attempts. Locked for "
                                                         "15 minutes."})
                if body["mpin"] != "1234":
                    return self._answer(400, {"message": "Invalid PIN."})
                if body != {"mpin": "1234", "totp": "654321"}:
                    return self._answer(400, {"message": "Invalid TOTP code."})
                fake.tokens = {"new-token"}
                expires = int((datetime.now(IST) + timedelta(hours=20)).timestamp())
                self._answer(200, {"token": "new-token", "expires_in": expires})

            def do_GET(self):
                url = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                fake.requests.append(("GET", url.path))
                if self.headers.get("Authorization") not in fake.tokens:
                    return self._answer(401, {"message": "TokenException"})
                if any(url.path.startswith(p) for p in fake.broken):
                    return self._answer(512, {"status": "error", "message": "Unable to fetch"})
                if url.path == "/market/instruments":
                    return self._answer(200, texts()[query["source"]])
                codes = query["scrip-codes"].split(",")
                if url.path == "/market/quotes/full":
                    data = {c: fake._quote(c) for c in codes}
                    return self._answer(200, {"status": "success", "data": data})
                start, end = int(query["start_time"]), int(query["end_time"])
                fake.windows.append((start, end))
                data = {}
                for code in codes:
                    rows = [
                        dict(zip("tohlcv", row, strict=True))
                        for row in fake.candles.get(code, [])
                        if start <= row[0].timestamp() * 1000 <= end  # the real service includes the end
                    ]
                    for row in rows:
                        row["ts"] = int(row.pop("t").timestamp())
                    data[code] = {"candles": rows or None}
                self._answer(200, {"success": True, "data": data})

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def _quote(self, code: str) -> dict:
        price = self.prices.get(code, self.option_price)
        quote = {"live_price": price, "day_open": price, "day_high": price, "day_low": price,
                 "prev_close": price, "volume": 5000}
        if price and not code.startswith("NIDX"):
            level = {"buy": {"quantity": "2,318", "price": f"{price - 0.5:,.2f}"},
                     "sell": {"quantity": "6.00", "price": f"{price + 0.5:,.2f}"}}
            quote["market_depth"] = {code: {"aggregate": {}, "depth": [level]}}
        if code.startswith("NFO"):
            quote |= {"open_interest": 1000, "open_interest_change": 10} | self.quotes.get(code, {})
        return quote

    def close(self):
        self._http.shutdown()
