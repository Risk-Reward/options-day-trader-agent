"""Gemini failures: against a local HTTP server first, then through whole paper days."""

import asyncio
import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from google.adk.models import LlmRequest
from google.genai import errors, types

from odta.agents import llm
from odta.agents.llm import NOT_DONE, ModelUnavailable, PatientGemini
from odta.constants import StateKeys
from odta.risk.stop_watcher import StopWatcher
from odta.tools.paper_tracker import set_stop_loss
from tests.test_session_flow import BUY, Day, ScriptedLlm
from tests.trading_helpers import CE

OK = (200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}}]})
OVERLOADED = (503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "high demand"}})


def quota(quota_id, delay):
    return (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
    ]}})


PER_MINUTE = quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "34s")
PER_DAY = quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "34s")


@pytest.fixture
def gemini(monkeypatch, set_clock):
    """The real Gemini client, talking to a local server that plays a list of answers."""
    answers, waits = [], []
    clock = set_clock(10)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            code, body = answers.pop(0)
            if code is None:
                return  # drop the connection
            body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_API_KEY", "test")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    fake_sleep(monkeypatch, clock, waits.append)

    def ask(script, patience=60, stop_at="15:00"):
        answers[:] = script
        model = PatientGemini(
            model="gemini-3.6-flash", patience_seconds=patience, stop_at=stop_at,
            base_url=f"http://127.0.0.1:{server.server_port}",
        )
        content = types.Content(role="user", parts=[types.Part(text="hello")])
        request = LlmRequest(model=model.model, contents=[content])

        async def run():
            return [r async for r in model.generate_content_async(request)]

        return asyncio.run(run())[0].content.parts[0].text

    ask.waits, ask.clock = waits, clock
    yield ask
    server.shutdown()
    server.server_close()


def fake_sleep(monkeypatch, clock, on_sleep):
    async def sleep(seconds):
        clock.current += timedelta(seconds=seconds)
        result = on_sleep(seconds)
        if asyncio.iscoroutine(result):
            await result

    fake = type("FakeAsyncio", (), {"sleep": staticmethod(sleep), "timeout": asyncio.timeout})
    monkeypatch.setattr(llm, "asyncio", fake)


def test_overload_and_dropped_connection_are_retried_with_longer_waits(gemini):
    dropped = (None, None)  # the client itself retries the first one without a wait
    assert gemini([OVERLOADED, OVERLOADED, dropped, dropped, OK]) == "hi"
    assert gemini.waits == [5, 10, 20]


def test_per_minute_quota_waits_as_long_as_google_asks(gemini):
    assert gemini([PER_MINUTE, OK]) == "hi"
    assert gemini.waits == [35]


def test_daily_quota_gives_up_at_once(gemini):
    with pytest.raises(ModelUnavailable, match="quota for today"):
        gemini([PER_DAY], patience=6 * 3600)
    assert gemini.waits == []


def test_long_overload_gives_up_within_the_patience(gemini):
    with pytest.raises(ModelUnavailable, match="did not recover"):
        gemini([OVERLOADED] * 20)
    assert sum(gemini.waits) <= 60


def test_waiting_never_passes_the_square_off_time(gemini):
    gemini.clock.current = gemini.clock.current.replace(hour=14, minute=59)
    with pytest.raises(ModelUnavailable):
        gemini([OVERLOADED] * 20, patience=6 * 3600)
    assert sum(gemini.waits) < 60


def test_permanent_errors_are_not_retried(gemini):
    with pytest.raises(errors.ClientError):
        gemini([(404, {"error": {"code": 404, "status": "NOT_FOUND", "message": "no model"}})])
    assert gemini.waits == []


def test_a_call_that_never_answers_is_cut_off(monkeypatch, set_clock):
    set_clock(10)
    monkeypatch.setattr(llm, "CALL_SECONDS", 0.05)

    async def hang(self, request, stream=False):
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr(llm.Gemini, "generate_content_async", hang)

    async def run():
        model = PatientGemini(model="m", patience_seconds=0)
        return [r async for r in model.generate_content_async(None)]

    with pytest.raises(ModelUnavailable, match="TimeoutError"):
        asyncio.run(run())


UNAVAILABLE = ModelUnavailable("503 UNAVAILABLE")


def test_trader_skips_turns_and_trades_when_gemini_is_back(
    trading_db, tmp_path, monkeypatch, set_clock
):
    day = Day(tmp_path, monkeypatch, set_clock(11))
    day.trader.script = [UNAVAILABLE, UNAVAILABLE, BUY]
    day.root.find_agent("eod_agent").model = ScriptedLlm(script=[UNAVAILABLE])

    state = asyncio.run(day.run())

    assert state[StateKeys.STOP_REASON] == "square_off_time"
    assert state["daily_summary"] == NOT_DONE
    assert trading_db.execute("SELECT status FROM paper_positions").fetchall() == [("CLOSED",)]


@pytest.mark.parametrize("agent", ["market_scanner", "watchlist_finalizer"])
def test_no_trading_without_a_watchlist(trading_db, tmp_path, monkeypatch, set_clock, agent):
    day = Day(tmp_path, monkeypatch, set_clock(11))
    day.root.find_agent(agent).model = ScriptedLlm(script=[UNAVAILABLE])
    day.trader.script = [BUY]

    state = asyncio.run(day.run())

    assert day.trader.turns == 0
    assert state[StateKeys.STOP_REASON] == "square_off_time"
    assert trading_db.execute("SELECT * FROM paper_positions").fetchall() == []


def test_loss_limit_still_works_while_gemini_is_out(trading_db, tmp_path, monkeypatch, set_clock):
    def fall(day):
        if len(day.sleeps) == 3:
            day.price_file.write_text("89")

    day = Day(tmp_path, monkeypatch, set_clock(11), on_sleep=fall)
    day.trader.script = [BUY] + [UNAVAILABLE] * 400

    state = asyncio.run(day.run())

    assert state[StateKeys.STOP_REASON] == "max_loss_breached"
    assert state[StateKeys.OPEN_POSITIONS_COUNT] == 0


def test_stop_loss_sells_while_the_scanner_waits_after_a_restart(
    trading_db, tmp_path, monkeypatch, set_clock
):
    """A position is already open, and Gemini is overloaded when the agent starts again."""
    clock = set_clock(11)
    trading_db.execute(
        "INSERT INTO paper_positions (trade_date, symbol, option_symbol, transaction_type, "
        "quantity, entry_price, entry_time, symbol_token, status) VALUES "
        "('2026-02-12', 'RELIANCE', ?, 'BUY', 500, 100, '2026-02-12 10:00', '1234', 'OPEN')",
        [CE],
    )
    assert set_stop_loss(CE, 95)["status"] == "success"
    day = Day(tmp_path, monkeypatch, clock)
    day.price_file.write_text("94")
    book = day.root.find_agent("square_off").book
    sales = []

    async def check_stops(seconds):
        sales.extend(await StopWatcher(book).check())

    fake_sleep(monkeypatch, clock, check_stops)
    replies = [errors.ServerError(503, OVERLOADED[1]), "candidates"]

    async def answer(self, request, stream=False):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        yield llm.LlmResponse(content=llm.text_content(reply))

    monkeypatch.setattr(llm.Gemini, "generate_content_async", answer)
    day.root.find_agent("market_scanner").model = PatientGemini(
        model="m", patience_seconds=3600, stop_at="15:00"
    )

    state = asyncio.run(day.run())

    assert [s["option_symbol"] for s in sales] == [CE]
    assert state["watchlist_candidates"] == "candidates"
