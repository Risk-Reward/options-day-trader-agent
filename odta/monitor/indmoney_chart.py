"""Opens INDmoney's own Nifty chart in a normal Edge window and marks it.

    python -m odta.monitor.indmoney_chart

Two tabs: 1 day with 5-minute candles, and 5 days with 15-minute candles. Both get support and
resistance, every possible entry with its confidence (possible_entries.py and confidence.py), and the
entry, stop-loss and exit of each signal in ~/.odta/signals. Zone desk (odta/zones) adds its order
blocks and liquidity through zones.json, and reads the possible entries back from plan.json. If it
runs, it opens as a third tab. It uses INDmoney's public page, so no login or MPIN is needed. It only draws: it never clicks and never orders.
Close the window to stop it.
"""

import json
import socket
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from odta.broker.paytm.session import home
from odta.constants import IST
from odta.monitor.confidence import TESTED
from odta.monitor.pair_plan import five_minute_candles
from odta.monitor.possible_entries import overview
from odta.utils.files import read_json, replace_text

URL = "https://www.indmoney.com/indices/nifty-50/technicalchart"
VIEWS = (("5", 1), ("15", 5))  # candle minutes, days shown
CHECK_SECONDS = 15
STALE = timedelta(minutes=2)
TAGS = {
    rule: {"tag": c.tag, "percent": c.percent, "takeable": c.takeable} for rule, c in TESTED.items()
}
PLAN_KEPT = timedelta(minutes=6)
SOURCE_KEPT = timedelta(seconds=90)
NO_PLAN = {
    "pairs": [], "lines": [],
    "note": "Possible entries need a chart on 5 minutes with all candles of today",
}
PLAN_FILE, ZONES_FILE = "plan.json", "zones.json"
ZONES_KEPT = timedelta(minutes=5)
ZONE_DESK = ("127.0.0.1", 8770)
SCRIPT = Path(__file__).with_name("indmoney_chart.js")


