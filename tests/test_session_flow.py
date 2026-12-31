"""Runs whole paper days through the real agent tree.

The LLM is scripted, the broker is a local fake MCP server, and the clock is simulated.
"""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from odta.agents import root_agent as root_module
from odta.constants import StateKeys
from odta.models.config import AppConfig
from tests.trading_helpers import CE, order


class ScriptedLlm(BaseLlm):
    """Plays one list of actions. Each action is text, or a (tool, args) call."""

    model: str = "gemini-2.5-flash"
    script: list = []
    turns: int = 0
    requests: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.turns += 1
        self.requests.append(str(llm_request.contents) + str(llm_request.config.system_instruction))
        action = self.script.pop(0) if self.script else "done"
        if isinstance(action, Exception):
            raise action
        part = (
            types.Part(text=action)
            if isinstance(action, str)
            else types.Part(function_call=types.FunctionCall(name=action[0], args=action[1]))
        )
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


class Day:
    def __init__(self, tmp_path, monkeypatch, clock, on_sleep=None, config=None):
        self.price_file = tmp_path / "price"
        self.price_file.write_text("100")
        monkeypatch.setenv("FAKE_BROKER_PRICE_FILE", str(self.price_file))
        self.sleeps = []

        async def sleep(seconds):
            self.sleeps.append(seconds)
            clock.current += timedelta(seconds=seconds)
            if on_sleep:
                on_sleep(self)

        fake_asyncio = type("FakeAsyncio", (), {"sleep": staticmethod(sleep)})
        for module in ("loop_controller", "market_gate"):
            monkeypatch.setattr(f"odta.agents.{module}.asyncio", fake_asyncio)

        config = config or AppConfig(
            llm={"model": "unused"},
            database={"path": "unused"},
            broker={"mcp_server_path": str(Path(__file__).parent / "fake_broker")},
        )
        monkeypatch.setattr(root_module, "load_config", lambda: config)
        self.root = root_module.build_root_agent()
        self.trader = ScriptedLlm()
        for name in ("diary_reader", "market_scanner", "news_analyst", "watchlist_finalizer",
                     "eod_agent"):
            if agent := self.root.find_agent(name):  # universe nifty has fewer agents
                agent.model = ScriptedLlm()
        self.root.find_agent("trader").model = self.trader

    async def run(self):
        sessions = InMemorySessionService()
        runner = Runner(agent=self.root, app_name="odta", session_service=sessions)
        session = await sessions.create_session(app_name="odta", user_id="u")
        message = types.Content(role="user", parts=[types.Part(text="Begin")])
        self.authors = []
        try:
            async for event in runner.run_async(
                user_id="u", session_id=session.id, new_message=message
            ):
                self.authors.append(event.author)
        finally:
            await runner.close()
        session = await sessions.get_session(app_name="odta", user_id="u", session_id=session.id)
        return session.state


BUY = ("place_order", order())


def test_position_left_open_is_squared_off_at_1500(trading_db, tmp_path, monkeypatch, set_clock):
    clock = set_clock(8, 50)
    day = Day(tmp_path, monkeypatch, clock)
    day.trader.script = [BUY]

    state = asyncio.run(day.run())

    assert day.sleeps[0] == 25 * 60  # the gate waited for 09:15
    assert clock.current.strftime("%H:%M") == "15:00"
    assert state[StateKeys.STOP_REASON] == "square_off_time"
    assert state[StateKeys.SQUARE_OFF_RESULT] == "All positions are closed."
    assert trading_db.execute("SELECT status, quantity FROM paper_positions").fetchall() == [
        ("CLOSED", 500)
    ]
    assert day.authors[-1] == "eod_agent"


def test_loss_limit_ends_the_day(trading_db, tmp_path, monkeypatch, set_clock):
    clock = set_clock(11)
    day = Day(tmp_path, monkeypatch, clock, on_sleep=lambda d: d.price_file.write_text("89"))
    day.trader.script = [BUY]

    state = asyncio.run(day.run())

    assert state[StateKeys.STOP_REASON] == "max_loss_breached"
    assert state[StateKeys.DAILY_PNL] == -5500
    assert state[StateKeys.OPEN_POSITIONS_COUNT] == 0
    assert clock.current.strftime("%H:%M") == "11:01"


@pytest.mark.parametrize("hour,day_of_month,reason", [(11, 14, "weekend"), (16, 12, "market_closed")])
def test_trader_never_runs_when_market_is_closed(
    trading_db, tmp_path, monkeypatch, set_clock, hour, day_of_month, reason
):
    day = Day(tmp_path, monkeypatch, set_clock(hour, day=day_of_month))
    state = asyncio.run(day.run())
    assert state[StateKeys.STOP_REASON] == reason
    assert day.trader.turns == 0


def test_square_off_works_after_the_llm_fails(trading_db, tmp_path, monkeypatch, set_clock):
    """main.py calls square_off_all when a session raises."""
    day = Day(tmp_path, monkeypatch, set_clock(11))
    day.trader.script = [BUY, RuntimeError("quota exceeded")]

    async def run_and_recover():
        with pytest.raises(RuntimeError):
            await day.run()
        return await day.root.find_agent("square_off").book.square_off_all()

    assert asyncio.run(run_and_recover())["complete"]
    assert trading_db.execute("SELECT option_symbol, status FROM paper_positions").fetchall() == [
        (CE, "CLOSED")
    ]


def test_failed_news_search_does_not_end_the_session(
    trading_db, tmp_path, monkeypatch, set_clock
):
    """Both ways to reach the news agent: the pre-market step and the trader's tool."""
    day = Day(tmp_path, monkeypatch, set_clock(8, 50))
    quota = RuntimeError("429 RESOURCE_EXHAUSTED")
    day.root.find_agent("news_analyst").model.script = [quota]
    news_tool = next(
        t for t in day.root.find_agent("trader").tools if getattr(t, "name", "") == "news_analyst"
    )
    news_tool.agent.model = ScriptedLlm(script=[quota])
    day.trader.script = [("news_analyst", {"request": "news on RELIANCE"}), BUY]

    state = asyncio.run(day.run())

    assert "NEWS UNAVAILABLE" in state["news_analysis"]
    finalizer = day.root.find_agent("watchlist_finalizer").model
    assert "NEWS UNAVAILABLE" in finalizer.requests[0]
    assert "NEWS UNAVAILABLE" in day.trader.requests[0]
    assert news_tool.agent.model.turns == 1
    assert state[StateKeys.STOP_REASON] == "square_off_time"
    assert trading_db.execute("SELECT status FROM paper_positions").fetchall() == [("CLOSED",)]


def test_failed_nse_filings_do_not_end_the_session(trading_db, tmp_path, monkeypatch, set_clock):
    def offline(*args):
        raise OSError("offline")

    monkeypatch.setattr("odta.tools.company_news.download", offline)
    day = Day(tmp_path, monkeypatch, set_clock(8, 50))
    news = day.root.find_agent("news_analyst").model
    news.script = [("get_company_news", {"symbols": ["RELIANCE"]}), "no filings were read"]

    state = asyncio.run(day.run())

    assert "no news was checked" in news.requests[1]
    assert state["news_analysis"] == "no filings were read"
    assert state[StateKeys.STOP_REASON] == "square_off_time"
