"""Automatic exits at the stop-loss, in paper mode."""

import asyncio

import pytest

from odta.risk.position_book import PositionBook
from odta.risk.stop_watcher import StopWatcher
from odta.tools.paper_tracker import get_paper_positions, record_paper_trade, set_stop_loss
from tests.trading_helpers import CE, PE, FakeBroker


@pytest.fixture
def broker(trading_db, set_clock):
    set_clock(11)
    record_paper_trade("RELIANCE", CE, "BUY", 500, 100.0, "ENTRY", "1234")
    return FakeBroker()


def check(broker, connect=True, before=None):
    async def run():
        book = PositionBook(broker, "paper")
        if connect:
            await book.connect()
        if before:
            before(book)
        return await StopWatcher(book).check()

    return asyncio.run(run())


@pytest.mark.parametrize("price,sold", [(90.05, False), (90.0, True), (84.0, True)])
def test_sells_at_or_below_the_stop_at_the_price_seen(broker, price, sold):
    set_stop_loss(CE, 90)
    broker.prices[CE] = price
    assert bool(check(broker)) == sold
    book = get_paper_positions()
    assert book["open_count"] == (0 if sold else 1)
    if sold:
        (closed,) = book["closed_today"]
        assert closed["exit"] == price
        assert closed["pnl"] == (price - 100) * 500
        assert closed["exit_reason"] == "stop_loss"
    assert broker.placed == []  # nothing is sent to the broker


def test_the_latest_stop_counts(broker):
    set_stop_loss(CE, 90)
    set_stop_loss(CE, 105)
    broker.prices[CE] = 104.0
    assert check(broker)


def test_a_position_without_a_stop_is_left_alone(broker):
    broker.prices[CE] = 1.0
    assert check(broker) == []


@pytest.mark.parametrize("change", ["sold", "stop lowered"])
def test_agent_acts_while_the_price_is_being_read(broker, change):
    set_stop_loss(CE, 90)

    def before(book):
        async def last_price(*_):
            if change == "sold":
                record_paper_trade("RELIANCE", CE, "SELL", 500, 91.0, "EXIT")
            else:
                set_stop_loss(CE, 80)
            return 89.0

        book.last_price = last_price

    assert check(broker, before=before) == []
    assert len(get_paper_positions()["closed_today"]) == (1 if change == "sold" else 0)


def test_one_failing_price_does_not_block_the_other_stop(broker):
    record_paper_trade("TCS", PE, "BUY", 175, 50.0, "ENTRY", "5678")
    set_stop_loss(CE, 90)
    set_stop_loss(PE, 45)
    broker.prices[CE] = 0  # no price
    broker.prices[PE] = 44.0
    assert [s["option_symbol"] for s in check(broker)] == [PE]


@pytest.mark.parametrize("hour,day", [(9, 12), (15, 12), (11, 14)], ids=["early", "late", "weekend"])
def test_old_prices_outside_market_hours_are_not_used(broker, set_clock, hour, day):
    set_stop_loss(CE, 90)
    broker.prices[CE] = 80.0
    set_clock(hour, 0 if hour != 15 else 30, day=day)
    assert check(broker) == []


def test_it_waits_for_the_agent_to_connect(broker):
    set_stop_loss(CE, 90)
    broker.prices[CE] = 80.0
    assert check(broker, connect=False) == []


def test_live_mode_is_refused():
    with pytest.raises(ValueError, match="paper mode only"):
        StopWatcher(PositionBook(FakeBroker(), "live"))


def test_it_keeps_running_after_an_error_and_ends_cleanly(broker, monkeypatch):
    async def run():
        watcher = StopWatcher(PositionBook(broker, "paper"), check_seconds=0.01)
        calls = []

        async def fails():
            calls.append(1)
            raise RuntimeError("boom")

        monkeypatch.setattr(watcher, "check", fails)
        watcher.start()
        await asyncio.sleep(0.1)
        await watcher.stop()
        return len(calls), watcher._task.done()

    calls, done = asyncio.run(run())
    assert calls > 1 and done
