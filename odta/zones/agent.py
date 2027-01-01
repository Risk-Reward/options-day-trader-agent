"""What the trading agent and the marked INDmoney chart wrote today, for the Zone desk page.

It only reads the files in ~/.odta/signals, so the page, the chart and the agent show the same
signals. It calculates no signal of its own, and it has no order call.
"""

import csv
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from odta import signal_log
from odta.broker.paytm.session import home
from odta.monitor import confidence
from odta.monitor.indmoney_chart import PLAN_FILE, PLAN_KEPT, STALE, read_signals
from odta.strategy import heavyweights, stock_setups
from odta.utils.files import read_json

STOCKS_KEPT = timedelta(minutes=8)  # they are checked after every five-minute candle
LOG_ROWS = 20
SIDES = {"CE": "CALL", "PE": "PUT", "BUY": "BUY", "SHORT": "SHORT", "SELL": "SELL"}


def read(now: datetime, is_open: bool, tests: list[tuple[str, float]], folder: Path | None = None) -> dict:
    """tests: name and win rate of the rules that are not the agent's, for the conclusion."""
    folder = folder or home() / "signals"
    latest = read_json(folder / "latest.json")
    checked = _time(latest.get("checked_at"))
    running = checked is not None and now - checked <= STALE
    agents = latest.get("agents") or {}
    found = {
        "running": running,
        "checked": _stamp(checked),
        "action": str(latest.get("action", "")).replace("_", " "),
        "reason": latest.get("reason"),
        "trend": (agents.get("market_state") or {}).get("state"),
        "support": latest.get("support"),
        "resistance": latest.get("resistance"),
        "signals": _signals(folder, now),
        "plan": _plan(folder, now),
        "chain": _chain(agents.get("option_chain"), checked),
        "heavy": _heavy(read_json(folder / "heavyweights.json")),
        "shares": _shares(read_json(folder / "stocks-latest.json"), now),
        "log": _log(folder / signal_log.SIGNALS),
        "market": _market(folder, now),
    }
    return found | {"conclusion": conclude(found, is_open, tests)}


def conclude(found: dict, is_open: bool, tests: list[tuple[str, float]]) -> dict:
    """The one conclusion of the page. Only a signal that passed the entry rule can say enter."""
    shares = [s for s in found["shares"]["signals"] if s["enter"]]
    if not is_open:
        action, reason = "No trade", "The market is closed."
    elif found["running"] and found["action"] == "ENTER":
        action, reason = "Enter on paper", f"{found['reason']}."
    elif found["running"] and found["action"] == "HOLD":
        action, reason = "Hold", f"{found['reason']}."
    elif shares:
        names = ", ".join(f"{s['side']} {s['symbol']}" for s in shares)
        action, reason = "Enter on paper", f"{names}."
    elif not found["running"]:
        action, reason = "No trade", "The agent is not running, so no signal is checked now."
    else:
        action, reason = "No trade", f"{found['reason']}."
    if action == "No trade":
        own = [(c.name, c.won) for c in confidence.TESTED.values()]
        name, won = max(
            [*own, *((e.name, e.won) for e in stock_setups.EVIDENCE.values()), *tests],
            key=lambda t: t[1],
        )
        if won < confidence.LIMIT:
            reason += (
                f" Our best rule, {name}, won {won:g}% in its test, and you enter only at "
                f"{confidence.LIMIT}% or above."
            )
    return {"action": action, "reason": reason}


def _signals(folder: Path, now: datetime) -> list[dict]:
    """Today's NIFTY signals, newest first, each with its exit."""
    rows = {}
    for event in read_signals(folder, now)[2]:
        rows[event["id"]] = rows.get(event["id"], {}) | {event["event"]: event}
    result = []
    for events in rows.values():
        enter, leave = events.get("ENTER"), events.get("EXIT")
        if not enter:
            continue
        tested = confidence.of(enter.get("setup"))
        price = leave and leave.get("exit_premium")
        known = None not in (price, enter.get("entry_premium"), enter.get("quantity"))
        result.append({
            "time": enter["time"][11:16],
            "side": SIDES.get(enter["side"], enter["side"]),
            "rule": tested.name,
            "option": enter.get("option_symbol"),
            "entry": enter.get("entry_premium"),
            "stop": enter.get("stop_premium"),
            "spot": enter["spot"],
            "index_stop": enter.get("index_stop"),
            "index_target": enter.get("index_target"),
            "exit_time": leave and leave["time"][11:16],
            "exit": price,
            "exit_reason": leave and leave.get("exit_reason"),
            "result": round((price - enter["entry_premium"]) * enter["quantity"]) if known else None,
            "confidence": enter.get("confidence", tested.won),
            "chain": enter.get("chain_check"),
            "take": bool(enter.get("tradable", True)),
        })
    return result[::-1]


