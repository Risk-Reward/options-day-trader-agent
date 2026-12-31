"""NIFTY signals, and the paper trades that they allow."""

import asyncio
import json
from datetime import datetime, timedelta

import numpy as np
import pytest

from odta.constants import StateKeys
from odta.models.config import AppConfig, GuardrailsConfig
from odta.nifty_signals import NiftySignals
from odta.risk.callbacks import RiskManager
from odta.risk.instruments import lot_size_of, underlying_of
from odta.risk.position_book import BrokerError, PositionBook
from odta.strategy import nifty_setups as rules
from tests.indmoney_fake import EXPIRY
from tests.test_indmoney import home, ind, ind_agent  # noqa: F401  (fixtures)
from tests.test_risk_callbacks import Trader, assert_rejected, run
from tests.test_session_flow import Day
from tests.trading_helpers import CE, order

TODAY = datetime(2026, 2, 12)
NIFTY_CE = "NIFTY17FEB2624000CE"


def minutes(day, prices) -> list:
    """Candles from 09:15. Each opens at the last close and has no wicks."""
    prices = np.asarray(prices, dtype=float)
    opens = np.concatenate([prices[:1], prices[:-1]])
    start = day.replace(hour=9, minute=15)
    return [
        [(start + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%S+05:30"),
         o, max(o, c), min(o, c), c, 0]
        for i, (o, c) in enumerate(zip(opens, prices))
    ]


def history(last=24000.0, step=30.0) -> list:
    """16 weekdays of 375 minutes. Each day ranges 50 points around its close."""
    days = [d for d in (TODAY - timedelta(days=n) for n in range(22, 0, -1)) if d.weekday() < 5]
    rows = []
    for i, day in enumerate(days):
        close = last - step * (len(days) - 1 - i) + (5 if i % 2 else -5)
        rows += minutes(day, close + 50 * np.sin(np.linspace(0, 2 * np.pi, 375)))
    return rows


def dip_and_recovery() -> list:
    """Opens in yesterday's range, dips under its low (about 23,955) and turns back."""
    return [*np.linspace(24000, 23930, 15), *np.linspace(23935, 23965, 15),
            *np.linspace(23967, 23990, 15)]


class Broker:
    def __init__(self, today):
        self.today = minutes(TODAY, today)
        self.option_price = 100.0
        self.expiry = "2026-02-17"
        self.fail = False

    async def call(self, tool, **args):
        if self.fail:
            raise BrokerError("down")
        return {"data": getattr(self, tool)(**args)}

    def search_scrip(self, exchange, searchscrip):
        if exchange == "NSE":
            return [{"tradingsymbol": "NIFTY 50", "symboltoken": "NIDX_1"}]
        return [{"tradingsymbol": searchscrip, "symboltoken": f"T{searchscrip}", "lot_size": 65}]

    def get_candle_data(self, exchange, symboltoken, interval, fromdate, todate):
        rows = history() + self.today
        if exchange == "NFO":
            rows = minutes(TODAY, [self.option_price] * len(self.today))
        return [r for r in rows if fromdate <= r[0][:16].replace("T", " ") <= todate]

    def get_ltp_data(self, exchange, tradingsymbol, symboltoken):
        return {"ltp": self.option_price}

    def get_option_chain(self, underlying, expiry, strikes):
        return {"expiry": self.expiry, "contracts": [
            {"tradingsymbol": f"NIFTY17FEB26{k}{s}", "symboltoken": f"{k}{s}", "strike": k,
             "option_type": s, "ltp": p, "lot_size": 65}
            for k, p in ((23800, 400), (24000, 238), (24200, 90)) for s in ("CE", "PE")
        ]}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path / "home"))
    return tmp_path / "home" / "signals"


def events(folder):
    path = folder / "2026-02-12.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# --- signals ---------------------------------------------------------------------------

def test_enter_then_exit_at_the_target(folder, set_clock):
    prices = dip_and_recovery()
    broker = Broker(prices[:31])
    clock = set_clock(9, 46)
    signals = NiftySignals(broker.call)
    state = asyncio.run(signals.check())
    signal = next(s for s in state["open_signals"] if s["setup"] == rules.PIVOT)

    assert state["action"] == "ENTER"
    assert (signal["side"], signal["option_symbol"]) == ("CE", "NIFTY17FEB2623950CE")
    assert signal["index_stop"] < 23930 < signal["spot"] < signal["index_target"]
    assert signal["stop_premium"] == pytest.approx(100 - 5000 / 65, abs=0.01)
    assert signal["loss_at_stop"] == 5000
    assert state["support"] < state["spot"] < state["resistance"]
    assert signal["paper_only"] and not signal["evidence"]["passed"]

    # The same signal is not announced again, also after a restart
    clock.current += timedelta(minutes=1)
    broker.today = minutes(TODAY, prices[:32])
    asyncio.run(NiftySignals(broker.call).check())
    assert [e["event"] for e in events(folder) if e["setup"] == rules.PIVOT] == ["ENTER"]

    clock.current += timedelta(minutes=30)
    broker.today = minutes(TODAY, prices[:32] + [24200] * 30)
    broker.option_price = 180.0
    asyncio.run(signals.check())
    last = [e for e in events(folder) if e["setup"] == rules.PIVOT][-1]
    assert (last["event"], last["exit_reason"], last["exit_premium"]) == ("EXIT", "target", 180)
    assert last["id"] == signal["id"]
    assert json.loads((folder / "latest.json").read_text())["checked_at"] == "2026-02-12T10:17:00"


