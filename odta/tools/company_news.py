"""Company filings from NSE: announcements, board meeting dates and corporate actions.

NSE publishes them free and without a key, in a daily file (about 16:40 IST) and in feeds of the
latest items. They are what companies told the exchange, not press articles, analyst calls or
market news. Hours that neither source covers are reported, never passed off as "no news".
"""

import asyncio
import csv
import io
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from functools import lru_cache
from xml.etree import ElementTree

from odta.constants import IST
from odta.market_data import DOWNLOAD_THREADS, MarketDataError, download

logger = logging.getLogger("odta")

ANNOUNCEMENTS_FEED = "content/RSS/Online_announcements.xml"  # the latest 200 only
RESULTS_FEED = "content/RSS/Integrated_Filing_Financials.xml"  # the latest 20 only
# The daily file is made shortly after this time. Later filings are in the next day's file.
FILE_CUTOFF = time(16, 30)
# Companies announce a board meeting up to a month ahead.
MEETING_LOOKBACK_DAYS = 30
AHEAD_DAYS = 7
DOWNLOAD_TRIES = 2  # a trading decision may be waiting for the answer
MAX_SYMBOLS = 10
MAX_ITEMS = 12
MAX_TEXT = 400
INDICES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX"}

# Filed by almost every company, and says nothing about its business.
ROUTINE = re.compile(
    r"trading window|declaration of nav|newspaper|loss of (share )?certificate|"
    r"duplicate share certificate|esop|certificate under sebi|investor complaints",
    re.IGNORECASE,
)
RECORD = re.compile(r"^(?P<name>.+?) (?P<symbol>[A-Z0-9&-]+)\s* : (?P<body>.*)$")


@dataclass
class DayFile:
    day: date
    announcements: list[dict] = field(default_factory=list)
    meetings: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)


def _records(text: str) -> list[dict]:
    """Split a file into records. A record can run over several lines."""
    records: list[dict] = []
    for line in text.splitlines()[1:]:
        if match := RECORD.match(line):
            records.append(match.groupdict())
        elif records:
            records[-1]["body"] += " " + line
    for record in records:
        record["body"] = " ".join(record["body"].split())
    return records


def _parse_date(value: str) -> date | None:
    for layout in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.strip(), layout).date()
        except ValueError:
            continue
    return None


def parse_day_file(content: bytes, day: date) -> DayFile:
    result = DayFile(day)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        def read(prefix: str) -> str:
            name = next((n for n in archive.namelist() if n.lower().startswith(prefix)), None)
            if name is None:
                raise MarketDataError(f"NSE's file for {day} has no '{prefix}' part")
            return archive.read(name).decode("latin1")

        for record in _records(read("an")):
            # "Subject SYMBOL : text", or "Subject-XBRL Company Name has informed ..."
            body, symbol = record["body"], re.escape(record["symbol"])
            parts = re.split(rf" {symbol} : | (?={re.escape(record['name'])})", body, 1, re.IGNORECASE)
            subject, text = parts if len(parts) == 2 else ("", body)
            result.announcements.append({**record, "subject": subject, "text": text})
        for record in _records(read("bm")):
            meeting_day, _, purpose = record["body"].partition(" : ")
            if on := _parse_date(meeting_day):
                result.meetings.append({**record, "date": on, "purpose": purpose})
        for row in csv.DictReader(io.StringIO(read("bc"))):
            on = _parse_date(row["EX_DT"] or "")
            if on and row["SERIES"].strip() == "EQ":
                result.actions.append(
                    {"symbol": row["SYMBOL"].strip(), "date": on, "purpose": row["PURPOSE"].strip()}
                )
    return result


@lru_cache(maxsize=64)
def _stored_day_file(day: date) -> DayFile:
    content = download(f"archives/equities/bhavcopy/pr/PR{day:%d%m%y}.zip", DOWNLOAD_TRIES)
    if content is None:
        raise FileNotFoundError(day)  # not cached: today's file appears in the evening
    return parse_day_file(content, day)


def _day_file(day: date) -> DayFile | None:
    try:
        return _stored_day_file(day)
    except FileNotFoundError:
        return None


def _feed_time(value: str) -> datetime:
    value = value.strip()
    try:
        return IST.localize(datetime.strptime(value, "%d-%b-%Y %H:%M:%S"))
    except ValueError:
        return parsedate_to_datetime(value).astimezone(IST)


def parse_feed(content: bytes) -> list[dict]:
    items = []
    for item in ElementTree.fromstring(content).iter("item"):
        text, _, subject = (item.findtext("description") or "").partition("|SUBJECT:")
        link = item.findtext("link") or ""
        # Attachments are named SYMBOL_date_... , except the ones in the xbrl folder.
        match = re.search(r"/corporate/([A-Z0-9&-]+)_\d", link)
        items.append({
            "name": " ".join((item.findtext("title") or "").split()),
            "symbol": match.group(1) if match else None,
            "at": _feed_time(item.findtext("pubDate") or ""),
            "subject": subject.strip(),
            "text": " ".join(text.split()),
        })
    return items


def _feed(path: str) -> list[dict]:
    content = download(path, DOWNLOAD_TRIES)
    if content is None:
        raise MarketDataError(f"NSE has no {path}")
    return parse_feed(content)


def _name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _shorten(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT].rstrip() + "..."


