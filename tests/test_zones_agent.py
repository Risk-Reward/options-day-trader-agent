"""Zone desk shows the agent's own files, and one conclusion from them."""

import json
from datetime import datetime, timedelta

import pytest

from odta import companions, signal_log
from odta.models.config import CompanionsConfig
from odta.strategy import heavyweights, option_chain
from odta.utils import files
from odta.zones import agent

NOW = datetime(2027, 1, 4, 10, 30)
TESTS = [("the trap on NIFTY", 36.9)]
ENTER = {
    "id": "a", "event": "ENTER", "time": "2027-01-04T10:28:00", "setup": "indicator_stack", "side": "CE",
    "option_symbol": "NIFTY05JAN2725300CE", "quantity": 65, "entry_premium": 250.0, "stop_premium": 175.0,
    "spot": 25300.0, "confidence": 45, "tradable": False, "chain_check": "for",
}


def save(folder, name, **content):
    (folder / name).write_text(json.dumps(content))


def latest(folder, action="NO_TRADE", reason="No setup gives a signal now", at=NOW, **more):
    save(folder, "latest.json", checked_at=at.isoformat(), action=action, reason=reason, **more)


def read(folder, is_open=True):
    found = agent.safely(NOW, is_open, TESTS, folder)
    json.dumps(found, allow_nan=False)
    assert "problem" not in found
    return found


def test_without_files_there_is_no_trade(tmp_path):
    found = read(tmp_path)
    assert found["conclusion"]["action"] == "No trade"
    assert "not running" in found["conclusion"]["reason"]
    assert (found["plan"], found["chain"], found["heavy"], found["log"]) == (None, None, None, [])


def test_conclusion_names_the_best_rule_and_the_limit(tmp_path):
    latest(tmp_path)
    reason = read(tmp_path)["conclusion"]["reason"]
    assert reason.startswith("No setup gives a signal now.")
    assert "won 45%" in reason and "55%" in reason


def test_only_a_running_agent_can_say_enter(tmp_path):
    latest(tmp_path, "ENTER", "STACK: buy X")
    assert read(tmp_path)["conclusion"] == {"action": "Enter on paper", "reason": "STACK: buy X."}
    assert read(tmp_path, is_open=False)["conclusion"]["action"] == "No trade"
    latest(tmp_path, "ENTER", "STACK: buy X", at=NOW - timedelta(minutes=5))
    assert read(tmp_path)["conclusion"]["action"] == "No trade"


def test_signal_with_its_exit(tmp_path):
    leave = ENTER | {"event": "EXIT", "time": "2027-01-04T10:29:00", "exit_premium": 260.0,
                     "exit_reason": "15:00"}
    (tmp_path / "2027-01-04.jsonl").write_text(f"{json.dumps(ENTER)}\n{json.dumps(leave)}\n")
    [signal] = read(tmp_path)["signals"]
    assert (signal["side"], signal["rule"], signal["take"]) == ("CALL", "STACK", False)
    assert (signal["entry"], signal["exit"], signal["result"]) == (250, 260, 650)


def test_planned_entries_are_those_of_the_chart(tmp_path):
    lines = [{"price": 25350.0, "side": "CE", "takeable": False,
              "text": "SKIP 45%, avg Rs +300 | STACK CE entry + PE exit"}]
    save(tmp_path, "plan.json", checked_at=NOW.isoformat(), pairs=[], lines=lines, note="STACK CE: x")
    plan = read(tmp_path)["plan"]
    assert plan["lines"] == [{"price": 25350.0, "tag": "SKIP 45%", "entry": True, "takeable": False,
                              "what": "STACK CALL entry + PUT exit"}]
    assert plan["note"] == "STACK CALL: x"
    save(tmp_path, "plan.json", checked_at="2027-01-04T10:00:00", pairs=[], lines=lines, note="")
    assert read(tmp_path)["plan"] is None


