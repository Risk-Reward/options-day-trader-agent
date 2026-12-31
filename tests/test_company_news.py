"""Tests the NSE filings tool on files in NSE's layout. Only the download is replaced."""

import asyncio
import io
import zipfile
from datetime import date, datetime

import pytest

from odta.agents.news import build_news_agent
from odta.constants import IST
from odta.market_data import MarketDataError
from odta.models.config import AppConfig
from odta.tools import company_news

# Lines from NSE's file of 30 Dec 2026, shortened.
AN = """COMPANY NAME    SYMBOL    : ANNOUNCEMENTS
Bajaj Finserv Limited BAJAJFINSV : Trading Window BAJAJFINSV : Bajaj Finserv Limited has informed the Exchange regarding the Trading Window closure
MphasiS Limited MPHASIS : Board Meeting Intimation MPHASIS LIMITED has informed the Exchange about Board Meeting to be held on 21-Jan-2027
Mahindra & Mahindra Limited M&M : Press Release M&M : Mahindra & Mahindra Limited has informed the Exchange regarding a press release.
 It has a second line:

 -1. and a third
"""
BM = """COMPANY NAME    SYMBOL     : BM DATE    : BM PURPOSE
MphasiS Limited MPHASIS : 30-DEC-2026 : Financial Results To consider the results
Mahindra & Mahindra Limited M&M : 27-JAN-2027 : Financial Results Too far ahead
"""
BC = """SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE
EQ,M&M,MAHINDRA,2027-01-01,,,2027-01-01,,,INT DIV - RS 6 PER SHARE
N1,M&M,MAHINDRA BOND,2027-01-01,,,2027-01-01,,,INTEREST PAYMENT
"""
ITEM = "<item><title>{}</title><link>{}</link><description>{}</description><pubDate>{}</pubDate></item>"
LINK = "https://nsearchives.nseindia.in/corporate/"


def day_zip(an=AN, bm=BM, bc=BC):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in (("an30122026.txt", an), ("bm30122026.txt", bm), ("bc30122026.csv", bc)):
            archive.writestr(name, text.encode("latin1"))
    return buffer.getvalue()


def feed(*items):
    return f"<rss><channel>{''.join(ITEM.format(*i) for i in items)}</channel></rss>".encode()


@pytest.fixture
def nse(monkeypatch):
    """NSE's files by the start of their path. An exception is raised, a missing one is a 404."""
    files = {
        "archives/equities/bhavcopy/pr/PR301226": day_zip(),
        company_news.ANNOUNCEMENTS_FEED: feed(
            ("MphasiS Limited", LINK + "xbrl/X_1.xml",
             "MphasiS Limited won an order |SUBJECT: Bagging of orders", "31-Dec-2026 07:10:00"),
            ("Renamed Limited", LINK + "M&amp;M_31122026_PR.pdf",
             "A new plant |SUBJECT: Capacity addition", "31-Dec-2026 00:07:37"),
        ),
        company_news.RESULTS_FEED: feed(
            ("MphasiS Limited", "", "Integrated Filing- Financials|Original|", "30-Dec-2026 19:05:00")
        ),
    }

    def download(path, attempts=None):
        content = next((c for p, c in files.items() if path.startswith(p)), None)
        if isinstance(content, Exception):
            raise content
        return content

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return IST.localize(datetime(2026, 12, 31, 8, 50))

    monkeypatch.setattr(company_news, "download", download)
    monkeypatch.setattr(company_news, "datetime", Clock)
    company_news._stored_day_file.cache_clear()
    yield files
    company_news._stored_day_file.cache_clear()


def news(*symbols, **kwargs):
    return asyncio.run(company_news.get_company_news(list(symbols), **kwargs))


def test_filings_from_the_file_and_the_feed_are_joined(nse):
    companies = news("mphasis", "M&M")["companies"]

    mphasis = companies["MPHASIS"]
    assert [(a["filed"], a["subject"]) for a in mphasis["announcements"]] == [
        ("31-Dec 07:10", "Bagging of orders"),  # matched by company name
        ("30-Dec", "Board Meeting Intimation"),
    ]
    assert mphasis["board_meetings"][0]["date"] == "30-Dec-2026"  # yesterday's results meeting
    assert mphasis["results_filed"] == ["30-Dec 19:05"]

    mm = companies["M&M"]
    assert mm["announcements"][0]["subject"] == "Capacity addition"  # matched by attachment name
    assert mm["announcements"][1]["text"].endswith("It has a second line: -1. and a third")
    assert mm["board_meetings"] == []
    assert mm["ex_dates"] == [{"date": "01-Jan-2027", "purpose": "INT DIV - RS 6 PER SHARE"}]


def test_routine_filings_are_counted_not_listed(nse):
    company = news("BAJAJFINSV")["companies"]["BAJAJFINSV"]
    assert company["announcements"] == []
    assert company["routine_filings_left_out"] == 1


def test_hours_without_a_source_are_reported(nse):
    assert "between 30-Dec 16:30 and 31-Dec 00:07" in news("MPHASIS")["not_covered"][0]


def test_no_gap_when_the_feed_reaches_back_to_the_file(nse):
    nse[company_news.ANNOUNCEMENTS_FEED] = feed(
        ("MphasiS Limited", "", "Old |SUBJECT: Updates", "30-Dec-2026 16:00:00"),
        ("MphasiS Limited", "", "New |SUBJECT: Updates", "30-Dec-2026 18:00:00"),
    )
    result = news("MPHASIS")
    assert result["not_covered"] == []
    texts = [a["text"] for a in result["companies"]["MPHASIS"]["announcements"]]
    assert "New" in texts and "Old" not in texts


def test_one_failed_source_is_named_and_the_rest_is_used(nse):
    nse[company_news.ANNOUNCEMENTS_FEED] = MarketDataError("timeout")
    result = news("MPHASIS")
    assert result["status"] == "success"
    assert "NSE's latest announcements could not be read." in result["not_covered"]
    assert result["companies"]["MPHASIS"]["announcements"]


def test_nothing_readable_is_an_error_not_an_empty_answer(nse):
    for path in nse:
        nse[path] = MarketDataError("offline")
    result = news("MPHASIS")
    assert result["status"] == "error"
    assert "Do not assume" in result["reason"]


def test_missing_file_is_asked_for_again(nse):
    today = "archives/equities/bhavcopy/pr/PR311226"
    assert company_news._day_file(date(2026, 12, 31)) is None
    nse[today] = day_zip()
    assert company_news._day_file(date(2026, 12, 31)).announcements


def test_index_and_bad_input(nse):
    assert "no company filings" in news("NIFTY")["companies"]["NIFTY"]["note"]
    assert news()["status"] == "error"
    assert news(*[f"S{n}" for n in range(11)])["status"] == "error"


def test_an_unexpected_failure_is_returned_not_raised(nse, monkeypatch):
    monkeypatch.setattr(company_news, "_collect", lambda *a: 1 / 0)
    assert "No news was checked" in news("MPHASIS")["reason"]
    assert news("MPHASIS", days_back="a week")["status"] == "error"


@pytest.mark.parametrize("source,tool", [
    ("nse_filings", "get_company_news"), ("google_search", "google_search"),
])
def test_config_picks_the_source(source, tool):
    agent = build_news_agent(AppConfig(llm={"model": "unused"}, news={"source": source}))
    assert [getattr(t, "__name__", None) or t.name for t in agent.tools] == [tool]
