"""The live chart: what it reads, what it marks, and that it never disturbs trading."""

import asyncio
import json
import random
import urllib.request

import pytest

from odta.models.config import AppConfig
from odta.monitor import trade_chart
from odta.monitor.fake_moves import Bar, find_fake_moves, five_minute_bars
from odta.monitor.trade_chart import TradeMonitor
from odta.risk.position_book import PositionBook
from odta.tools.paper_tracker import get_paper_positions, record_paper_trade, set_stop_loss
from tests.trading_helpers import CE, PE, FakeBroker


def bars_from(lows, closes=None, start=600):
    """Candles two points tall, unless a close is given."""
    closes = closes or {}
    return [
        Bar(start + 5 * i, low + 1, low + 2, low, closes.get(i, low + 1))
        for i, low in enumerate(lows)
    ]


# Support at 100 (third candle), then a small dip below it
SUPPORT = [104, 102, 100, 102, 104, 103]


def test_minor_low_below_support_that_recovers_is_marked():
    (move,) = find_fake_moves(bars_from(SUPPORT + [99, 101]))
    assert (move.side, move.level, move.extreme) == ("support", 100, 99)
    assert move.level_minute == 610
    assert move.confirmed_minute == 600 + 5 * 8  # the end of the candle that closed above 100


def test_dip_and_recovery_within_one_candle_is_marked():
    (move,) = find_fake_moves(bars_from(SUPPORT + [99], {6: 100.5}))
    assert move.confirmed_minute == 600 + 5 * 7


def test_mirror_case_above_resistance():
    lows = [-low for low in SUPPORT + [99, 101]]
    bars = [Bar(600 + 5 * i, h - 1, h, h - 2, h - 1) for i, h in enumerate(lows)]
    (move,) = find_fake_moves(bars)
    assert (move.side, move.level, move.extreme) == ("resistance", -100, -99)


@pytest.mark.parametrize("after", [[95, 101], [99, 98.5, 98.5, 101], [99.9, 101]],
                         ids=["deep", "too slow", "only a touch"])
def test_real_break_is_not_marked(after):
    closes = {i: low + 0.5 for i, low in enumerate(SUPPORT + after) if low < 100}
    assert find_fake_moves(bars_from(SUPPORT + after, closes)) == []


def test_missing_candles_reset_the_levels():
    bars = bars_from(SUPPORT + [99, 101])
    assert find_fake_moves(bars[:4] + bars[5:]) == []


def test_later_candles_never_change_earlier_marks():
    rng = random.Random(1)
    price, minutes = 1000.0, []
    for m in range(555, 930):
        close = price + rng.gauss(0, 1)
        high, low = max(price, close) + rng.random(), min(price, close) - rng.random()
        minutes.append(Bar(m, price, high, low, close))
        price = close
    final = find_fake_moves(five_minute_bars(minutes, 930))
    assert final
    for now in range(556, 931):
        seen = find_fake_moves(five_minute_bars([b for b in minutes if b.minute < now], now))
        assert seen == [m for m in final if m.confirmed_minute <= now]


def test_a_candle_without_its_last_minute_waits_for_it():
    minutes = [Bar(m, 100, 101, 99, 100) for m in range(600, 609)]  # 10:09 is late
    assert [b.minute for b in five_minute_bars(minutes, 610.5)] == [600]
    late = Bar(609, 100, 105, 99, 104)
    assert five_minute_bars(minutes + [late], 611)[-1].close == 104
    assert [b.minute for b in five_minute_bars(minutes, 613)] == [600, 605]  # nothing traded


# --- stop-loss levels ------------------------------------------------------------------

def buy(symbol=CE, price=100.0):
    record_paper_trade("RELIANCE", symbol, "BUY", 500, price, "ENTRY", "1234")


def test_stop_changes_are_kept_and_the_latest_is_reported(trading_db):
    buy()
    assert get_paper_positions()["open_positions"][0]["stop_loss"] is None
    set_stop_loss(CE, 90, 120)
    set_stop_loss(CE.lower(), 100, 120)
    (position,) = get_paper_positions()["open_positions"]
    assert (position["stop_loss"], position["target"]) == (100, 120)
    assert trading_db.execute("SELECT stop_loss FROM paper_stops ORDER BY id").fetchall() == [
        (90,), (100,)
    ]


