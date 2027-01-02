import asyncio
import json
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from odta.stock_signals import StockSignals, table
from odta.strategy import nifty_setups as rules
from odta.strategy import stock_setups as stocks

DAY = pd.Timestamp("2027-01-01")


def session_candles(day, closes) -> pd.DataFrame:
    """Five-minute candles by start time. Each opens at the close before it."""
    closes = np.asarray(closes, dtype=float)
    opens = np.r_[closes[0], closes[:-1]]
    index = pd.date_range(day + pd.Timedelta("9h15min"), periods=len(closes), freq="5min")
    return pd.DataFrame({"open": opens, "high": np.maximum(opens, closes) + 0.5,
                         "low": np.minimum(opens, closes) - 0.5, "close": closes}, index=index)


def earlier(count=13) -> pd.DataFrame:
    """Rising days between 1,000 and about 1,060, each with a range of about 11."""
    days = pd.bdate_range(end=DAY - pd.Timedelta(days=1), periods=count)
    wave = 5 * np.sin(np.linspace(0, 6.28, 75))
    rise = np.cumsum([5, 3] * count)[:count]
    return pd.concat(
        [session_candles(d, 1000 + up + wave) for d, up in zip(days, rise, strict=True)]
    )


def falling_day(size=75) -> pd.DataFrame:
    return session_candles(DAY, np.r_[np.linspace(1050, 1040, 30), np.full(45, 1040.0)][:size])


def test_fade_shorts_after_a_rise_and_leaves_at_1500():
    found, levels = stocks.evaluate(pd.concat([earlier(), falling_day()]), DAY.date())
    fade = next(t for t in found if t["setup"] == rules.FADE)
    assert (fade["side"], fade["minute"]) == ("SHORT", 9 * 60 + 30)
    assert fade["entry"] == pytest.approx(falling_day()["close"].iloc[2])
    assert fade["stop"] - fade["entry"] == pytest.approx(11, abs=0.5)  # one average day range
    assert (fade["exit_reason"], fade["exit_minute"]) == ("15:00", rules.EXIT)
    assert levels["price"] == pytest.approx(1040)


def test_later_candles_never_change_an_entry():
    whole, _ = stocks.evaluate(pd.concat([earlier(), falling_day()]), DAY.date())
    for size in range(4, 75, 10):
        part, _ = stocks.evaluate(pd.concat([earlier(), falling_day(size)]), DAY.date())
        now = rules.OPEN + 5 * size
        known = [t for t in whole if t["minute"] <= now]
        assert [(t["setup"], t["side"], t["minute"]) for t in part] == [
            (t["setup"], t["side"], t["minute"]) for t in known]
        for a, b in zip(part, known, strict=True):
            assert a["entry"] == pytest.approx(b["entry"]) and a["stop"] == pytest.approx(b["stop"])


def test_a_gap_before_1500_drops_the_day_and_a_later_one_does_not():
    day = falling_day()
    assert stocks.usable_days(day.drop(day.index[20])).empty
    assert len(stocks.usable_days(day.drop(day.index[72]))) == 75


def test_cost_of_a_small_order():
    assert stocks.intraday_cost(10_000) == pytest.approx(31.1, abs=0.1)
    assert stocks.intraday_cost(1_000) > 0.005 * 1_000  # the Rs 2 minimum


def test_the_share_list_and_that_no_rule_passes():
    assert len(set(stocks.NIFTY_50)) == 50
    assert not any(e.takeable for e in stocks.EVIDENCE.values())
    assert not stocks.Evidence("", 88.9, 7249, -58, -67, -51).takeable  # wins often, still loses


class Broker:
    def __init__(self, candles):
        self.frames = candles
        self.asked = []

    async def call(self, tool, **a):
        self.asked.append(tool)
        if tool == "search_scrip":
            name = a["searchscrip"]
            return {"data": [{"tradingsymbol": name, "symboltoken": name}]
                    if name[:-3] in self.frames else []}
        frame = self.frames[a["symboltoken"][:-3]]
        frame = frame[a["fromdate"]:a["todate"]]
        return {"data": [[f"{t:%Y-%m-%dT%H:%M:%S}+05:30", *row, 1]
                         for t, *row in frame.itertuples()], "forming_candle": None}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr("odta.stock_signals.home", lambda: tmp_path)
    return tmp_path / "signals"


def clock_at(monkeypatch, minute):
    from odta.constants import IST

    at = IST.localize((DAY + timedelta(minutes=minute)).to_pydatetime())

    class Clock(type(at)):
        @classmethod
        def now(cls, tz=None):
            return at

    monkeypatch.setattr("odta.stock_signals.datetime", Clock)


def test_signals_are_shown_as_skip_and_written_once(folder, monkeypatch):
    broker = Broker({"GOOD": pd.concat([earlier(), falling_day()]), "EMPTY": falling_day().iloc[:0]})
    signals = StockSignals(broker.call, symbols=["GOOD", "EMPTY", "UNKNOWN"])
    clock_at(monkeypatch, 12 * 60)
    latest = asyncio.run(signals.check())
    asyncio.run(signals.check())
    assert broker.asked.count("search_scrip") == 4  # found ones are remembered
    fade = next(s for s in latest["signals"] if s["rule"] == "FADE")
    assert (fade["action"], fade["quantity"], fade["exit"]) == ("SKIP", 9, None)
    assert set(latest["not_checked"]) == {"EMPTY", "UNKNOWN"}
    assert latest["conclusion"].startswith("NO TRADE")
    assert "GOOD" in table(latest) and "UNKNOWN" in table(latest)

    clock_at(monkeypatch, 15 * 60 + 5)
    again = StockSignals(broker.call, symbols=["GOOD"])  # a restart
    asyncio.run(again.check())
    lines = [json.loads(x) for x in (folder / "2027-01-01-stocks.jsonl").read_text().splitlines()]
    assert [x["event"] for x in lines if x["rule"] == "FADE"] == ["SIGNAL", "EXIT"]
    assert "place_order" not in broker.asked


def test_late_candles_and_a_closed_market(folder, monkeypatch):
    broker = Broker({"GOOD": pd.concat([earlier(), falling_day(10)])})
    signals = StockSignals(broker.call, symbols=["GOOD"])
    clock_at(monkeypatch, 12 * 60)
    assert "last candle" in (asyncio.run(signals.check()))["not_checked"]["GOOD"]
    clock_at(monkeypatch, 16 * 60)
    assert (asyncio.run(signals.check()))["conclusion"] == "The market is closed"


def test_a_look_back_after_the_close_writes_nothing(folder, monkeypatch):
    broker = Broker({"GOOD": pd.concat([earlier(), falling_day()])})
    clock_at(monkeypatch, 16 * 60)
    at = (DAY + timedelta(hours=15, minutes=29)).to_pydatetime()
    latest = asyncio.run(StockSignals(broker.call, symbols=["GOOD"]).check(at))
    fade = next(s for s in latest["signals"] if s["rule"] == "FADE")
    assert fade["exit_time"] == "15:00"
    assert not list(folder.glob("*")) if folder.exists() else True
