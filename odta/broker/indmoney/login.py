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
from odta.broker.indmoney.api import generate_token, verify_login
from odta.broker.indmoney.server import IndmoneyBroker
from odta.broker.indmoney.session import IndmoneyError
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
    except ind_session.LoginRequired:
        if not (sys.stdin.isatty() and ind_session.setting("INDMONEY_CLIENT_ID")):
            raise
        log_in()
        verify_login()


async def check() -> bool:
    """Try each part of the connection. Returns True if all of them work."""
    broker = IndmoneyBroker()
    try:
        share = await broker.ltp("NSE", "RELIANCE", "")
        watched = broker._master.watched()
        indices = [i for i in watched if i.kind == "INDEX"]
        print(f"Instruments: {len(watched) - len(indices)} stocks with options, "
              f"{len(indices)} indices")
        print(f"RELIANCE: {share['ltp']}")
        chain = await broker.chain("RELIANCE", "", 1)
        priced = [c for c in chain["contracts"] if c["ltp"]]
        if not priced:
            raise IndmoneyError("No option prices for RELIANCE.")
        option = priced[0]
        print(f"{option['tradingsymbol']}: {option['ltp']}, bid {option['bid']}, "
              f"ask {option['ask']}, OI {option['oi']}, lot {option['lot_size']}")
        nifty = next((i for i in indices if i.symbol in ("NIFTY 50", "NIFTY")), None)
        if nifty is None:
            raise IndmoneyError("NIFTY 50 is not in the index list.")
        print(f"{nifty.symbol}: {(await broker.ltp('NSE', nifty.symbol, ''))['ltp']}")

        now = datetime.now(IST)
        start = (now - timedelta(days=5)).strftime("%Y-%m-%d 09:15")
        works = True
        for name, token in (
            ("RELIANCE", share["symboltoken"]),
            (option["tradingsymbol"], option["symboltoken"]),
            (nifty.symbol, nifty.token),
        ):
            result = await broker.candles(
                token, "ONE_MINUTE", start, now.strftime("%Y-%m-%d %H:%M")
            )
            rows = result["data"]
            works = works and bool(rows)
            latest = f", the last from {rows[-1][0][:16].replace('T', ' ')}" if rows else ""
            print(f"{name}: {len(rows)} one-minute candles{latest}")
            for note in result["notes"]:
                print(f"  {note}")
        if now.strftime("%H:%M") < "09:16":
            print("Check again after 09:16 to see whether today's candles arrive.")
        return works
    finally:
        await broker.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Log in to INDmoney for today.")
    parser.add_argument("--check", action="store_true", help="only test the login")
    args = parser.parse_args()
    load_dotenv()
    try:
        if not args.check:
            log_in()
        verify_login()
        return 0 if asyncio.run(check()) else 1
    except PaytmError as e:
        print(f"\n{e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
