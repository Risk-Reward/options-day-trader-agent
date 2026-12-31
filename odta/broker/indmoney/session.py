"""The daily INDmoney (INDstocks) token.

It comes from the login command, which keeps it on this computer until it expires at
07:00 IST, or from INDMONEY_ACCESS_TOKEN in .env.

Unlike Paytm Money, INDmoney has no read-only token: this one can place orders from a
static IP address registered with INDmoney. This package has no code that sends an order.
"""

import json
import os
import time

from odta.broker.paytm.session import PaytmError, home

LOGIN_COMMAND = "python -m odta.broker.indmoney.login"


class IndmoneyError(PaytmError):
    """INDmoney refused a request, or returned data that cannot be used.

    A PaytmError, because both brokers share the MCP tools that report it."""


class LoginRequired(IndmoneyError):
    def __init__(self, why: str):
        super().__init__(f"{why} Log in to INDmoney: {LOGIN_COMMAND}")


def setting(name: str) -> str:
    """A value from .env, or nothing if it still holds the example text."""
    value = os.environ.get(name, "").strip()
    return "" if value.startswith("your-") else value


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