def test_option_chain_and_heaviest_stocks(tmp_path):
    contracts = [
        {"strike": k, "option_type": side, "ltp": 90.0, "previous_close": 100.0, "oi": 1000, "change_oi": 50}
        for k in range(24800, 25850, 50) for side in ("CE", "PE")
    ]
    whole = {"pcr": 0.83, "largest_put_strike": 25200, "largest_call_strike": 26500}
    chain = {"time": "10:29:40"} | option_chain.view(contracts, 25300, whole)
    latest(tmp_path, agents={"option_chain": chain})
    save(tmp_path, "heavyweights.json", time=NOW.isoformat(), **heavyweights.view({}))
    found = read(tmp_path)
    assert found["chain"]["whole"] == {"ratio": 0.83, "put": 25200, "call": 26500}
    assert found["chain"]["calls"] == "short build-up"
    assert found["heavy"]["group"] is None and len(found["heavy"]["stocks"]) == 7


def share(**more):
    return {"symbol": "TCS", "rule": "FADE", "side": "BUY", "time": "09:30", "entry": 1, "stop": 1,
            "target": None, "exit_time": None, "exit": None, "exit_reason": None, "confidence": 60,
            "result_after_costs": None, "action": "ENTER"} | more


def test_share_signal_counts_only_while_it_is_current(tmp_path):
    latest(tmp_path)
    for at, signal, expected in (
        (NOW, share(), "Enter on paper"), (NOW, share(action="SKIP"), "No trade"),
        (NOW, share(exit_reason="stop-loss"), "No trade"),
        (NOW - timedelta(minutes=20), share(), "No trade"),
    ):
        save(tmp_path, "stocks-latest.json", checked_at=at.isoformat(), shares=[], signals=[signal])
        assert read(tmp_path)["conclusion"]["action"] == expected
    save(tmp_path, "stocks-latest.json", checked_at="2027-01-01T15:25:00", shares=[], signals=[share()])
    assert read(tmp_path)["shares"]["signals"] == []


def test_log_has_the_rows_of_the_csv(tmp_path):
    (tmp_path / "2027-01-04.jsonl").write_text(json.dumps(ENTER | {"confidence": 60, "tradable": True}))
    signal_log.write(tmp_path)
    [row] = read(tmp_path)["log"]
    assert (row["date"], row["confidence"], row["side"], row["action"]) == ("2027-01-04", "60", "CALL", "TAKE")


def test_unexpected_file_does_not_hide_the_prices(tmp_path):
    save(tmp_path, "plan.json", checked_at=NOW.isoformat())
    found = agent.safely(NOW, True, TESTS, tmp_path)
    assert "cannot be read" in found["problem"] and found["conclusion"]["action"] == "No trade"


def test_file_that_a_reader_holds_is_written_a_moment_later(tmp_path, monkeypatch):
    tries, replace = [], files.Path.replace

    def held(self, target):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError
        return replace(self, target)

    monkeypatch.setattr(type(tmp_path), "replace", held)
    monkeypatch.setattr(files, "WAIT_SECONDS", 0)
    files.replace_text(tmp_path / "a.json", "{}")
    assert (tmp_path / "a.json").read_text() == "{}"
    monkeypatch.setattr(type(tmp_path), "replace", lambda *_: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        files.replace_text(tmp_path / "a.json", "{}")


def test_programs_beside_the_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path))
    started = []
    monkeypatch.setattr(companions.subprocess, "Popen", lambda command, **_: started.append(command[2:]) or 1)
    companions.start(CompanionsConfig())
    assert started == [[companions.ZONE_DESK, "--no-browser"], [companions.CHART]]
    started.clear()
    companions.start(CompanionsConfig(chart=False))
    assert started == [[companions.ZONE_DESK]]


def test_program_that_cannot_start_does_not_stop_the_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("ODTA_HOME", str(tmp_path))

    def fail(*_, **__):
        raise OSError("no")

    monkeypatch.setattr(companions.subprocess, "Popen", fail)
    assert companions.start(CompanionsConfig()) == {}


def test_program_that_stopped_is_only_a_warning(caplog):
    program = type("P", (), {"poll": lambda self: 1})()
    companions.warn_about_stopped({"Zone desk": program})
    assert "zones.bat" in caplog.text
