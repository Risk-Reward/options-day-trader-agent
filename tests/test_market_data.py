"""Tests for the NSE database builder. The NSE files are small samples, not downloads."""

import io
import zipfile
from datetime import date, datetime

import duckdb
import pytest

from odta import market_data
from odta.constants import IST
from odta.market_data import MarketDataError, adjustment_for, parse_equities, parse_lots

HEADER = (
    "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, "
    "CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
)
LOTS = (
    "UNDERLYING ,SYMBOL ,FEB-26 ,MAR-26 \n"
    "NIFTY 50 ,NIFTY ,65 ,65 \n"
    "Derivatives on Individual Securities ,Symbol ,FEB-26 ,MAR-26 \n"
    "TATA CONSULTANCY ,TCS ,175 ,200 \n"
    "NEW NAME LTD ,NEWNAME ,500 , \n"
)


def row(symbol, day, prev, price, volume=1000, series="EQ"):
    return (
        f"{symbol}, {series}, {day:%d-%b-%Y}, {prev}, {price}, {price}, {price}, {price}, "
        f"{price}, {price}, {volume}, 1.5, 10, -, -\n"
    )


def nse_files():
    """Two sessions: TCS has a 1:1 bonus on the second, and OLDNAME becomes NEWNAME."""
    d1, d2 = date(2026, 2, 10), date(2026, 2, 11)
    index = (
        "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,"
        "Closing Index Value,Volume\nNifty 50,{:%d-%m-%Y},1,2,.5,1.5,9\nNifty X,{:%d-%m-%Y},-,-,-,1,-\n"
    )
    actions = io.BytesIO()
    with zipfile.ZipFile(actions, "w") as z:
        z.writestr("Bc110226.csv", "SERIES,SYMBOL,EX_DT,PURPOSE\nEQ,TCS,2026-02-11,BONUS 1:1  \n")
    files = {
        "content/fo/fo_mktlots.csv": LOTS,
        "content/fo/fo_secban.csv": "Securities in Ban For Trade Date 12-FEB-2026:\n1,TCS\n",
        "content/indices/ind_niftytotalmarket_list.csv":
            "Company Name,Industry,Symbol\nTCS Ltd.,Information Technology,TCS\n",
        "content/equities/symbolchange.csv": "New Name,OLDNAME,NEWNAME,11-FEB-2026\n",
        "products/content/sec_bhavdata_full_10022026.csv":
            HEADER + row("TCS", d1, 99, 100) + row("OLDNAME", d1, 50, 50),
        "products/content/sec_bhavdata_full_11022026.csv":
            HEADER + row("TCS", d2, 100, 51) + row("NEWNAME", d2, 50, 52),
        "content/indices/ind_close_all_10022026.csv": index.format(d1, d1),
        "content/indices/ind_close_all_11022026.csv": index.format(d2, d2),
    }
    files = {k: v.encode() for k, v in files.items()}
    files["archives/equities/bhavcopy/pr/PR110226.zip"] = actions.getvalue()
    return files


@pytest.fixture
def nse(monkeypatch):
    files = nse_files()
    requested = []

    def download(path):
        requested.append(path)
        return files.get(path)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return IST.localize(datetime(2026, 2, 12, 8, 30))

    monkeypatch.setattr(market_data, "download", download)
    monkeypatch.setattr(market_data, "datetime", Clock)
    files["requested"] = requested
    return files


def query(path, sql):
    with duckdb.connect(path) as conn:
        return conn.execute(sql).fetchall()


def test_build_adjusts_bonus_and_follows_rename(nse, tmp_path):
    path = str(tmp_path / "data" / "stocks.duckdb")
    result = market_data.refresh(path, date(2026, 2, 10))

    assert result["ban_date"] == date(2026, 2, 12)
    assert query(path, "SELECT symbol, close, prev_close, volume FROM daily_ohlcv") == [
        ("NEWNAME", 50, 50, 1000), ("NEWNAME", 52, 50, 1000),
        ("TCS", 50, 49.5, 2000), ("TCS", 51, 50, 1000),
    ]
    assert query(path, "SELECT symbol, lot_size, sector FROM fno_stocks ORDER BY 1") == [
        ("NEWNAME", 500, None), ("TCS", 175, "Information Technology"),
    ]
    assert query(path, "SELECT DISTINCT index_name FROM index_ohlcv") == [("NIFTY 50",)]
    assert query(path, "SELECT symbol FROM ban_list") == [("TCS",)]


def test_second_run_downloads_only_what_is_missing_and_keeps_agent_tables(nse, tmp_path):
    path = str(tmp_path / "stocks.duckdb")
    market_data.refresh(path, date(2026, 2, 10))
    before = query(path, "SELECT * FROM daily_ohlcv")
    query(path, "INSERT INTO decision_log (trade_date, phase, action_type, summary) "
                "VALUES ('2026-02-11', 'eod', 'skip', 'x')")
    nse["requested"].clear()

    market_data.refresh(path, date(2026, 2, 10))

    daily = [p for p in nse["requested"] if "bhavdata" in p or "ind_close" in p or "/pr/" in p]
    assert daily == [
        "products/content/sec_bhavdata_full_12022026.csv",
        "content/indices/ind_close_all_12022026.csv",
    ]
    assert query(path, "SELECT * FROM daily_ohlcv") == before
    assert query(path, "SELECT COUNT(*) FROM decision_log") == [(1,)]


def test_refuses_to_replace_a_foreign_database(nse, tmp_path):
    path = str(tmp_path / "stocks.duckdb")
    query(path, "CREATE TABLE daily_ohlcv AS SELECT 'TCS' AS symbol")
    with pytest.raises(MarketDataError, match="did not build"):
        market_data.refresh(path, date(2026, 2, 10))
    assert query(path, "SELECT * FROM daily_ohlcv") == [("TCS",)]


def test_file_repeating_an_older_session_is_ignored():
    content = (HEADER + row("TCS", date(2026, 12, 24), 1, 1)).encode()
    assert parse_equities(content, date(2026, 12, 27)).empty


def test_lots_are_kept_per_month_for_nifty_and_stocks():
    lots = parse_lots(LOTS.encode())
    assert lots[["symbol", "expiry_month", "lot_size"]].values.tolist() == [
        ["NIFTY", "FEB26", 65], ["NIFTY", "MAR26", 65],
        ["TCS", "FEB26", 175], ["TCS", "MAR26", 200], ["NEWNAME", "FEB26", 500],
    ]


@pytest.mark.parametrize(
    "purposes,ratio,factor",
    [
        ({"BONUS 4:1", "FV SPLT FRM RS 2 TO RE 1"}, 0.102, 0.1),
        ({"FVSPLT FRM RS 10 TO RS 2"}, 0.21, 0.2),
        ({"BONUS 1:4"}, 0.79, 0.8),
        ({"DEMERGER"}, 0.61, 0.61),
        ({"BONUS 1:1"}, 0.92, None),  # the price did not halve
        ({"SCH AGMT-BONUS NCRPS 4:1"}, 0.92, None),  # preference shares, not equity
        ({"DIV - RS 10 PER SH"}, 0.90, None),
        (set(), 0.85, None),  # a real fall
    ],
)
def test_adjustment_for(purposes, ratio, factor):
    found = adjustment_for(purposes, ratio)
    assert (found and found[0]) == (factor and pytest.approx(factor))
