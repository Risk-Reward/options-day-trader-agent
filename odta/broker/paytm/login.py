"""Daily Paytm Money login: python -m odta.broker.paytm.login

Paytm Money needs a browser login every trading day. This opens it, reads the one-time
token from the address you are sent to, and checks that prices arrive.
Use --check to test the saved login without logging in again.
"""

import argparse
import asyncio
import os
import secrets
import sys
import tempfile
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from dotenv import load_dotenv

from odta.broker.paytm import session as paytm_session
from odta.broker.paytm.api import LOGIN_URL, QuoteClient, exchange_token
from odta.broker.paytm.candles import CandleStore, PriceFeed
from odta.broker.paytm.instruments import load_security_master
from odta.broker.paytm.session import PaytmError
from odta.constants import IST

FEED_WAIT_SECONDS = 15


def request_token_from(address: str, state: str) -> str:
    """Read the one-time token from the address the browser ended on."""
    query = parse_qs(urlparse(address.strip()).query)
    token = (query.get("requestToken") or query.get("request_token") or [""])[0]
    if not token:
        raise PaytmError("That address has no request token. Copy the whole address.")
    returned = query.get("state") or query.get("state_key")
    if returned and returned[0] != state:
        raise PaytmError("That address is from another login. Start again.")
    return token


def log_in() -> None:
    key, secret = os.getenv("PAYTM_API_KEY"), os.getenv("PAYTM_API_SECRET")
    if not key or not secret or "your-api" in key + secret:
        raise PaytmError("Set PAYTM_API_KEY and PAYTM_API_SECRET in the .env file first.")
    state = secrets.token_urlsafe(8)
    url = f"{LOGIN_URL}?{urlencode({'apiKey': key, 'state': state})}"
    print("Log in to Paytm Money in the browser window. If none opens, go to:\n")
    print(url)
    webbrowser.open(url)
    print("\nAfter the login, the browser goes to your app's redirect address.")
    print("The page may fail to load. That is fine: only its address matters.")
    address = input("Paste the full address here: ")
    paytm_session.save(exchange_token(key, secret, request_token_from(address, state)))
    print("Logged in for today.\n")


async def check() -> bool:
    """Try each part of the connection against Paytm Money. Returns True if all work."""
    session = paytm_session.load()
    master = load_security_master()
    watched = master.watched()
    indices = [i for i in watched if i.kind == "INDEX"]
    stocks = [i for i in watched if i.kind == "EQUITY"]
    print(f"Instruments: {len(stocks)} stocks with options, {len(indices)} indices")

    share = master.find("RELIANCE")
    client = QuoteClient(session)
    try:
        prices = await client.quotes([share])
        if share.token not in prices:
            raise PaytmError("No price for RELIANCE.")
        spot = float(prices[share.token]["last_price"])
        print(f"RELIANCE: {spot}")
        option = min(
            master.options("RELIANCE"), key=lambda o: (o.expiry, abs(o.strike - spot), o.symbol)
        )
        prices = await client.quotes([option])
        if option.token not in prices:
            raise PaytmError(f"No price for {option.symbol}.")
        print(f"{option.symbol}: {prices[option.token]['last_price']}, lot {option.lot_size}")
    finally:
        await client.close()

    # The feed sends one packet per instrument on subscription, even when the market is closed.
    with tempfile.TemporaryDirectory() as folder:
        store = CandleStore(Path(folder) / "check.sqlite")
        feed = PriceFeed(store, session.feed_token)
        await feed.record(watched)
        task = asyncio.create_task(feed.run())
        try:
            for _ in range(FEED_WAIT_SECONDS):
                await asyncio.sleep(1)
                if store.instruments_seen() == len(watched) or task.done():
                    break
            seen = store.instruments_seen()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            store.close()
    print(f"Live feed: prices for {seen} of {len(watched)} instruments")
    if feed.problem:
        print(feed.problem)
    if seen < len(watched):
        now = datetime.now(IST).strftime("%H:%M")
        print(f"Some or all candles will be missing. It is {now} IST: check again after 09:15.")
    return seen > 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Log in to Paytm Money for today.")
    parser.add_argument("--check", action="store_true", help="only test the saved login")
    args = parser.parse_args()
    load_dotenv()
    try:
        if not args.check:
            log_in()
        return 0 if asyncio.run(check()) else 1
    except PaytmError as e:
        print(f"\n{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
