"""Paytm Money REST calls. Read only: there is no order call here."""

import asyncio
import time

import httpx

from odta.broker.paytm.session import LoginRequired, PaytmError, Session

HOST = "https://developer.paytmmoney.com"
LOGIN_URL = "https://login.paytmmoney.com/merchant-login"

# A 2023 broker review quotes 10 calls a second and 200 a minute. Stay under both.
MIN_SECONDS_BETWEEN_CALLS = 0.3
QUOTES_PER_CALL = 25


def _json(response: httpx.Response) -> dict:
    if response.status_code in (401, 403):
        raise LoginRequired(f"Paytm Money refused the login (HTTP {response.status_code}).")
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code != 200 or not isinstance(body, dict):
        raise PaytmError(f"HTTP {response.status_code}: {response.text[:200]}")
    return body


def exchange_token(api_key: str, api_secret: str, request_token: str, transport=None) -> Session:
    """Turn the one-time token from the browser login into today's session."""
    with httpx.Client(transport=transport, timeout=30) as client:
        try:
            response = client.post(
                f"{HOST}/accounts/v2/gettoken",
                json={
                    "api_key": api_key,
                    "api_secret_key": api_secret,
                    "request_token": request_token,
                },
            )
        except httpx.HTTPError as e:
            raise PaytmError(f"Cannot reach Paytm Money: {e}") from e
    body = _json(response)
    missing = [k for k in ("read_access_token", "public_access_token") if not body.get(k)]
    if missing:
        raise PaytmError(f"The login answer has no {' or '.join(missing)}.")
    return Session(body["read_access_token"], body["public_access_token"])


def download_security_master(transport=None) -> str:
    """The public list of every instrument, as CSV text."""
    with httpx.Client(transport=transport, timeout=120) as client:
        try:
            response = client.get(f"{HOST}/data/v1/scrips/security_master.csv")
        except httpx.HTTPError as e:
            raise PaytmError(f"Cannot download the instrument list: {e}") from e
    if response.status_code != 200:
        raise PaytmError(f"Cannot download the instrument list: HTTP {response.status_code}")
    return response.text


class QuoteClient:
    def __init__(self, session: Session, transport=None):
        self._client = httpx.AsyncClient(
            base_url=HOST,
            headers={"x-jwt-token": session.read_token},
            transport=transport,
            timeout=15,
        )
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    async def quotes(self, instruments: list) -> dict[str, dict]:
        """Full quotes by instrument token. An instrument with no price is left out."""
        found = {}
        # Paytm Money numbers indices and shares separately (13 is both NIFTY and ABB), and
        # the answer carries only the number. So the two are never asked for together.
        for is_index in (True, False):
            group = [i for i in instruments if (i.kind == "INDEX") == is_index]
            for start in range(0, len(group), QUOTES_PER_CALL):
                batch = group[start:start + QUOTES_PER_CALL]
                rows = await self._live_prices(",".join(i.preference for i in batch))
                by_id = {str(row.get("security_id")): row for row in rows}
                for instrument in batch:
                    row = by_id.get(instrument.security_id)
                    try:
                        if row and float(row["last_price"]) > 0:
                            found[instrument.token] = row
                    except (KeyError, TypeError, ValueError):
                        pass
        return found

    async def _live_prices(self, preferences: str) -> list[dict]:
        async with self._lock:
            wait = self._last_call + MIN_SECONDS_BETWEEN_CALLS - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()
            try:
                response = await self._client.get(
                    "/data/v1/price/live", params={"mode": "FULL", "pref": preferences}
                )
            except httpx.HTTPError as e:
                raise PaytmError(f"Cannot reach Paytm Money: {type(e).__name__} {e}") from e
        data = _json(response).get("data")
        if not isinstance(data, list):
            raise PaytmError("The price answer has no data.")
        return [row for row in data if isinstance(row, dict)]

    async def close(self) -> None:
        await self._client.aclose()
