"""Daily INDmoney login: python -m odta.broker.indmoney.login

Asks for the 6-digit code from your authenticator app, and the first time also for the Client
ID and the MPIN. The token expires at 07:00 IST. Then it checks that prices and candles arrive.
Use --check to test the login without logging in again, --forget to remove what is stored.
"""

import argparse
import asyncio
import getpass
import sys
from datetime import datetime, timedelta

from dotenv import load_dotenv

from odta.broker.indmoney import session as ind_session
from odta.broker.indmoney.api import DataClient, generate_token, verify_login
from odta.broker.indmoney.instruments import IndInstrument
from odta.broker.indmoney.server import IndmoneyBroker
from odta.broker.indmoney.session import (
    TOKEN_PAGE,
    ClientRefused,
    IndmoneyError,
    LoginRequired,
)
from odta.broker.paytm.session import PaytmError
from odta.constants import IST

MAX_TRIES = 3  # INDmoney locks the login for 15 minutes after five wrong codes


def _ask_client_id() -> str:
    print(f"First login on this computer. Copy the Client ID from {TOKEN_PAGE}")
    print("(it appears there after 'Setup TOTP'). You are asked for it only once.")
    return input("Client ID: ").strip().strip("\"'")


def log_in() -> None:
    """Ask for the code, and for the MPIN if it is not stored. Ask again if refused."""
    client_id = ind_session.client_id()
    for tries_left in reversed(range(MAX_TRIES)):
        client_id = client_id or _ask_client_id()
        print("Log in to INDmoney. What you type is not shown.")
        mpin = stored = ind_session.saved_mpin(client_id)
        if not mpin:
            print("The MPIN is asked for once, then kept in this computer's password store.")
            mpin = getpass.getpass("MPIN: ").strip()
        code = getpass.getpass("6-digit code from the authenticator app: ").replace(" ", "")
        try:
            token, expires = generate_token(client_id, mpin, code.strip())
            break
        except ClientRefused as e:
            ind_session.forget_client_id()
            client_id, problem = "", e
        except IndmoneyError as e:
            problem = e
            if "PIN" in str(e):  # never send a refused MPIN again: that can lock the account
                ind_session.forget_mpin(client_id)
            if "lock" in str(e).lower():
                tries_left = 0
        print(f"\n{problem}\n")
        if not tries_left:
            raise LoginRequired("Not logged in.") from problem
    ind_session.save(token, expires)
    ind_session.save_client_id(client_id)
    if not stored and not ind_session.save_mpin(client_id, mpin):
        print("This computer has no password store, so the MPIN is asked for every time.")
    until = datetime.fromtimestamp(expires, IST)
    print(f"Logged in until {until.strftime('%d %b %H:%M')}.\n")


def ensure_login() -> None:
    """Called when the agent starts: ask for a login only if there is no working one."""
    try:
        verify_login()
    except LoginRequired:
        if not sys.stdin.isatty():
            raise
        log_in()
        verify_login()


def start_check() -> None:
    """A refused login stops the agent. A fault at INDmoney does not: it may pass before the
    market opens, and no order is simulated without a price."""
    try:
        ensure_login()
    except LoginRequired:
        raise
    except IndmoneyError as e:
        print(f"WARNING: INDmoney could not confirm the login, starting anyway: {e}")


async def check() -> bool:
    """Try each part of the connection on its own. Returns True if all of them work."""
    broker = IndmoneyBroker()
    client = DataClient(ind_session.load())
    share = IndInstrument("2885", "EQUITY", "RELIANCE-EQ")
    nifty = IndInstrument("40000001", "INDEX", "NIFTY 50")
    works = True

    async def part(name: str, step) -> None:
        nonlocal works
        try:
            print(f"OK      {name}: {await step}")
        except LoginRequired:
            raise  # nothing else can work
        except PaytmError as e:
            works = False
            print(f"FAILED  {name}: {e}")

    async def price(instrument) -> str:
        row = (await client.quotes([instrument])).get(instrument.token)
        if row is None:
            raise IndmoneyError("no price in the answer")
        return str(row["last_price"])

    async def candles(token: str) -> str:
        now = datetime.now(IST)
        start = now - timedelta(days=5)
        rows = await client.candles(token, 1, start, now)
        if not rows:
            raise IndmoneyError("none in the last 5 days")
        return f"{len(rows)}, the last from {rows[-1][0].strftime('%d %b %H:%M')}"

    async def contracts() -> str:
        await broker.connect()
        watched = broker._master.watched()
        indices = [i for i in watched if i.kind == "INDEX"]
        return f"{len(watched) - len(indices)} stocks with options, {len(indices)} indices"

    option = None

    async def chain() -> str:
        nonlocal option
        rows = (await broker.chain("RELIANCE", "", 1))["contracts"]
        option = next((c for c in rows if c["ltp"]), None)
        if option is None:
            raise IndmoneyError("no option prices for RELIANCE")
        return (f"{option['tradingsymbol']} at {option['ltp']}, bid {option['bid']}, "
                f"ask {option['ask']}, OI {option['oi']}, lot {option['lot_size']}")

    try:
        await part("Share price, RELIANCE", price(share))
        await part("Index price, NIFTY 50", price(nifty))
        await part("One-minute candles, RELIANCE", candles(share.token))
        await part("One-minute candles, NIFTY 50", candles(nifty.token))
        await part("Contract list", contracts())
        if broker._master is None:
            print("SKIPPED Option prices and candles: they need the contract list")
        else:
            await part("Option prices", chain())
            if option:
                await part("One-minute candles, option", candles(option["symboltoken"]))
        if datetime.now(IST).strftime("%H:%M") < "09:16":
            print("\nCheck again after 09:16 to see whether today's candles arrive.")
        return works
    finally:
        await client.close()
        await broker.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Log in to INDmoney for today.")
    parser.add_argument("--check", action="store_true", help="only test the login")
    parser.add_argument("--forget", action="store_true", help="remove the MPIN, ID and token")
    args = parser.parse_args()
    load_dotenv()
    if args.forget:
        ind_session.forget_mpin(ind_session.client_id())
        ind_session.forget_client_id()
        ind_session.forget()
        print("Removed the stored MPIN, Client ID and token.")
        return 0
    try:
        if not args.check:
            log_in()
        try:
            verify_login()
        except LoginRequired:
            raise
        except IndmoneyError as e:
            print(f"WARNING: the login could not be confirmed: {e}\n")
        return 0 if asyncio.run(check()) else 1
    except PaytmError as e:
        print(f"\n{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
