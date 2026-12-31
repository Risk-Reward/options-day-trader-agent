"""The Gemini model all agents use. It waits out overloads instead of ending the session.

The live chart, the stop watcher and everything else in the process keep running during a wait.
"""

import asyncio
import logging
import re
from datetime import datetime, timedelta

import httpx
from google.adk.models import Gemini, LlmResponse
from google.genai import errors

from odta.agents.messages import text_content
from odta.constants import IST, parse_time_str

logger = logging.getLogger("odta")

TEMPORARY_CODES = {408, 429, 500, 502, 503, 504, 529}
FIRST_WAIT_SECONDS = 5
LONGEST_WAIT_SECONDS = 60
CALL_SECONDS = 180  # the Gemini client itself has no time limit

# How long one agent keeps trying. The trader gives up soon, because the loss limit is
# checked between its turns, and the loop starts a new turn a minute or two later.
TRADER_PATIENCE = 60
PRE_MARKET_PATIENCE = 6 * 3600
EOD_PATIENCE = 1800

NOT_DONE = "NOT DONE: the language model was unavailable, so this step has no result."

_NETWORK_ERRORS = (OSError, TimeoutError, httpx.TransportError)
try:
    import httpx2  # newer google-genai versions use it in place of httpx

    _NETWORK_ERRORS += (httpx2.TransportError,)
except ImportError:
    pass
try:
    import aiohttp

    _NETWORK_ERRORS += (aiohttp.ClientConnectionError,)
except ImportError:
    pass


class ModelUnavailable(Exception):
    """Gemini stayed overloaded or unreachable, or the day's quota is used up."""


def _quota_details(error: Exception) -> tuple[bool, float | None]:
    """Return whether a daily quota is used up, and the wait Google asks for in seconds."""
    details = getattr(error, "details", None)
    details = details.get("error", details) if isinstance(details, dict) else {}
    daily, wait = False, None
    for item in details.get("details") or []:
        for violation in item.get("violations") or []:
            daily = daily or "PerDay" in str(violation.get("quotaId"))
        if match := re.fullmatch(r"([\d.]+)s", str(item.get("retryDelay"))):
            wait = float(match[1])
    return daily, wait


class PatientGemini(Gemini):
    patience_seconds: float
    # HH:MM. No call or wait goes past it, so that the square-off starts on time.
    stop_at: str | None = None

    def _seconds_to_stop(self) -> float | None:
        """None if there is no stop time, or it has passed."""
        if self.stop_at is None:
            return None
        now = datetime.now(IST)
        stop = IST.localize(datetime.combine(now.date(), parse_time_str(self.stop_at)))
        seconds = (stop - now).total_seconds()
        return seconds if seconds > 0 else None

    async def _call_once(self, llm_request, stream) -> list[LlmResponse]:
        limit = min(CALL_SECONDS, self._seconds_to_stop() or CALL_SECONDS)
        responses = []
        async with asyncio.timeout(limit):
            async for response in super().generate_content_async(llm_request, stream):
                responses.append(response)
        return responses

    async def generate_content_async(self, llm_request, stream=False):
        to_stop = self._seconds_to_stop()
        patience = self.patience_seconds
        if self.stop_at is not None:
            # After the stop time there is nothing left to wait for.
            patience = min(patience, TRADER_PATIENCE if to_stop is None else to_stop)
        give_up_at = datetime.now(IST) + timedelta(seconds=patience)
        backoff = FIRST_WAIT_SECONDS

        while True:
            try:
                responses = await self._call_once(llm_request, stream)
                break
            except (errors.APIError, *_NETWORK_ERRORS) as e:
                if isinstance(e, errors.APIError) and e.code not in TEMPORARY_CODES:
                    raise
                error = e
            reason = f"{getattr(error, 'code', '')} {getattr(error, 'status', '')}".strip()
            reason = reason or type(error).__name__
            daily, asked = _quota_details(error)
            if daily:
                raise ModelUnavailable(f"The Gemini quota for today is used up ({reason})") from error
            wait = max(backoff, asked + 1 if asked else 0)
            if datetime.now(IST) + timedelta(seconds=wait) >= give_up_at:
                raise ModelUnavailable(f"Gemini did not recover in time ({reason})") from error
            logger.warning("Gemini is unavailable (%s). Trying again in %.0f s.", reason, wait)
            await asyncio.sleep(wait)
            backoff = min(backoff * 2, LONGEST_WAIT_SECONDS)

        for response in responses:
            yield response


def build_model(config, patience_seconds: float, stop_at_square_off: bool = True):
    return PatientGemini(
        model=config.llm.model,
        patience_seconds=patience_seconds,
        stop_at=config.guardrails.square_off_time if stop_at_square_off else None,
    )


def continue_without_model(callback_context, llm_request, error):
    """End this agent's turn, not the session, when Gemini is unavailable.

    Any other error, such as a wrong model name, still ends the session.
    """
    if not isinstance(error, ModelUnavailable):
        return None
    logger.error("%s skipped: %s", callback_context.agent_name, error)
    return LlmResponse(content=text_content(NOT_DONE))