def read_signals(folder: Path, now: datetime) -> tuple[str, dict, list[dict]]:
    """What to say about the agent, the levels it uses, and today's entries and exits."""
    agent = {}
    try:
        latest = json.loads((folder / "latest.json").read_text(encoding="utf-8"))
        checked = datetime.fromisoformat(latest["checked_at"])
        if checked.date() == now.date():
            agent = {key: latest.get(key) for key in ("previous_high", "previous_low")}
        if now - checked > STALE:
            status = f"Agent is not running (last check {checked:%d %b %H:%M})"
        else:
            agent |= {key: latest.get(key) for key in ("support", "resistance")}
            action = str(latest["action"]).replace("_", " ")
            heavy = (latest.get("agents") or {}).get("heavyweights") or {}
            top7 = f"Top 7 stocks {heavy['group']} (info only). " if heavy.get("group") else ""
            status = f"Agent {checked:%H:%M}: {action}. {top7}{latest['reason']}"
    except (OSError, ValueError, KeyError, TypeError):
        status = "Agent has not written a signal yet"
    events = []
    try:
        lines = (folder / f"{now.date()}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            event = json.loads(line)
            if {"id", "event", "time", "side", "spot"} <= event.keys():
                events.append(event)
        except (ValueError, AttributeError):  # the last line may still be being written
            continue
    return status, agent, events


def read_zones(folder: Path, now: datetime) -> dict:
    """NIFTY's order blocks and liquidity from Zone desk, if it is running."""
    found = read_json(folder / ZONES_FILE)
    try:
        if now - datetime.fromisoformat(found["checked_at"]) <= ZONES_KEPT:
            return {"zones": found["zones"], "levels": found["levels"], "status": ""}
    except (KeyError, TypeError, ValueError):
        pass
    return {"zones": [], "levels": [], "status": "Zone desk is not running, so no order blocks"}


def save_plan(folder: Path, plan: dict | None, now: datetime) -> None:
    """The possible entries for Zone desk. It must never stop the chart."""
    if not plan:
        return
    try:
        replace_text(folder / PLAN_FILE, json.dumps(
            {"checked_at": now.isoformat(timespec="seconds"), **plan}))
    except OSError as e:
        print(f"{now:%H:%M:%S} Zone desk did not get the possible entries: {e}", flush=True)


def zone_desk_is_open() -> bool:
    try:
        with socket.create_connection(ZONE_DESK, timeout=0.5):
            return True
    except OSError:
        return False


class Overview:
    """One set of trades and possible entries for all tabs, from the tab with the most candles.

    A chart on 1 minute goes back too little for STACK, so its lines would come and go.
    """

    def __init__(self):
        self.now, self._size, self._at = None, 0, None

    def update(self, found: list[dict | None], events: list, now: datetime) -> bool:
        """found holds the candles of each tab, or None. Returns whether anything changed."""
        before, age = self.now, now - self._at if self._at else PLAN_KEPT
        sets = [(five_minute_candles(c["rows"], c["size"], c["as_of"]), c) for c in found if c]
        for days, c in sorted(sets, key=lambda s: -sum(map(len, s[0].values()))):
            size = sum(map(len, days.values()))
            if size < 0.9 * self._size and age < SOURCE_KEPT:
                break  # the better chart is only loading
            new = overview(days, c["today"], c["windows"], events)
            if new:
                self.now, self._size, self._at = new, size, now
                return new != before
        if age >= PLAN_KEPT:
            self.now = None
        return self.now != before


def mark(
    page, view: tuple[str, int], folder: Path, planned: dict | None = None, settle: int = 2000
) -> dict:
    now = datetime.now(IST).replace(tzinfo=None)
    status, agent, events = read_signals(folder, now)
    resolution, days = view
    return page.evaluate(SCRIPT.read_text(encoding="utf-8"), {
        "resolution": resolution, "view": days, "status": status, "agent": agent, "events": events,
        "plan": planned or NO_PLAN, "tags": TAGS,
        "blocks": read_zones(folder, now),
        "settle": settle,
    })


def open_browser(playwright):
    from playwright.sync_api import Error

    options = {"user_data_dir": str(home() / "chart-browser"), "headless": False,
               "no_viewport": True, "chromium_sandbox": True, "args": ["--start-maximized"]}
    for channel in ("msedge", "chrome"):
        try:
            return playwright.chromium.launch_persistent_context(channel=channel, **options)
        except Error as e:
            problem = e
    raise SystemExit(f"Could not open Edge or Chrome: {problem}")


def main() -> None:
    from playwright.sync_api import Error, sync_playwright

    folder = home() / "signals"
    with sync_playwright() as playwright:
        browser = open_browser(playwright)
        pages = [browser.pages[0] if browser.pages else browser.new_page(), browser.new_page()]
        for page in pages:
            page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
        pages[0].bring_to_front()
        shown, plan, desk = {}, Overview(), None

        def draw() -> list[dict | None]:
            found = []
            for number, (page, view) in enumerate(zip(pages, VIEWS), 1):
                if page.is_closed():
                    continue
                try:
                    result = mark(page, view, folder, plan.now)
                except Error as e:  # the page was reloaded or closed meanwhile
                    result = {"waiting": str(e).splitlines()[0]}
                found.append(result.get("candles"))
                line = result.get("waiting") or (
                    f"{result['resolution']} minutes, last candle {result['last']}, {result['price']}, "
                    f"{result['blocks']} order blocks"
                )
                if shown.get(number) != line:
                    print(f"{datetime.now(IST):%H:%M:%S} Tab {number}: {line}", flush=True)
                    shown[number] = line
            return found

        while any(not page.is_closed() for page in pages):
            found, now = draw(), datetime.now(IST).replace(tzinfo=None)
            if plan.update(found, read_signals(folder, now)[2], now):
                print(f"{now:%H:%M:%S} {json.dumps(plan.now)}", flush=True)  # to read it back later
                draw()
            save_plan(folder, plan.now, now)
            if desk is None and zone_desk_is_open():
                desk = browser.new_page()  # once: a tab that the person closes stays closed
                try:
                    desk.goto(f"http://localhost:{ZONE_DESK[1]}", wait_until="domcontentloaded")
                    pages[0].bring_to_front()
                except Error as e:
                    print(f"{now:%H:%M:%S} Zone desk did not open: {str(e).splitlines()[0]}", flush=True)
            time.sleep(CHECK_SECONDS)
    print("The chart window was closed.")


if __name__ == "__main__":
    sys.exit(main())
