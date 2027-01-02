"""INDmoney (INDstocks) REST calls. Read only: there is no order call here.

Written from https://api-docs.indstocks.com.
"""

import asyncio
import time
from datetime import datetime, timedelta

import httpx

from odta.broker.indmoney import session as ind_session
from odta.broker.indmoney.session import ClientRefused, IndmoneyError, LoginRequired
from odta.constants import IST

HOST = "https://api.indstocks.com"
TOKEN_URL = "https://api.indmoney.com/generate/token"

MIN_SECONDS_BETWEEN_CALLS = 0.25  # the limit is 5 calls a second
QUOTES_PER_CALL = 500  # the limit is 1000
# Longest period per call, for the intervals used here. A longer one is cut without an error.
MAX_DAYS = {60: 15}
DEFAULT_MAX_DAYS = 7


def _json(response: httpx.Response) -> dict:
    if response.status_code in (401, 403) or "TokenException" in response.text[:500]:
        raise LoginRequired(f"INDmoney refused the login (HTTP {response.status_code}).")
    if response.status_code == 429:
        raise IndmoneyError("INDmoney's rate limit was reached. Try again in a few seconds.")
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code != 200 or not isinstance(body, dict):
        raise IndmoneyError(f"HTTP {response.status_code}: {response.text[:200]}")
    return body


def _number(value) -> float | None:
    """INDmoney sends some numbers as text, such as "2,318"."""
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def generate_token(client_id: str, mpin: str, code: str, transport=None) -> tuple[str, float]:
    """Turn the MPIN and the authenticator code into a token and its expiry time."""
    with httpx.Client(transport=transport, timeout=30) as client:
        try:
            response = client.post(
                TOKEN_URL, headers={"x-api-key": client_id}, json={"mpin": mpin, "totp": code}
            )
        except httpx.HTTPError as e:
            raise IndmoneyError(f"Cannot reach INDmoney: {type(e).__name__}") from e
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if response.status_code == 403:
        raise ClientRefused()
    if response.status_code != 200:
        reason = body.get("message") or "no reason given"
        raise IndmoneyError(f"INDmoney refused the login (HTTP {response.status_code}): {reason}")
    expires = _number(body.get("expires_in"))
    if not body.get("token") or not expires:
        raise IndmoneyError("The login answer has no token or no expiry time.")
    return body["token"], expires


def verify_login(transport=None) -> None:
    """Ask INDmoney whether the token works, with a price. If a saved one was replaced on
    the website, drop it and try the one in .env.

    Not with /user/profile: that call has failed with a server error (HTTP 512) for a new
    token, and the agent does not need it."""
    while True:
        token = ind_session.load()
        try:
            _json(_get("/market/quotes/full?scrip-codes=NSE_2885", token, transport, timeout=30))
            return
        except LoginRequired:
            if ind_session.saved_token() != token:
                raise
            ind_session.forget()


def download_instruments(source: str, token: str, transport=None) -> str:
    """The list of instruments (equity, fno or index), as CSV text."""
    response = _get(f"/market/instruments?source={source}", token, transport, timeout=120)
    if response.status_code != 200 or response.text.lstrip().startswith("{"):
        _json(response)
        raise IndmoneyError(f"The {source} instrument list is not a CSV file.")
    return response.text


def _get(path: str, token: str, transport, timeout: float) -> httpx.Response:
    with httpx.Client(transport=transport, timeout=timeout) as client:
        try:
            return client.get(f"{HOST}{path}", headers={"Authorization": token})
        except httpx.HTTPError as e:
            raise IndmoneyError(f"Cannot reach INDmoney: {type(e).__name__}") from e


def _quote(code: str, row: dict) -> dict | None:
    """One full quote, with the field names the shared broker code reads."""
    price = _number(row.get("live_price"))
    if not price or price <= 0:
        return None
    depth = row.get("market_depth") or {}
    levels = (depth.get(code) or depth).get("depth") or []
    oi, percent = _number(row.get("open_interest")), _number(row.get("open_interest_change"))
    # INDmoney gives the change since yesterday in percent. The chain has it in the unit of oi.
    known = oi is not None and percent is not None and percent > -100
    return {
        "last_price": price,
        "ohlc": {
            "open": _number(row.get("day_open")),
            "high": _number(row.get("day_high")),
            "low": _number(row.get("day_low")),
            "close": _number(row.get("prev_close")),
        },
        "depth": {
            side: [{"price": _number((level.get(side) or {}).get("price"))} for level in levels]
            for side in ("buy", "sell")
        },
        "volume_traded": _number(row.get("volume")),
        "oi": oi,
        "change_oi": round(oi - oi / (1 + percent / 100)) if known else None,
    }


class DataClient:
    def __init__(self, token: str, transport=None):
        self._client = httpx.AsyncClient(
            base_url=HOST, headers={"Authorization": token}, transport=transport, timeout=15
        )
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def quotes(self, instruments: list) -> dict[str, dict]:
        """Full quotes by instrument token. An instrument with no price is left out."""
        found = {}
        codes = [i.token for i in instruments]
        for start in range(0, len(codes), QUOTES_PER_CALL):
            batch = codes[start:start + QUOTES_PER_CALL]
            body = await self._call("/market/quotes/full", {"scrip-codes": ",".join(batch)})
            data = body.get("data") or {}
            for code in batch:
                if isinstance(data.get(code), dict) and (quote := _quote(code, data[code])):
                    found[code] = quote
        return found

    async def candles(self, code: str, minutes: int, start: datetime, end: datetime) -> list:
        """[open time, open, high, low, close, volume] from start up to, not including, end."""
        step = timedelta(days=MAX_DAYS.get(minutes, DEFAULT_MAX_DAYS))
        rows = {}
        while start < end:
            stop = min(start + step, end)
            body = await self._call(
                f"/market/historical/{minutes}minute",
                {
                    "scrip-codes": code,
                    "start_time": int(start.timestamp() * 1000),
                    "end_time": int(stop.timestamp() * 1000),
                },
            )
            for c in ((body.get("data") or {}).get(code) or {}).get("candles") or []:
                try:
                    at = datetime.fromtimestamp(c["ts"], IST)
                    row = [at, *(float(c[k]) for k in "ohlc"), int(c.get("v") or 0)]
                except (KeyError, TypeError, ValueError, OverflowError, OSError) as e:
                    raise IndmoneyError(f"Unreadable candle: {str(c)[:200]}") from e
                if at == stop:
                    continue  # INDmoney includes the end time. The next part has this candle
                if not start - timedelta(minutes=minutes) < at < stop:
                    raise IndmoneyError(f"A candle from {at} is outside the period asked for.")
                rows[at] = row
            start = stop
        return [rows[at] for at in sorted(rows)]

    async def _call(self, path: str, params: dict) -> dict:
        async with self._lock:
            wait = self._last_call + MIN_SECONDS_BETWEEN_CALLS - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()
        # Outside the lock, so that a slow candle request does not hold up a stop-loss price
        try:
            response = await self._client.get(path, params=params)
        except httpx.HTTPError as e:
            raise IndmoneyError(f"Cannot reach INDmoney: {type(e).__name__}") from e
        return _json(response)

    async def close(self) -> None:
        await self._client.aclose()
