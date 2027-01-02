"""The dated log of NIFTY signals of 55% confidence or more, with the market at that moment.

Two tables in ~/.odta/signals, both open in Excel:
- signal-log.csv: one row per signal at confidence.LIMIT or above, with its exit
- market-log.csv: one row per day, also for a day without such a signal

They are rebuilt from the signal files and YYYY-MM-DD-market.json, so an edit in them is lost, and a
table that Excel holds open is brought up to date later. Confidence is the win rate of the rule's
backtest (odta/monitor/confidence.py), as it was when the signal came. Information only.

    python -m odta.signal_log

rebuilds both tables from the files.
"""

import csv
import json
import logging
import re
from pathlib import Path

from odta.monitor import confidence

logger = logging.getLogger("odta")

SIGNALS, DAYS = "signal-log.csv", "market-log.csv"
DAY_FILE = re.compile(r"(\d{4}-\d\d-\d\d)(-market\.json|\.jsonl)")
SIDES = {"CE": "CALL", "PE": "PUT"}


def snapshot(latest: dict, live: dict) -> dict:
    """The market in flat fields. latest is NiftySignals.latest, live is from get_live_market.

    What is not known is left out, never written as zero.
    """
    agents = latest.get("agents") or {}
    state, chain = agents.get("market_state") or {}, agents.get("option_chain") or {}
    # The ratio of the strikes near the money differs from the one of the whole expiry, which NSE and
    # other sites show. So both are kept, each under its own name.
    reading, whole = chain.get("reading") or {}, chain.get("all_strikes") or {}
    nifty = live.get("indices", {}).get("NIFTY", {})
    vix, breadth = live.get("india_vix", {}), live.get("breadth", {})
    found = {
        "nifty_time": live.get("as_of"),
        "nifty_open": nifty.get("open"),
        "nifty_high": nifty.get("high"),
        "nifty_low": nifty.get("low"),
        "nifty_last": nifty.get("last"),
        "nifty_change_percent": nifty.get("percChange"),
        "india_vix": vix.get("last"),
        "india_vix_change_percent": vix.get("percChange"),
        "stocks_up": breadth.get("advanced"),
        "stocks_down": breadth.get("declined"),
        "trend_10_days": state.get("state"),
        "support": latest.get("support"),
        "resistance": latest.get("resistance"),
        "chain_time": chain.get("time") if reading or whole else None,
        "chain": chain.get("summary") if reading or whole else None,
        "expiry_put_call_ratio": whole.get("pcr"),
        "expiry_largest_put_strike": whole.get("largest_put_strike"),
        "expiry_largest_call_strike": whole.get("largest_call_strike"),
        "put_call_ratio": reading.get("pcr"),
        "largest_put_strike": reading.get("put_wall"),
        "largest_call_strike": reading.get("call_wall"),
    }
    return {key: value for key, value in found.items() if value is not None}


def save_day(folder: Path, day: str, market: dict) -> None:
    """Update the day's market. A value that is missing now keeps its last one."""
    path = folder / f"{day}-market.json"
    _replace(path, json.dumps(_day_market(path) | market, indent=1))


def write(folder: Path) -> None:
    """Rebuild both tables."""
    days = sorted({m[1] for p in folder.iterdir() if (m := DAY_FILE.fullmatch(p.name))})
    signal_rows, day_rows = [], []
    for day in days:
        signals = _signals(folder / f"{day}.jsonl")
        rated = [(s, won) for s in signals if (won := _confidence(s)) is not None]
        high = [(s, won) for s, won in rated if won >= confidence.LIMIT]
        signal_rows += [_signal_row(day, s, won) for s, won in high]
        day_rows.append({"date": day} | _day_market(folder / f"{day}-market.json") | {
            "signals": len(signals),
            "highest_confidence": max((won for _, won in rated), default=None),
            "signals_logged": len(high),
        })
    # One table that Excel holds open must not stop the other
    problems = []
    for name, columns, rows in ((SIGNALS, SIGNAL_COLUMNS, signal_rows), (DAYS, DAY_COLUMNS, day_rows)):
        try:
            _write_table(folder / name, columns, rows)
        except OSError as e:
            problems.append(f"{name}: {e}")
    if problems:
        raise OSError("; ".join(problems))


