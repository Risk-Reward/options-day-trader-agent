"""Daily INDmoney login: python -m odta.broker.indmoney.login

Asks for the MPIN and the 6-digit code from your authenticator app, and keeps only the
token they give, which expires at 07:00 IST. Then it checks that prices and candles arrive.
Use --check to test the login without logging in again.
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
from odta.broker.indmoney.session import IndmoneyError, LoginRequired
from odta.broker.paytm.session import PaytmError
from odta.constants import IST

TOKEN_PAGE = "https://www.indstocks.com/app/api-trading/access-tokens"


def log_in() -> None:
    client_id = ind_session.setting("INDMONEY_CLIENT_ID")
    if not client_id:
        raise IndmoneyError(
            f"Set INDMONEY_CLIENT_ID in the .env file first. It is shown on {TOKEN_PAGE} "
            "after the TOTP setup."
        )
    print("Log in to INDmoney. What you type is not shown and not saved.")
    mpin = getpass.getpass("MPIN: ").strip()
    code = getpass.getpass("6-digit code from the authenticator app: ").strip().replace(" ", "")
    ind_session.save(*generate_token(client_id, mpin, code))
    print("Logged in until 07:00.\n")


def ensure_login() -> None:
    """Called when the agent starts: ask for a login only if there is no working one."""
    try:
        verify_login()
    except LoginRequired:
        if not (sys.stdin.isatty() and ind_session.setting("INDMONEY_CLIENT_ID")):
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
    args = parser.parse_args()
    load_dotenv()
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
