"""The daily INDmoney (INDstocks) token.

It comes from the login command, which keeps it on this computer until it expires at
07:00 IST, or from INDMONEY_ACCESS_TOKEN in .env.

Unlike Paytm Money, INDmoney has no read-only token: this one can place orders from a
static IP address registered with INDmoney. This package has no code that sends an order.
"""

import json
import os
import time

import keyring
from keyring.errors import KeyringError

from odta.broker.paytm.session import PaytmError, home

KEYRING_SERVICE = "odta-indmoney"
LOGIN_COMMAND = "python -m odta.broker.indmoney.login"
TOKEN_PAGE = "https://www.indstocks.com/app/api-trading/access-tokens"


class IndmoneyError(PaytmError):
    """INDmoney refused a request, or returned data that cannot be used.

    A PaytmError, because both brokers share the MCP tools that report it."""


class LoginRequired(IndmoneyError):
    def __init__(self, why: str):
        super().__init__(f"{why} Log in to INDmoney: {LOGIN_COMMAND}")


class ClientRefused(LoginRequired):
    """INDmoney does not accept the Client ID. The MPIN and the code were not checked."""

    def __init__(self):
        IndmoneyError.__init__(
            self,
            "INDmoney does not know this Client ID, or TOTP is not switched on. Your MPIN and "
            f"code are not the problem. On {TOKEN_PAGE} finish 'Setup TOTP' until the page "
            "shows a Client ID, then log in again and paste that ID.",
        )


def setting(name: str) -> str:
    """A value from .env, or nothing if it still holds the example text."""
    value = os.environ.get(name, "").strip()
    return "" if value.startswith("your-") else value


def _client_file():
    return home() / "indmoney_client_id.txt"


def client_id() -> str:
    """The ID that last logged in, or the one in .env. It is not a password."""
    try:
        saved = _client_file().read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        saved = ""
    return saved or setting("INDMONEY_CLIENT_ID")


def save_client_id(value: str) -> None:
    _client_file().write_text(value, encoding="utf-8")


def forget_client_id() -> None:
    _client_file().unlink(missing_ok=True)


# The owner chose on 2026-12-31 to keep the MPIN in the password store of the operating system
# (Windows Credential Manager). The TOTP secret is never kept: the code needs the phone.
def saved_mpin(client: str) -> str:
    try:
        return keyring.get_password(KEYRING_SERVICE, client) or ""
    except KeyringError:
        return ""


def save_mpin(client: str, mpin: str) -> bool:
    try:
        keyring.set_password(KEYRING_SERVICE, client, mpin)
    except KeyringError:
        return False
    return True


def forget_mpin(client: str) -> None:
    try:
        keyring.delete_password(KEYRING_SERVICE, client)
    except KeyringError:
        pass  # nothing was stored


def _file():
    return home() / "indmoney_session.json"


def save(token: str, expires: float) -> None:
    path = _file()
    path.unlink(missing_ok=True)
    # Created private to this user (on Windows, the user's home folder already is)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "expires": expires}, f)


def saved_token() -> str | None:
    """The token from the login command, if it has not expired."""
    try:
        data = json.loads(_file().read_text())
        return data["token"] if float(data["expires"]) > time.time() else None
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return None


def forget() -> None:
    _file().unlink(missing_ok=True)


def load() -> str:
    """Return a token, or raise LoginRequired. INDmoney may still refuse it."""
    token = saved_token() or setting("INDMONEY_ACCESS_TOKEN")
    if not token:
        raise LoginRequired("Not logged in, or the login has expired.")
    return token