NEAR = "nearest 21 strikes"  # 10 on each side of the money, as nifty_signals.py asks for
OI_COLUMNS = {
    "expiry_put_call_ratio": "Put-call ratio, whole expiry",
    "expiry_largest_put_strike": "Largest put OI strike, whole expiry",
    "expiry_largest_call_strike": "Largest call OI strike, whole expiry",
    "put_call_ratio": f"Put-call ratio, {NEAR}",
    "largest_put_strike": f"Largest put OI strike, {NEAR}",
    "largest_call_strike": f"Largest call OI strike, {NEAR}",
}
SIGNAL_COLUMNS = {
    "date": "Date", "time": "Time (IST)", "confidence": "Confidence %", "action": "Action", "setup": "Rule",
    "side": "Side", "option_symbol": "Option", "expiry": "Expiry", "quantity": "Lot size",
    "entry_premium": "Entry premium", "stop_premium": "Stop-loss premium",
    "index_stop": "Nifty stop", "index_target": "Nifty target", "exit_rule": "Exit rule",
    "spot": "Nifty", "nifty_change_percent": "Nifty change %", "trend_10_days": "10-day trend",
    "support": "Support", "resistance": "Resistance", "previous_high": "Yesterday high",
    "previous_low": "Yesterday low", "india_vix": "India VIX", "stocks_up": "Stocks up",
    "stocks_down": "Stocks down", "nifty_time": "Nifty change, VIX and stocks at",
    "chain_check": "Option chain check", **OI_COLUMNS, "chain": "Option chain and OI", "exit_time": "Exit time", "exit_premium": "Exit premium",
    "exit_reason": "Exit reason", "result": "Result for 1 lot before costs (Rs)",
}
DAY_COLUMNS = {
    "date": "Date", "nifty_time": "Nifty, VIX and stocks at", "nifty_open": "Nifty open",
    "nifty_high": "Nifty high", "nifty_low": "Nifty low", "nifty_last": "Nifty last",
    "nifty_change_percent": "Nifty change %", "trend_10_days": "10-day trend",
    "support": "Support", "resistance": "Resistance", "india_vix": "India VIX",
    "india_vix_change_percent": "India VIX change %", "stocks_up": "Stocks up",
    "stocks_down": "Stocks down", "chain_time": "Option chain at",
    **OI_COLUMNS, "chain": "Option chain and OI",
    "signals": "Signals", "highest_confidence": "Highest confidence %",
    "signals_logged": f"Signals at {confidence.LIMIT}% or above",
}


def _confidence(signal: dict) -> int | None:
    """As recorded with the signal. Signals from before this log have today's number."""
    if "confidence" in signal:
        return signal["confidence"]
    return confidence.of(signal.get("setup")).won


def _signal_row(day: str, signal: dict, won: int) -> dict:
    row = signal.get("market", {}) | signal | {
        "date": day, "time": signal["time"][11:19], "confidence": won,
        # A rule can win often and still lose money. Then it is logged and not bought
        "action": "TAKE" if signal.get("tradable", True) else "SKIP",
        "side": SIDES.get(signal.get("side"), signal.get("side")),
    }
    if signal.get("exit_premium") is not None:
        row["result"] = round(
            (signal["exit_premium"] - signal["entry_premium"]) * signal["quantity"]
        )
    return row


def _signals(path: Path) -> list[dict]:
    """The day's entries, each with its exit. An EXIT line repeats the levels as they were then,
    so the market of the entry comes from the ENTER line only."""
    found: dict[str, dict] = {}
    for text in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            event = json.loads(text)
            if event["event"] == "ENTER":
                found[event["id"]] = event
            elif event["id"] in found:
                found[event["id"]] |= {
                    "exit_time": event["time"][11:19],
                    "exit_premium": event["exit_premium"],
                    "exit_reason": event["exit_reason"],
                }
        except (ValueError, KeyError, TypeError):
            logger.warning("Skipped an unreadable line in %s", path)
    return list(found.values())


def _day_market(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_table(path: Path, columns: dict, rows: list[dict]) -> None:
    partial = path.with_suffix(".part")
    with open(partial, "w", newline="", encoding="utf-8-sig") as f:  # Excel needs the mark
        table = csv.DictWriter(f, columns, extrasaction="ignore")
        table.writerow(columns)
        table.writerows(rows)
    partial.replace(path)


def _replace(path: Path, text: str) -> None:
    partial = path.with_suffix(".part")
    partial.write_text(text, encoding="utf-8")
    partial.replace(path)


if __name__ == "__main__":
    from odta.broker.paytm.session import home

    folder = home() / "signals"
    folder.mkdir(exist_ok=True)
    write(folder)
    print(f"Wrote {folder / SIGNALS} and {folder / DAYS}")