@pytest.mark.parametrize("args", [(PE, 40), (CE, 0), (CE, 90, 80)])
def test_unusable_stops_are_refused(trading_db, args):
    buy()
    assert set_stop_loss(*args)["status"] == "error"
    assert trading_db.execute("SELECT count(*) FROM paper_stops").fetchone() == (0,)


# --- page ------------------------------------------------------------------------------

class ChartBroker(FakeBroker):
    def __init__(self):
        super().__init__()
        self.candle_reads = 0

    async def get_tools(self):
        extra = [
            type("Tool", (), {"name": n, "run_async": staticmethod(self._runner(n))})
            for n in ("get_candle_data", "search_scrip")
        ]
        return await super().get_tools() + extra

    def get_candle_data(self, exchange, symboltoken, interval, fromdate, todate):
        self.candle_reads += 1
        stamps = ["2026-02-12T10:59:00+05:30", "2026-02-12T11:00:00+05:30"]
        return {"status": True, "data": [[s, 100, 102, 99, 101, 5] for s in stamps],
                "incomplete_candles": stamps[:1]}

    def search_scrip(self, exchange, searchscrip):
        names = ["NIFTY 50", "NIFTY BANK"] if searchscrip == "NIFTY" else [f"{searchscrip}-EQ"]
        return {"status": True, "data": [{"tradingsymbol": n, "symboltoken": n} for n in names]}


@pytest.fixture
def monitor(trading_db, tmp_path, monkeypatch, set_clock):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(trade_chart, "datetime", set_clock(11))
    config = AppConfig(llm={"model": "unused"}, monitor={"port": 0})
    return TradeMonitor(PositionBook(ChartBroker(), "paper"), config, refresh_seconds=0.01)


def snapshot(monitor, connect=True):
    async def run():
        if connect:
            await monitor._book.connect()
        return await monitor.snapshot()

    return asyncio.run(run())


def test_open_trade_shows_entry_stop_and_running_pnl(monitor):
    buy()
    set_stop_loss(CE, 90, 120)
    monitor._book._broker_tools.prices[CE] = 104.0
    data = snapshot(monitor)
    (trade,) = data["trades"]
    assert (trade["entry"], trade["entry_minute"], trade["exit"]) == (100, 660, None)
    assert trade["stops"] == [{"minute": 660, "stop": 90, "target": 120}]
    assert (trade["last"], trade["pnl"], data["pnl"], trade["stop_hit"]) == (104, 2000, 2000, False)
    assert [c[0] for c in trade["candles"]] == [659, 660]
    assert [c[5] for c in trade["candles"]] == [0, 1]
    assert [m["symbol"] for m in data["markets"]] == ["NIFTY 50", "RELIANCE"]
    assert data["problems"] == []


def test_previous_day_levels_come_from_the_market_database(monitor, trading_db):
    assert snapshot(monitor)["markets"][0]["previous_day"] is None  # no market data yet
    trading_db.execute("CREATE TABLE index_ohlcv (index_name VARCHAR, date DATE, high DOUBLE, low DOUBLE)")
    trading_db.execute(
        "INSERT INTO index_ohlcv VALUES ('Nifty 50', '2026-02-10', 1, 1), "
        "('Nifty 50', '2026-02-11', 25500, 25300), ('Nifty 50', '2026-02-12', 2, 2)"
    )
    monitor._config.monitor.indices = ["NIFTY 50", "NIFTY BANK"]
    nifty, bank = snapshot(monitor)["markets"]
    assert nifty["previous_day"] == {"date": "2026-02-11", "high": 25500, "low": 25300}
    assert bank["previous_day"] is None


def test_stop_reached_is_flagged(monitor):
    buy()
    set_stop_loss(CE, 90)
    monitor._book._broker_tools.prices[CE] = 90.0
    assert snapshot(monitor)["trades"][0]["stop_hit"]


def test_nifty_option_trade_belongs_to_the_nifty_chart(monitor, trading_db):
    record_paper_trade("NIFTY", "NIFTY17FEB2625000CE", "BUY", 65, 100.0, "ENTRY", "77")
    monitor._book._broker_tools.prices["NIFTY17FEB2625000CE"] = 101.0
    data = snapshot(monitor)
    assert data["trades"][0]["market"] == "NIFTY 50"
    assert [m["symbol"] for m in data["markets"]] == ["NIFTY 50"]
    assert data["index_options"] is False
    trading_db.execute("INSERT INTO fno_stocks (symbol, lot_size) VALUES ('NIFTY', 65)")
    assert snapshot(monitor)["index_options"] is True