def _collect(symbols: list[str], days_back: int, now: datetime) -> dict:
    today = now.date()
    days = [today - timedelta(days=n) for n in range(MEETING_LOOKBACK_DAYS)]
    problems = []

    def safely(load, argument, what):
        try:
            return load(argument)
        except Exception as e:  # noqa: BLE001  one bad source must not hide the others
            logger.warning("Company news: %s could not be read: %s", what, e)
            problems.append(f"{what} could not be read.")
            return None

    with ThreadPoolExecutor(DOWNLOAD_THREADS) as pool:
        weekdays = [d for d in days if d.weekday() < 5]
        loaded = pool.map(lambda d: safely(_day_file, d, f"NSE's file for {d:%d-%b}"), weekdays)
        latest = pool.submit(safely, _feed, ANNOUNCEMENTS_FEED, "NSE's latest announcements")
        results = pool.submit(safely, _feed, RESULTS_FEED, "NSE's latest results filings")
        files = [f for f in loaded if f]  # newest first
        latest, results = latest.result(), results.result()

    if not files and not latest:
        return {
            "status": "error",
            "reason": "NSE's filings could not be read, so no news was checked. "
            "Do not assume there is none.",
        }

    first_day = today - timedelta(days=days_back)
    # The feeds give a company's name, and not always its symbol.
    symbol_of = {_name_key(r["name"]): r["symbol"] for f in files for r in f.announcements}
    file_end = IST.localize(datetime.combine(files[0].day, FILE_CUTOFF)) if files else None

    recent = [
        {**item, "symbol": item["symbol"] or symbol_of.get(_name_key(item["name"]))}
        for item in latest or []
        if not file_end or item["at"] > file_end
    ]
    # A file has no times, only its day. Feed items are newer, so they come first.
    filings = [
        (r["symbol"], f"{r['at']:%d-%b %H:%M}", r["subject"], r["text"])
        for r in sorted(recent, key=lambda r: r["at"], reverse=True)
        if r["at"].date() >= first_day
    ]
    filings += [
        (r["symbol"], f"{f.day:%d-%b}", r["subject"], r["text"])
        for f in files if f.day >= first_day
        for r in f.announcements
    ]
    results_filed = [
        (symbol_of.get(_name_key(r["name"])), r["at"])
        for r in results or [] if r["at"].date() >= first_day
    ]

    companies = {}
    for symbol in symbols:
        if symbol in INDICES:
            companies[symbol] = {"note": "An index has no company filings."}
            continue
        seen, announcements, routine = set(), [], 0
        for filer, when, subject, text in filings:
            if filer != symbol or text in seen:
                continue
            seen.add(text)
            if ROUTINE.search(subject or text[:80]):
                routine += 1
            else:
                announcements.append({"filed": when, "subject": subject, "text": _shorten(text)})
        # Meetings since the first day are kept: results may have come out after the last file.
        meetings = {
            m["date"]: m["purpose"]
            for f in reversed(files) for m in f.meetings
            if m["symbol"] == symbol and first_day <= m["date"] <= today + timedelta(AHEAD_DAYS)
        }
        actions = {
            (a["date"], a["purpose"])
            for f in files[:1] for a in f.actions
            if a["symbol"] == symbol and today <= a["date"] <= today + timedelta(AHEAD_DAYS)
        }
        company = {
            "announcements": announcements[:MAX_ITEMS],
            "routine_filings_left_out": routine,
            "board_meetings": [
                {"date": f"{on:%d-%b-%Y}", "purpose": _shorten(purpose)}
                for on, purpose in sorted(meetings.items())
            ],
            "ex_dates": [
                {"date": f"{on:%d-%b-%Y}", "purpose": purpose} for on, purpose in sorted(actions)
            ],
            "results_filed": [f"{at:%d-%b %H:%M}" for filer, at in results_filed if filer == symbol],
        }
        if len(announcements) > MAX_ITEMS:
            company["older_announcements_left_out"] = len(announcements) - MAX_ITEMS
        companies[symbol] = company

    if file_end and latest:
        oldest = min(item["at"] for item in latest)
        if oldest > file_end:
            problems.append(
                f"Filings made between {file_end:%d-%b %H:%M} and {oldest:%d-%b %H:%M} IST are "
                "not covered. Results often come out in those hours."
            )
    elif not files:
        problems.append("Only the latest filings were read, not the daily files.")

    return {
        "status": "success",
        "as_of": f"{now:%d-%b-%Y %H:%M} IST",
        "source": "NSE company filings. No press, analyst, sector or global news.",
        "not_covered": problems,
        "companies": companies,
    }


async def get_company_news(symbols: list[str], days_back: int = 3) -> dict:
    """Get what companies filed with NSE: announcements, board meetings, results and ex-dates.

    These are exchange filings only. There is no press, analyst, sector or global news in them.
    An empty list means nothing was found in the hours covered: check not_covered first.

    Args:
        symbols: NSE stock symbols, such as ["RELIANCE", "TCS"]. At most 10 per call.
        days_back: How many days of announcements to include, from 1 to 7.

    Returns:
        dict with status, as_of, source, not_covered (hours or files that are missing), and
        companies: by symbol, the announcements, board_meetings, ex_dates and results_filed
    """
    try:
        wanted = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
        if not wanted or len(wanted) > MAX_SYMBOLS:
            return {"status": "error", "reason": f"Give 1 to {MAX_SYMBOLS} NSE symbols per call."}
        # In a thread: the downloads must not hold up the stop-loss watcher.
        return await asyncio.to_thread(
            _collect, wanted, min(max(int(days_back), 1), 7), datetime.now(IST)
        )
    except Exception as e:  # an error raised by a tool would end the trading session
        logger.exception("Company news failed")
        return {"status": "error", "reason": f"No news was checked: {e}. Do not assume there is none."}