def test_stop_loss_and_time_exits(folder, set_clock):
    broker = Broker(dip_and_recovery()[:31])
    clock = set_clock(9, 46)
    signals = NiftySignals(broker.call)
    asyncio.run(signals.check())
    broker.option_price = 20.0
    asyncio.run(signals.check())
    assert events(folder)[-1]["exit_reason"] == "stop-loss"

    (folder / "2026-02-12.jsonl").unlink()
    broker.option_price = 100.0
    signals = NiftySignals(broker.call)
    asyncio.run(signals.check())
    clock.current = clock.current.replace(hour=15, minute=0)
    state = asyncio.run(signals.check())  # the candles are late, and the exit works anyway
    assert events(folder)[-1]["exit_reason"] == "15:00"
    assert (state["action"], state["open_signals"]) == ("NO_TRADE", [])


def test_a_trigger_seen_too_late_is_not_an_entry(folder, set_clock):
    broker = Broker(dip_and_recovery() + [23990] * 15)
    set_clock(10, 15)
    state = asyncio.run(NiftySignals(broker.call).check())
    assert "too late" in state["setups"][rules.PIVOT]
    assert (state["action"], events(folder)) == ("NO_TRADE", [])


@pytest.mark.parametrize("damage", ["late", "gap"])
def test_late_or_missing_candles_give_no_entry(folder, set_clock, damage):
    broker = Broker(dip_and_recovery()[:31])
    set_clock(9, 50 if damage == "late" else 46)
    if damage == "gap":
        del broker.today[5]
    state = asyncio.run(NiftySignals(broker.call).check())
    assert state["action"] == "NO_TRADE"
    assert "late or incomplete" in state["reason"]
    assert events(folder) == []


def test_no_prices_and_closed_market(folder, set_clock):
    broker = Broker(dip_and_recovery())
    broker.fail = True
    set_clock(10)
    answer = asyncio.run(NiftySignals(broker.call).get_nifty_signal())
    assert (answer["action"], answer["reason"]) == ("NO_TRADE", "No prices: down")
    set_clock(16)
    assert asyncio.run(NiftySignals(broker.call).check())["reason"] == "The market is closed"


# --- rules ------------------------------------------------------------------------------

def test_fade_goes_against_the_trend():
    past, today = rules.minute_bars(history(step=60)), rules.minute_bars(minutes(TODAY, [24010] * 15))
    trigger, _ = rules.fade(past, today, expiry_day=False)
    assert (trigger.side, trigger.strike, trigger.minute) == ("PE", 24150, 570)
    trigger, _ = rules.fade(rules.minute_bars(history(step=-60)), today, expiry_day=False)
    assert (trigger.side, trigger.strike) == ("CE", 23850)
    assert rules.fade(past, today, expiry_day=True)[0] is None
    assert rules.fade(rules.minute_bars(history(step=0)), today, expiry_day=False)[0] is None


def test_premium_breakout_on_expiry_day():
    today = rules.minute_bars(minutes(TODAY, [24010] * 75))
    call = rules.minute_bars(minutes(TODAY, [80] * 40 + [70, 90] + [80] * 23 + [91] * 10))
    put = rules.minute_bars(minutes(TODAY, [80] * 75))
    found, _ = rules.premium_breakout(today, {"CE": call, "PE": put}, True, 630)
    assert [(t.side, t.strike, t.minute, t.premium_stop) for t in found] == [("CE", 24000, 621, 70)]
    assert rules.premium_breakout(today, {}, False, 630) == ([], "Expiry day only")
    assert "incomplete" in rules.premium_breakout(today, {"CE": call[:20]}, True, 630)[1]


def test_indicator_stack_fires_on_a_strong_rise_only():
    rise = [24000.0] * 60 + [24000.0 + 6 * i for i in range(60)]
    bars = rules.minute_bars(history() + minutes(TODAY, rise))
    found, _ = rules.indicator_stack(bars, TODAY.date())
    assert [t.side for t in found] == ["CE"]
    # No later candle changes it
    cut = bars[bars.index <= TODAY + timedelta(minutes=found[0].minute)]
    assert rules.indicator_stack(cut, TODAY.date())[0] == found
    flat = rules.minute_bars(history() + minutes(TODAY, [24000.0] * 120))
    assert rules.indicator_stack(flat, TODAY.date())[0] == []


