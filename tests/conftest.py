import pytest

from tests.trading_helpers import make_clock, make_database


@pytest.fixture
def trading_db(tmp_path, monkeypatch):
    """A temporary database, used in place of the configured one."""
    conn = make_database(tmp_path / "test.duckdb")
    for module in (
        "odta.monitor.trade_chart",
        "odta.risk.callbacks",
        "odta.risk.instruments",
        "odta.risk.position_book",
        "odta.tools.paper_tracker",
        "odta.tools.decision_logger",
        "odta.tools.trade_diary",
        "odta.tools.sql_agent",
    ):
        monkeypatch.setattr(f"{module}.get_db_connection", lambda: conn)
    yield conn
    conn.close()


@pytest.fixture
def set_clock(monkeypatch):
    def _set(hour, minute=0, day=12):
        clock = make_clock(hour, minute, day)
        for module in (
            "odta.risk.callbacks",
            "odta.risk.position_book",
            "odta.risk.stop_watcher",
            "odta.tools.paper_tracker",
            "odta.agents.llm",
            "odta.agents.loop_controller",
            "odta.agents.market_gate",
            "odta.agents.trader",
            "odta.prompts.trader",
            "odta.nifty_signals",
        ):
            monkeypatch.setattr(f"{module}.datetime", clock)
        return clock

    return _set
