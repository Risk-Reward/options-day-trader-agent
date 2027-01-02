"""Prices for the zone desk: every F&O share and NIFTY.

Candles come from Yahoo's public chart feed, which needs no login and is about a minute late. The
list of shares, their sectors and lot sizes come from NSE's files. If the agent is logged in to
INDmoney, its live price and futures open interest are added once a minute. That is two calls, so the
agent's own price checks keep their share of INDmoney's limit.
"""

import asyncio
import gzip
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd

from odta import market_data
from odta.broker.indmoney import session as ind_session
from odta.broker.paytm.session import PaytmError
from odta.constants import IST

logger = logging.getLogger("odta.zones")

NIFTY = "NIFTY"
CHART = "https://query1.finance.yahoo.com/v8/finance/"
AT_ONCE = 6
SPARK_SYMBOLS = 20  # the most that Yahoo allows in one call
CALL_GAP_SECONDS = 1  # between two INDmoney calls
COLUMNS = ["open", "high", "low", "close", "volume"]
OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30


class FeedError(Exception):
    """Prices could not be read."""


def _yahoo_name(symbol: str) -> str:
    return "^NSEI" if symbol == NIFTY else f"{symbol}.NS"


def _read(path: str, attempts: int = 3) -> dict:
    request = urllib.request.Request(
        CHART + path, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}
    )
    error = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(2 * attempt)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return json.loads(body)
        except urllib.error.HTTPError as e:
            error = e
            if e.code == 404:
                break
        except (OSError, ValueError, EOFError) as e:
            error = e
    raise FeedError(f"no prices ({error})")


def parse_candles(body: dict, minutes: int | None) -> pd.DataFrame:
    """Candles by start time in IST. minutes is None for daily candles.

    The newest row can be a single price with an odd time. It is merged into its candle.
    """
    try:
        result = body["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        at = pd.DatetimeIndex(pd.to_datetime(result["timestamp"], unit="s", utc=True))
        frame = pd.DataFrame({k: quote[k] for k in COLUMNS}, dtype=float)
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise FeedError("unreadable prices") from e
    at = at.tz_convert("Asia/Kolkata").tz_localize(None)
    frame.index = at.floor(f"{minutes}min") if minutes else at.normalize()
    frame["volume"] = frame["volume"].fillna(0)
    frame = frame.dropna()
    if minutes:
        minute = frame.index.hour * 60 + frame.index.minute
        frame = frame[(minute >= OPEN) & (minute < CLOSE)]
    return frame.groupby(level=0).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )


def candles(symbol: str, interval: str, period: str) -> pd.DataFrame:
    """interval: 5m or 1d. period: 1d, 1mo, 1y."""
    name = urllib.parse.quote(_yahoo_name(symbol))
    body = _read(f"chart/{name}?interval={interval}&range={period}")
    return parse_candles(body, 5 if interval == "5m" else None)


def many(symbols, interval: str, period: str, each) -> dict[str, str]:
    """Read several shares at once. each(symbol, frame) gets every result. Returns the failures."""
    failed = {}

    def one(symbol):
        try:
            each(symbol, candles(symbol, interval, period))
        except FeedError as e:
            failed[symbol] = str(e)

    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(one, symbols))
    return failed


def last_prices(symbols) -> dict[str, float]:
    """The newest price of each share, twenty to a call. Shares that fail are left out."""
    names = {_yahoo_name(s): s for s in symbols}
    groups = [list(names)[i:i + SPARK_SYMBOLS] for i in range(0, len(names), SPARK_SYMBOLS)]
    found = {}

    def one(group):
        query = urllib.parse.quote(",".join(group), safe=",")
        try:
            body = _read(f"spark?symbols={query}&interval=5m&range=1d", attempts=1)
        except FeedError as e:
            logger.warning("Prices of %d shares were not read: %s", len(group), e)
            return
        for name, row in body.items():
            closes = [c for c in (row or {}).get("close") or [] if c]
            if name in names and closes:
                found[names[name]] = float(closes[-1])

    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(one, groups))
    return found


def fno_shares() -> dict[str, dict]:
    """Name, sector and lot size of every share with futures and options, and of NIFTY."""
    def required(path):
        content = market_data.download(path)
        if content is None:
            raise FeedError(f"NSE no longer has {path}")
        return content

    try:
        lots = market_data.parse_lots(required("content/fo/fo_mktlots.csv"))
        listed = market_data._read_csv(required("content/indices/ind_niftytotalmarket_list.csv"))
    except market_data.MarketDataError as e:
        raise FeedError(str(e)) from e
    sectors = dict(zip(listed["Symbol"], listed["Industry"]))
    names = dict(zip(listed["Symbol"], listed["Company Name"]))
    return {
        row.symbol: {
            "name": "NIFTY 50" if row.symbol == NIFTY else names.get(
                row.symbol, row.company_name.title()),
            "sector": "Index" if row.symbol == NIFTY else sectors.get(row.symbol, "Other"),
            "lot": int(row.lot_size),
        }
        for row in lots.sort_values("position").drop_duplicates("symbol").itertuples()
    }


class LiveQuotes:
    """INDmoney's live prices and futures open interest, only while the agent's login is valid."""

    def __init__(self):
        self._day, self._master = None, None

    def read(self, symbols) -> dict[str, dict]:
        """price and, where known, oi_change in percent and price_change of the future in percent."""
        token = ind_session.saved_token()
        if not token:
            return {}
        try:
            return asyncio.run(self._read(token, symbols))
        except PaytmError as e:
            logger.warning("No INDmoney prices: %s", e)
            return {}

    async def _read(self, token: str, symbols) -> dict[str, dict]:
        from odta.broker.indmoney.api import QUOTES_PER_CALL, DataClient
        from odta.broker.indmoney.instruments import load_master

        today = datetime.now(IST).date()
        if self._day != today:
            self._master = await asyncio.to_thread(load_master, token)
            self._day = today
        shares = {
            i.underlying: i for i in self._master.by_token.values()
            if i.kind == "EQUITY" and i.underlying in symbols
        }
        futures = {s: self._master.futures(s) for s in symbols}
        client = DataClient(token)
        try:
            wanted = [*shares.values(), *(f for group in futures.values() for f in group)]
            quotes = {}
            for start in range(0, len(wanted), QUOTES_PER_CALL):
                if start:  # the agent shares the limit of five calls a second, and comes first
                    await asyncio.sleep(CALL_GAP_SECONDS)
                quotes |= await client.quotes(wanted[start:start + QUOTES_PER_CALL])
        finally:
            await client.close()
        return {s: q for s in symbols if (q := _live(shares.get(s), futures[s], quotes))}


def _live(share, futures: list, quotes: dict) -> dict:
    found = {}
    if share and (quote := quotes.get(share.token)):
        found["price"] = quote["last_price"]
    rows = [q for f in futures if (q := quotes.get(f.token)) and q["change_oi"] is not None]
    near = quotes.get(futures[0].token) if futures else None
    before = sum(r["oi"] - r["change_oi"] for r in rows)
    if near and near["ohlc"]["close"] and before > 0:
        found["future_change"] = 100 * (near["last_price"] / near["ohlc"]["close"] - 1)
        found["oi_change"] = 100 * sum(r["change_oi"] for r in rows) / before
    return found