def test_support_and_resistance_ignore_broken_levels():
    wave = 24000 + 40 * np.sin(np.linspace(0, 4 * np.pi, 120) + 0.2)
    bars = rules.minute_bars(minutes(TODAY, wave))
    support, resistance = rules.support_and_resistance(bars, 24000, 24500, 23500)
    assert 23955 < support < 23970 and 24030 < resistance < 24045
    broken = rules.minute_bars(minutes(TODAY, [*wave, *[23900] * 10]))
    assert rules.support_and_resistance(broken, 23900, 24500, 23500)[0] == 23500


def test_window_levels_match_the_chart():
    rows = [
        r for d, low, high in [
            (datetime(2026, 9, 30), 1, 99999),  # the same date 3 months before is left out
            (datetime(2026, 10, 1), 22200, 23000), (datetime(2026, 11, 2), 23207, 24000),
            (datetime(2026, 11, 30), 25900, 26150), (datetime(2026, 12, 1), 25800, 26100),
            *[(datetime(2026, 12, n), 25000 + n, 25500 - n) for n in (24, 28, 29, 30)],
        ]
        for r in minutes(d, [low, high])
    ]
    levels = rules.window_levels(rules.minute_bars(rows))
    assert (levels["low_5d"], levels["high_5d"]) == (25024, 26100)
    assert (levels["low_1m"], levels["high_1m"]) == (25024, 26100)
    assert (levels["low_2m"], levels["high_2m"]) == (23207, 26150)
    assert (levels["low_3m"], levels["high_3m"]) == (22200, 26150)
    short = rules.window_levels(rules.minute_bars(rows[-8:]))
    assert short["high_1m"] is None and short["low_5d"] is None


# --- orders -----------------------------------------------------------------------------

class FixedSignals:
    def __init__(self, *symbols, stop=60.0):
        self.found = [
            {"id": s, "option_symbol": s, "stop_premium": stop} for s in symbols
        ]

    def entries(self):
        return self.found


@pytest.fixture
def nifty_trader(trading_db, set_clock):
    set_clock(10)
    trading_db.execute("INSERT INTO fno_lots VALUES ('NIFTY', 'FEB26', 65)")

    def build(signals=None):
        trader = Trader()
        trader.broker.prices[NIFTY_CE] = 100.0
        trader.risk = RiskManager(trader.book, GuardrailsConfig(), True, signals)
        return trader

    return build


def nifty(**changes):
    return order(NIFTY_CE, quantity=65) | changes


def test_a_signal_allows_one_buy_with_its_stop(nifty_trader, trading_db):
    trader = nifty_trader(FixedSignals(NIFTY_CE))
    assert (underlying_of(NIFTY_CE), lot_size_of(NIFTY_CE)) == ("NIFTY", 65)
    fill = run(trader.send(nifty()))
    assert (fill["status"], fill["stop_loss"]) == ("PAPER_FILLED", 60)
    assert trading_db.execute(
        "SELECT symbol, quantity, stop_loss FROM paper_positions p "
        "JOIN paper_stops s ON s.position_id = p.id"
    ).fetchall() == [("NIFTY", 65, 60)]
    assert not trader.risk.has_unused_signal()

    assert run(trader.send(nifty(transactiontype="SELL")))["status"] == "PAPER_FILLED"
    assert_rejected(run(trader.send(nifty())), "no current signal")


def test_fill_above_the_signal_price_raises_the_stop(nifty_trader):
    trader = nifty_trader(FixedSignals(NIFTY_CE, stop=20.0))
    assert run(trader.send(nifty()))["stop_loss"] == 23.08  # 65 x 76.92 = Rs 5,000
    trader = nifty_trader(FixedSignals("NIFTY17FEB2624100CE", stop=100.0))
    trader.broker.prices["NIFTY17FEB2624100CE"] = 99.0
    result = run(trader.send(nifty(tradingsymbol="NIFTY17FEB2624100CE")))
    assert result["status"] == "NOT_FILLED"


def test_nifty_orders_that_are_rejected(nifty_trader):
    trader = nifty_trader(FixedSignals(NIFTY_CE))
    assert_rejected(run(trader.send(order())), "only nifty")
    assert_rejected(run(trader.send(nifty(tradingsymbol="NIFTY17FEB2624100CE"))), "no current signal")
    assert_rejected(run(trader.send(nifty(quantity="130"))), "lot(s) per order")
    assert_rejected(run(trader.send(nifty(quantity="75"))), "lot size")
    assert_rejected(run(trader.send(nifty(transactiontype="SELL"))), "no open position")
    for other in ("BANKNIFTY24FEB2650000CE", "NIFTYNXT5024FEB2660000CE", "NIFTY"):
        assert_rejected(run(trader.send(nifty(tradingsymbol=other))), "only nifty")
    assert_rejected(run(nifty_trader(None).send(nifty())), "no current signal")  # entries: none


