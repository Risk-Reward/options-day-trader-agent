"""The daily Paytm Money login, kept on this computer.

Only the read token and the price feed token are stored. Paytm Money's order endpoints
need the third token (access_token), which is dropped after login, so nothing that uses
this session can place a real order.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from odta.constants import IST

LOGIN_COMMAND = "python -m odta.broker.paytm.login"


class PaytmError(Exception):
    """Paytm Money refused a request, or returned data that cannot be used."""


class LoginRequired(PaytmError):
    def __init__(self, why: str):
        super().__init__(f"{why} Log in to Paytm Money: {LOGIN_COMMAND}")


@dataclass
class Session:
    read_token: str
    feed_token: str


def home() -> Path:
    """Where the login, the instrument list and the candles are kept, outside the repository."""
    path = Path(os.environ.get("ODTA_HOME") or Path.home() / ".odta")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _file() -> Path:
    return home() / "paytm_session.json"


def save(session: Session) -> None:
    path = _file()
    path.unlink(missing_ok=True)
    # Created private to this user (on Windows, the user's home folder already is)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(
            {
                "date": datetime.now(IST).date().isoformat(),
                "read_token": session.read_token,
                "feed_token": session.feed_token,
            },
            f,
        )


def load() -> Session:
    """Return today's session, or raise LoginRequired."""
    try:
        data = json.loads(_file().read_text())
        session = Session(data["read_token"], data["feed_token"])
        day = data["date"]
    except FileNotFoundError:
        raise LoginRequired("Not logged in.") from None
    except (ValueError, KeyError, TypeError):
        raise LoginRequired("The saved login cannot be read.") from None
    if day != datetime.now(IST).date().isoformat():
        raise LoginRequired("The saved login is from an earlier day.")
    return session