def test_closed_trade_shows_exit(monitor):
    buy()
    record_paper_trade("RELIANCE", CE, "SELL", 500, 105.0, "EXIT")
    (trade,) = snapshot(monitor)["trades"]
    assert (trade["exit"], trade["exit_minute"], trade["pnl"]) == (105, 660, 2500)


def test_unknown_price_is_shown_as_unknown_not_zero(monitor):
    buy()
    monitor._book._broker_tools.fail = {"get_ltp_data"}
    data = snapshot(monitor)
    assert data["pnl"] is None
    assert any("get_ltp_data" in p for p in data["problems"])


def test_it_waits_for_the_agent_to_connect(monitor):
    buy()
    data = snapshot(monitor, connect=False)
    assert not monitor._book.is_connected
    assert data["trades"][0]["entry"] == 100 and data["problems"]


def test_fake_move_is_highlighted_once_then_expires(monitor, capsys):
    def market(known_at):
        return [{"symbol": "INFY", "fake_moves": [{
            "side": "support", "level": 1500.0, "extreme": 1498.0, "confirmed_minute": known_at}]}]

    (alert,) = monitor._warn_of_fake_moves(market(655), 660)
    assert "INFY: price went below support at 1,500.00" in alert["text"]
    assert "10:55" in alert["text"]
    assert monitor._warn_of_fake_moves(market(655), 670)  # still shown, not printed again
    assert capsys.readouterr().out.count("LIKELY FAKE MOVE") == 1
    assert monitor._warn_of_fake_moves(market(655), 671) == []


def test_watchlist_stocks_are_watched_before_any_trade(monitor):
    async def watchlist():
        return "1. TCS - bullish above 4000\n2. **360ONE**: weak. Avoid XYZ."

    monitor._read_watchlist = watchlist
    assert [m["symbol"] for m in snapshot(monitor)["markets"]] == ["NIFTY 50"]
    monitor._config.monitor.watchlist = True
    symbols = [m["symbol"] for m in snapshot(monitor)["markets"]]
    assert symbols == ["NIFTY 50", "TCS", "360ONE"]


def test_candles_are_read_once_a_minute(monitor):
    buy()

    async def run():
        await monitor._book.connect()
        for _ in range(3):
            await monitor.snapshot()

    asyncio.run(run())
    assert monitor._book._broker_tools.candle_reads == 3  # the option, the share and the index


def test_page_is_served_and_saved_and_survives_errors(monitor, monkeypatch):
    buy()

    async def run():
        await monitor._book.connect()
        real = monitor.snapshot
        calls = []

        async def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return (await real()) | {"note": "</script>"}

        monkeypatch.setattr(monitor, "snapshot", flaky)
        monitor.start()
        await asyncio.sleep(0.2)

        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{monitor.port}{path}") as r:
                return r.read().decode()

        page, data = await asyncio.to_thread(get, "/"), await asyncio.to_thread(get, "/data.json")
        library = await asyncio.to_thread(get, "/lightweight-charts.js")
        await monitor.stop()
        return page, json.loads(data), library

    page, data, library = asyncio.run(run())
    assert trade_chart.LIBRARY_TAG in page and "createChart" in library
    assert trade_chart.DATA_SLOT in page
    assert data["trades"][0]["option"] == CE
    saved = monitor.saved_page().read_text(encoding="utf-8")
    assert trade_chart.DATA_SLOT not in saved
    assert '"saved": true' in saved and saved.count("</script>") == 2
    assert "/lightweight-charts.js" not in saved


def test_a_broker_that_never_answers_does_not_block_the_end_of_the_day(monitor, monkeypatch):
    monkeypatch.setattr(trade_chart, "STOP_SECONDS", 0.05)

    async def run():
        monkeypatch.setattr(monitor, "snapshot", asyncio.Event().wait)
        monitor.start()
        await asyncio.wait_for(monitor.stop(), 5)

    asyncio.run(run())


def test_busy_port_does_not_stop_the_agent(monitor):
    async def run():
        monitor.start()
        config = monitor._config.model_copy(deep=True)
        config.monitor.port = monitor.port
        second = TradeMonitor(monitor._book, config, refresh_seconds=0.01)
        second.start()
        assert second.port is None
        await second.stop()
        await monitor.stop()

    asyncio.run(run())


def test_page_has_the_slot_for_saved_data():
    assert trade_chart.PAGE.read_text(encoding="utf-8").count(trade_chart.DATA_SLOT) == 1