def test_stock_position_from_before_the_change_can_be_sold(nifty_trader):
    trader = nifty_trader(FixedSignals())
    run(trader.book.paper_fill(order()))
    assert run(trader.send(order(side="SELL")))["status"] == "PAPER_FILLED"


def test_live_mode_never_touches_nifty_options(trading_db, set_clock):
    set_clock(10)
    trader = Trader(mode="live")
    trader.broker.positions = [
        {"tradingsymbol": s, "symboltoken": "1", "netqty": "65", "pnl": "0", "exchange": "NFO",
         "producttype": "INTRADAY"} for s in (NIFTY_CE, CE)
    ]
    assert [p.option_symbol for p in run(trader.book.open_positions())] == [CE]
    for side in ("BUY", "SELL"):
        assert_rejected(run(trader.send(nifty(transactiontype=side))), "equity order rejected")
    with pytest.raises(ValueError, match="paper mode only"):
        RiskManager(trader.book, GuardrailsConfig(), nifty_only=True)


def test_nifty_needs_paper_mode_and_indmoney():
    base = {"llm": {"model": "x"}, "universe": "nifty"}
    with pytest.raises(ValueError, match="paper mode"):
        AppConfig(**base, broker={"name": "angel_one"}, mode="live")
    with pytest.raises(ValueError, match="needs broker indmoney"):
        AppConfig(**base, broker={"name": "paytm_money"})


# --- through the agent ------------------------------------------------------------------

@pytest.mark.parametrize("entries", ["signals", "none"])
def test_paper_day_with_the_real_server(
    ind_agent, ind, trading_db, tmp_path, monkeypatch, set_clock, entries  # noqa: F811
):
    month = EXPIRY.strftime("%b%y").upper()
    trading_db.execute("INSERT INTO fno_lots VALUES ('NIFTY', ?, 65)", [month])
    prices = dip_and_recovery() + [23990] * 330
    ind.candles["NIDX_40000001"] = [
        (datetime.fromisoformat(r[0]), *r[1:]) for r in history(step=0) + minutes(TODAY, prices)
    ]
    clock = set_clock(9, 46)
    symbol = f"NIFTY{EXPIRY.strftime('%d%b%y').upper()}23950CE"
    config = AppConfig(llm={"model": "unused"}, broker={"name": "indmoney"}, universe="nifty",
                       nifty={"entries": entries})

    def on_sleep(day):
        if len(day.sleeps) == 3:
            clock.current = clock.current.replace(hour=14, minute=57)

    day = Day(tmp_path, monkeypatch, clock, on_sleep=on_sleep, config=config)
    signals = day.root.find_agent("square_off").nifty_signals
    day.trader.script = [("place_order", order(symbol, symboltoken="", quantity=65))]

    async def scenario():
        await signals._book.connect()
        await signals.check()  # main.py does this every 20 seconds
        return await day.run()

    state = asyncio.run(scenario())
    trades = trading_db.execute(
        "SELECT symbol, option_symbol, quantity, status FROM paper_positions"
    ).fetchall()
    assert trades == ([("NIFTY", symbol, 65, "CLOSED")] if entries == "signals" else [])
    assert state[StateKeys.STOP_REASON] == "square_off_time"
    # The model is called only while there is a signal to act on
    assert day.trader.turns == (1 if entries == "signals" else 0)
    assert all("order" not in path for _, path in ind.requests)


def test_a_finished_signal_sells_the_paper_position(folder, nifty_trader, set_clock):
    broker = Broker(dip_and_recovery()[:31])
    clock = set_clock(9, 46)
    trader = nifty_trader()
    book = PositionBook(trader.broker, "paper")
    signals = NiftySignals(broker.call, book=book)
    trader.risk = RiskManager(book, GuardrailsConfig(), True, signals)

    async def scenario():
        await signals.check()
        symbol = next(s for s in signals.entries() if s["setup"] == rules.PIVOT)["option_symbol"]
        trader.broker.prices[symbol] = 100.0
        assert (await trader.send(nifty(tradingsymbol=symbol)))["status"] == "PAPER_FILLED"
        clock.current += timedelta(minutes=10)
        broker.today = minutes(TODAY, dip_and_recovery()[:31] + [24200] * 10)
        await signals.check()
        return await book.open_positions()

    assert asyncio.run(scenario()) == []
