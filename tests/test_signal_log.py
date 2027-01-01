"""The dated log of signals at 55% or above, and the market of each day."""

import asyncio
import csv
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from odta import nifty_signals, signal_log
from odta.monitor import confidence
from odta.nifty_signals import NiftySignals
from odta.strategy import nifty_setups as rules
from tests.test_nifty_signals import (
    TODAY,
    Broker,
    chain_rows,
    dip_and_recovery,
    folder,  # noqa: F401  (fixture)
    minutes,
)

LIVE = {
    "status": "success", "as_of": "09:45 IST",
    "indices": {"NIFTY": {"last": 23965.0, "percChange": -0.2, "open": 24000.0, "high": 24001.0,
                          "low": 23930.0}},
    "india_vix": {"last": 13.4, "percChange": 2.1},
    "breadth": {"advanced": 900, "declined": 1500, "unchanged": 50},
}


def table(folder, name):  # noqa: F811
    with open(folder / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@pytest.fixture
def day(folder, set_clock, monkeypatch):  # noqa: F811
    """A PIVOT call at 09:46 that reaches its target at 10:17. run(won) sets its confidence."""
    async def live():
        return LIVE

    monkeypatch.setattr(nifty_signals, "get_live_market", live)

    def run(won):
        rule = replace(confidence.TESTED[rules.PIVOT], won=won)
        monkeypatch.setitem(confidence.TESTED, rules.PIVOT, rule)
        prices = dip_and_recovery()[:31]
        broker, clock = Broker(prices), set_clock(9, 46)
        plain = broker.get_option_chain
        broker.get_option_chain = lambda **a: plain(**a) | {
            "contracts": chain_rows(1500, 500),
            "all_strikes": {"pcr": 0.83, "largest_put_strike": 23000, "largest_call_strike": 25200},
        }
        signals = NiftySignals(broker.call)
        signals._start_day(TODAY)

        async def scenario():
            await signals.update_market()
            await signals.check()
            clock.current += timedelta(minutes=31)
            broker.today = minutes(TODAY, prices + [24200] * 31)
            broker.option_price = 180.0
            await signals.check()
            await signals.update_market()

        asyncio.run(scenario())
        return signals

    return run


def test_a_signal_at_55_has_its_market_and_exit(day, folder):  # noqa: F811
    day(55)
    row, = table(folder, signal_log.SIGNALS)
    assert (row["Date"], row["Time (IST)"], row["Confidence %"]) == ("2026-02-12", "09:46:00", "55")
    assert row["Action"] == "SKIP"  # this rule loses Rs 38 on average
    assert (row["Rule"], row["Side"]) == (rules.PIVOT, "CALL")
    assert float(row["Nifty"]) < 23970  # at the entry, not the 24,200 of the exit
    assert float(row["Support"]) < float(row["Nifty"]) < float(row["Resistance"])
    assert (row["India VIX"], row["Nifty change %"], row["Stocks down"]) == ("13.4", "-0.2", "1500")
    assert row["Option chain check"] == "mixed" and float(row["Put-call ratio, nearest 21 strikes"]) > 2
    assert row["Put-call ratio, whole expiry"] == "0.83"
    assert row["Largest call OI strike, whole expiry"] == "25200"
    assert row["Largest call OI strike, nearest 21 strikes"] == "24000"
    assert (row["Exit time"], row["Exit reason"]) == ("10:17:00", "target")
    assert row["Result for 1 lot before costs (Rs)"] == str(80 * 65)


@pytest.mark.parametrize("won", [54, 36])
def test_a_day_without_such_a_signal_still_has_its_market(day, folder, won):  # noqa: F811
    day(won)
    assert table(folder, signal_log.SIGNALS) == []
    row, = table(folder, signal_log.DAYS)
    assert (row["Signals at 55% or above"], row["Highest confidence %"]) == ("0", str(won))
    assert (row["Nifty high"], row["India VIX"]) == ("24001.0", "13.4")
    assert row["10-day trend"] and row["Support"] and row["Option chain and OI"]


def test_earlier_days_stay_and_a_missing_value_keeps_its_last(day, folder):  # noqa: F811
    folder.mkdir(parents=True)
    old = {"id": "a", "event": "ENTER", "time": "2026-02-11T09:30:00", "setup": rules.FADE,
           "side": "PE", "entry_premium": 100.0, "quantity": 65, "confidence": 60}
    (folder / "2026-02-11.jsonl").write_text(json.dumps(old) + "\nbroken\n")
    day(56)
    # The number of that day, not today's 45% of the rule
    assert [(r["Date"], r["Confidence %"]) for r in table(folder, signal_log.SIGNALS)] == [
        ("2026-02-11", "60"), ("2026-02-12", "56")]
    signal_log.save_day(folder, "2026-02-12", {"india_vix": 14.0})
    signal_log.write(folder)
    last = table(folder, signal_log.DAYS)[-1]
    assert (last["India VIX"], last["Nifty open"]) == ("14.0", "24000.0")


def test_a_table_open_in_excel_does_not_stop_the_signals(day, folder, monkeypatch):  # noqa: F811
    real = Path.replace

    def locked(path, target):
        if Path(target).name == signal_log.SIGNALS:
            raise PermissionError("open in Excel")
        return real(path, target)

    monkeypatch.setattr(Path, "replace", locked)
    signals = day(56)
    pivot = next(s for s in signals._signals if s["setup"] == rules.PIVOT)
    assert pivot["exit_reason"] == "target"
    assert len(table(folder, signal_log.DAYS)) == 1
    monkeypatch.setattr(Path, "replace", real)
    signal_log.write(folder)
    assert len(table(folder, signal_log.SIGNALS)) == 1


def test_the_market_is_read_beside_the_checks(folder, set_clock, monkeypatch):  # noqa: F811
    set_clock(9, 46)
    asked = asyncio.Event()

    async def never():
        asked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(nifty_signals, "get_live_market", never)
    signals = NiftySignals(Broker(dip_and_recovery()[:31]).call)

    async def scenario():
        task = asyncio.create_task(signals.run())
        await asked.wait()
        async with asyncio.timeout(5):
            while not signals.latest:
                await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(scenario())
    assert "Shown only" in signals.latest["reason"]