def _plan(folder: Path, now: datetime) -> dict | None:
    """The entries that the chart draws. The chart writes them, so both show the same."""
    plan = read_json(folder / PLAN_FILE)
    checked = _time(plan.get("checked_at"))
    if checked is None or now - checked > PLAN_KEPT:
        return None
    lines = []
    for line in plan["lines"]:
        tag, _, what = line["text"].partition(" | ")
        what = _words(what)
        lines.append({"price": line["price"], "tag": tag.partition(",")[0], "what": what,
                      "entry": " entry" in what, "takeable": line["takeable"]})
    return {"checked": _stamp(checked), "note": _words(plan["note"]),
            "lines": sorted(lines, key=lambda line: -line["price"])}


def _words(text: str) -> str:
    return re.sub(r"\b(CE|PE)\b", lambda m: SIDES[m[1]], text)


def _chain(chain: dict | None, checked: datetime | None) -> dict | None:
    if not chain or not chain.get("reading"):
        return None
    whole, near = chain.get("all_strikes") or {}, chain["reading"]
    build_ups = chain.get("open_interest") or {}
    return {
        "checked": f"{checked:%d %b} {chain['time'][:5]}",
        "call": chain["CE"],
        "put": chain["PE"],
        "whole": {"ratio": whole["pcr"], "put": whole["largest_put_strike"],
                  "call": whole["largest_call_strike"]} if whole else None,
        "near": {"ratio": near["pcr"], "put": near["put_wall"], "call": near["call_wall"]},
        "calls": (build_ups.get("calls") or {}).get("build_up"),
        "puts": (build_ups.get("puts") or {}).get("build_up"),
        "shift": (chain.get("shift") or {}).get("summary"),
    }


def _heavy(heavy: dict) -> dict | None:
    if not heavy.get("stocks"):
        return None
    return {
        "checked": _stamp(_time(heavy.get("time"))),
        "group": heavy["group"],
        "average": heavy["average"],
        "nifty": (heavy.get("nifty") or {}).get("group"),
        "agree": heavy.get("agree"),
        "covers": heavy.get("covers_percent", round(sum(heavyweights.WEIGHTS.values()), 1)),
        "stocks": [
            {"symbol": name, "weight": s["weight"], "group": s["group"], "build_up": s["build_up"],
             "change": s.get("future_change_percent")} for name, s in heavy["stocks"].items()
        ],
    }


def _shares(latest: dict, now: datetime) -> dict:
    checked = _time(latest.get("checked_at"))
    if checked is None or checked.date() != now.date():
        return {"checked": _stamp(checked), "count": 0, "signals": []}
    current = now - checked <= STOCKS_KEPT
    signals = [
        {"symbol": s["symbol"], "rule": s["rule"], "side": SIDES.get(s["side"], s["side"]),
         "enter": bool(current and s["action"] == "ENTER" and not s["exit_reason"]),
         **{k: s[k] for k in ("time", "entry", "stop", "target", "exit_time", "exit", "exit_reason",
                              "confidence")},
         "result": s["result_after_costs"]}
        for s in latest.get("signals", [])
    ]
    signals.sort(key=lambda s: s["time"], reverse=True)
    return {"checked": _stamp(checked), "count": len(latest.get("shares", [])), "signals": signals}


def _log(path: Path) -> list[dict]:
    """The newest rows of signal-log.csv, which holds only signals at the entry limit or above."""
    names = {column: key for key, column in signal_log.SIGNAL_COLUMNS.items()}
    wanted = ("date", "time", "confidence", "action", "setup", "side", "option_symbol",
              "entry_premium", "exit_premium", "exit_reason", "result")
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            rows = [{names.get(k, k): v for k, v in row.items()} for row in csv.DictReader(f)]
    except (OSError, ValueError, csv.Error):
        return []
    return [{k: row.get(k) or None for k in wanted} for row in rows[-LOG_ROWS:][::-1]]


def _market(folder: Path, now: datetime) -> dict:
    day = read_json(folder / f"{now.date()}-market.json")
    return {"vix": day.get("india_vix"), "vix_change": day.get("india_vix_change_percent"),
            "checked": day.get("nifty_time")}


def _time(text) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def _stamp(at: datetime | None) -> str | None:
    return at and f"{at:%d %b %H:%M}"


def safely(*args, **kwargs) -> dict:
    """read(), or only the reason if a file has an unexpected form. The prices must still show."""
    try:
        return read(*args, **kwargs)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return {"problem": f"The agent's files cannot be read: {type(e).__name__} {e}",
                "conclusion": {"action": "No trade", "reason": "The agent's signals cannot be read."}}


if __name__ == "__main__":  # to check the files without the page
    from odta.zones.desk import RULES_TESTED, current_time, is_open

    at = current_time()
    print(json.dumps(safely(at, is_open(at), RULES_TESTED), indent=1))
