"""Tests the NSE live market tool against a local MCP server that replays real NSE answers."""

import asyncio
import copy
import json
import socket
import threading
import time
from datetime import datetime

import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP

from odta.constants import IST
from odta.tools import live_market

# Recorded from NSE on 30 Dec 2026, shortened.
INDICES = {
    "nseTimestamp": "30-Dec-2026 15:40:00",
    "indices": {"derivatives": [
        {"indexName": "NIFTY 50", "last": 25078.65, "previousClose": 25274.85, "change": -196.2,
         "percChange": -0.78, "open": 25322.3, "high": 25496.3, "low": 25027.25},
        {"indexName": "NIFTY BANK", "last": 62653.45, "previousClose": 62849.75, "change": -196.3,
         "percChange": -0.31},
    ]},
}
WRAP = {
    "nseTimestamp": "30-Dec-2026 15:40:00",
    "sectoral": {
        "gainers": [{"name": "Nifty Oil and Gas", "last": 10957.9, "percChange": 0.26}],
        "losers": [{"name": "Nifty Metal", "last": 11060.25, "percChange": -2.24}],
    },
    "stocks": {"count": 2667, "advanced": 548, "declined": 2080, "unchanged": 39,
               "updatedAt": "2026-12-30T10:10:32.109226904Z"},
    "vix": {"name": "India VIX", "last": 13.39, "change": 0.29, "percChange": 2.21},
}


@pytest.fixture
def at(monkeypatch):
    def _at(hour, minute):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return IST.localize(datetime(2026, 12, 30, hour, minute))

        monkeypatch.setattr(live_market, "datetime", Clock)

    return _at


@pytest.fixture
def nse(monkeypatch):
    """A real MCP server over HTTP. Tests change its answers."""
    answers = {"indices": copy.deepcopy(INDICES), "wrap": copy.deepcopy(WRAP), "fail": False,
               "wrap_delay": 0, "wrap_fail": False}
    server = FastMCP("fake-nse")

    @server.tool()
    def cm_get_live_indices(group: str, nameFilter: str) -> str:
        if answers["fail"]:
            raise RuntimeError("feed down")
        return json.dumps(answers["indices"])

    @server.tool()
    async def cm_get_market_wrap() -> str:
        await asyncio.sleep(answers["wrap_delay"])
        if answers["wrap_fail"]:
            raise RuntimeError("wrap down")
        return json.dumps(answers["wrap"])

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    web = uvicorn.Server(
        uvicorn.Config(server.streamable_http_app(), port=port, log_level="error")
    )
    thread = threading.Thread(target=web.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not web.started and time.monotonic() < deadline:
        time.sleep(0.02)
    monkeypatch.setattr(live_market, "NSE_LIVE_URL", f"http://127.0.0.1:{port}/mcp")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield answers
    web.should_exit = True
    thread.join(5)


def get():
    return asyncio.run(live_market.get_live_market())


def test_live_values(nse, at):
    at(15, 42)
    assert get() == {
        "status": "success",
        "as_of": "15:40 IST",
        "indices": {
            "NIFTY": {"last": 25078.65, "previousClose": 25274.85, "percChange": -0.78,
                      "open": 25322.3, "high": 25496.3, "low": 25027.25},
            "BANKNIFTY": {"last": 62653.45, "previousClose": 62849.75, "percChange": -0.31},
        },
        "india_vix": {"last": 13.39, "percChange": 2.21},
        "sectors": {"gainers": [{"name": "Nifty Oil and Gas", "percChange": 0.26}],
                    "losers": [{"name": "Nifty Metal", "percChange": -2.24}]},
        "breadth": {"advanced": 548, "declined": 2080, "unchanged": 39},
    }


def test_old_values_are_withheld(nse, at):
    at(15, 46)
    result = get()
    assert result["status"] == "error"
    assert "30-Dec-2026 15:40" in result["reason"]
    assert "indices" not in result


def test_old_breadth_alone_is_left_out(nse, at):
    at(15, 42)
    nse["wrap"]["stocks"]["updatedAt"] = "2026-12-30T09:50:00Z"
    result = get()
    assert result["status"] == "success"
    assert "breadth" not in result


def test_missing_parts_and_warnings(nse, at):
    at(15, 42)
    del nse["wrap"]["vix"]
    nse["wrap"]["warning"] = "delayed"
    result = get()
    assert "india_vix" not in result
    assert result["warnings"] == ["delayed"]


@pytest.mark.parametrize("problem", ["tool_error", "bad_layout"])
def test_server_problems_return_an_error(nse, at, problem):
    at(15, 42)
    if problem == "tool_error":
        nse["fail"] = True
    else:
        nse["indices"] = {"unexpected": True}
    assert get()["status"] == "error"


@pytest.mark.parametrize("problem", ["slow", "error"])
def test_index_values_survive_a_wrap_problem(nse, at, monkeypatch, problem):
    at(15, 42)
    monkeypatch.setattr(live_market, "TIMEOUT_SECONDS", 2)
    nse.update({"wrap_delay": 4} if problem == "slow" else {"wrap_fail": True})
    result = get()
    assert result["status"] == "success"
    assert result["indices"]["NIFTY"]["last"] == 25078.65
    assert not {"india_vix", "sectors", "breadth"} & result.keys()


def test_unreachable_server_returns_an_error(monkeypatch):
    monkeypatch.setattr(live_market, "NSE_LIVE_URL", "http://127.0.0.1:1/mcp")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    assert get()["status"] == "error"


def test_slow_server_times_out(monkeypatch):
    with socket.socket() as silent:  # accepts the connection, and never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        monkeypatch.setattr(
            live_market, "NSE_LIVE_URL", f"http://127.0.0.1:{silent.getsockname()[1]}/mcp"
        )
        monkeypatch.setattr(live_market, "TIMEOUT_SECONDS", 0.5)
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        started = time.monotonic()
        assert get()["status"] == "error"
        assert time.monotonic() - started < 5
