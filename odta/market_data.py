"""Builds and refreshes the market database from NSE's public end-of-day files.

    python -m odta.market_data                      # build, or add the missing days
    python -m odta.market_data --start 2024-01-01   # with a longer history

The first run downloads every day since --start. Later runs fetch only what is new,
and an interrupted run continues where it stopped. The agent's own tables (diary,
decision log, paper positions) are never touched.

NSE offers these files for information and personal use. Do not redistribute them:
keep the database out of the repository.
"""

import argparse
import csv
import io
import logging
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

from odta.constants import IST
from odta.db.schema import initialize_database
from odta.models.config import load_config

logger = logging.getLogger("odta")

ARCHIVE = "https://nsearchives.nseindia.com"
DEFAULT_START = date(2025, 1, 1)
DOWNLOAD_THREADS = 4
DOWNLOAD_ATTEMPTS = 4
DAYS_PER_BATCH = 40
# A file missing for longer than this is a holiday, not a late upload.
LATE_UPLOAD_DAYS = 5

# An overnight fall this large in an F&O stock may be a split, bonus or demerger.
GAP_RATIO = 0.93
# A fall this large is rarely news, so it is reported if no action explains it.
UNEXPLAINED_RATIO = 0.75
# How far the opening price may be from the split or bonus ratio.
GAP_TOLERANCE = 0.20

BONUS = re.compile(r"^BONUS\s+(\d+):(\d+)")
SPLIT = re.compile(r"SPL\w*\s+FRM\s+R[SE]\s*([\d.]+)\s*TO\s*R[SE]\s*([\d.]+)")

# Actions that NSE's own ex-date files leave out.
MISSING_ACTIONS = {
    ("SHRIRAMFIN", date(2025, 1, 10)): {"FV SPLT FRM RS 10 TO RS 2"},
}

TABLES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS fno_stocks (
        symbol VARCHAR PRIMARY KEY, company_name VARCHAR, lot_size INTEGER,
        last_updated TIMESTAMP, sector VARCHAR, industry VARCHAR
    )
    """,
    # Every NSE stock as published, so that a stock added to F&O later has its history.
    """
    CREATE TABLE IF NOT EXISTS nse_daily_raw (
        symbol VARCHAR, date DATE, series VARCHAR, open DOUBLE, high DOUBLE, low DOUBLE,
        close DOUBLE, prev_close DOUBLE, volume BIGINT, value DOUBLE, vwap DOUBLE,
        trades BIGINT, delivery_volume BIGINT, delivery_pct DOUBLE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS index_ohlcv (
        index_name VARCHAR, date DATE, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
        volume BIGINT
    )
    """,
    # Prices before ex_date are multiplied by factor.
    """
    CREATE TABLE IF NOT EXISTS price_adjustments (
        symbol VARCHAR, ex_date DATE, factor DOUBLE, reason VARCHAR,
        PRIMARY KEY (symbol, ex_date)
    )
    """,
    "CREATE TABLE IF NOT EXISTS nse_loaded (kind VARCHAR, date DATE, PRIMARY KEY (kind, date))",
]


class MarketDataError(Exception):
    """NSE could not be reached, or a file is not in the expected layout."""


def download(path: str, attempts: int = DOWNLOAD_ATTEMPTS) -> bytes | None:
    """Return the file, or None if NSE does not have it."""
    request = urllib.request.Request(f"{ARCHIVE}/{path}", headers={"User-Agent": "odta/0.1"})
    for attempt in range(attempts):
        if attempt:
            time.sleep(2**attempt)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            error = e
        except OSError as e:
            error = e
    raise MarketDataError(f"Could not download {path}: {error}")


def _read_csv(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content), skipinitialspace=True, dtype=str)
    df.columns = df.columns.str.strip()
    return df.apply(lambda column: column.str.strip())


def _numbers(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Convert to numbers. NSE writes '-' for a missing value."""
    return df[columns].apply(pd.to_numeric, errors="coerce")


def parse_equities(content: bytes, day: date) -> pd.DataFrame:
    df = _read_csv(content)
    # On a non-trading day NSE can serve the previous session's file under the new name.
    df = df[pd.to_datetime(df["DATE1"], format="%d-%b-%Y").dt.date == day]
    # EQ is the normal series; BE is where NSE moves a stock to delivery-only trading.
    df = df[df["SERIES"].isin(["EQ", "BE"])].sort_values("SERIES", ascending=False)
    df = df.drop_duplicates("SYMBOL").reset_index(drop=True)
    n = _numbers(df, list(df.columns[3:]))
    return pd.DataFrame(
        {
            "symbol": df["SYMBOL"],
            "date": day,
            "series": df["SERIES"],
            "open": n["OPEN_PRICE"],
            "high": n["HIGH_PRICE"],
            "low": n["LOW_PRICE"],
            "close": n["CLOSE_PRICE"],
            "prev_close": n["PREV_CLOSE"],
            "volume": n["TTL_TRD_QNTY"],
            "value": n["TURNOVER_LACS"] * 100_000,
            "vwap": n["AVG_PRICE"],
            "trades": n["NO_OF_TRADES"],
            "delivery_volume": n["DELIV_QTY"],
            "delivery_pct": n["DELIV_PER"],
        }
    )


def parse_indices(content: bytes, day: date) -> pd.DataFrame:
    df = _read_csv(content)
    df = df[pd.to_datetime(df["Index Date"], format="%d-%m-%Y").dt.date == day]
    df = df.reset_index(drop=True)
    columns = ["Open Index Value", "High Index Value", "Low Index Value", "Closing Index Value"]
    n = _numbers(df, [*columns, "Volume"])
    result = pd.DataFrame(
        {
            "index_name": df["Index Name"].str.upper(),
            "date": day,
            "open": n[columns[0]],
            "high": n[columns[1]],
            "low": n[columns[2]],
            "close": n[columns[3]],
            "volume": n["Volume"],
        }
    )
    return result.dropna(subset=["open", "high", "low", "close"])


DAILY_FILES = {
    # kind: (path, parser, table)
    "equities": (
        "products/content/sec_bhavdata_full_{:%d%m%Y}.csv", parse_equities, "nse_daily_raw"
    ),
    "indices": ("content/indices/ind_close_all_{:%d%m%Y}.csv", parse_indices, "index_ohlcv"),
}


def load_daily_files(conn, start: date, today: date) -> None:
    """Load every day not loaded yet. Weekends are included: NSE holds some sessions then."""
    for kind, (path, parse, table) in DAILY_FILES.items():
        loaded = {
            d for (d,) in conn.execute(
                "SELECT date FROM nse_loaded WHERE kind = ?", [kind]
            ).fetchall()
        }
        days = [start + timedelta(days=i) for i in range((today - start).days + 1)]
        days = [d for d in days if d not in loaded]

        def fetch(day):
            content = download(path.format(day))
            return day, None if content is None else parse(content, day)

        with ThreadPoolExecutor(DOWNLOAD_THREADS) as pool:
            for i in range(0, len(days), DAYS_PER_BATCH):
                batch = list(pool.map(fetch, days[i:i + DAYS_PER_BATCH]))
                conn.begin()
                for day, frame in batch:
                    if frame is not None and not frame.empty:
                        conn.execute(f"DELETE FROM {table} WHERE date = ?", [day])
                        conn.execute(f"INSERT INTO {table} BY NAME SELECT * FROM frame")
                    elif (today - day).days <= LATE_UPLOAD_DAYS:
                        continue  # look again next time
                    conn.execute("INSERT INTO nse_loaded VALUES (?, ?)", [kind, day])
                conn.commit()
                print(f"  {kind}: {min(i + DAYS_PER_BATCH, len(days))} of {len(days)} days", flush=True)


def parse_lots(content: bytes) -> pd.DataFrame:
    """Lot size of NIFTY and each stock, per expiry month. NSE changes lots from one month to the next."""
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(content.decode("latin1")))]
    # Index contracts come first, then a second header row, then the stocks. The two parts can
    # have different months.
    header = next((i for i, row in enumerate(rows) if row[1:2] == ["Symbol"]), None)
    if header is None:
        raise MarketDataError("The NSE lot size file has no stock section")
    nifty = [row for row in rows[:header] if row[1:2] == ["NIFTY"]]
    return pd.DataFrame(
        [
            (row[1], row[0], position, month.replace("-", "").upper(), int(lot))
            for months, part in ((rows[0], nifty), (rows[header], rows[header + 1:]))
            for row in part
            for position, (month, lot) in enumerate(zip(months[2:], row[2:]))
            if month and lot
        ],
        columns=["symbol", "company_name", "position", "expiry_month", "lot_size"],
    )


def _required(path: str) -> bytes:
    content = download(path)
    if content is None:
        raise MarketDataError(f"NSE no longer has {path}")
    return content


def load_stock_list(conn, now: datetime) -> None:
    lots = parse_lots(_required("content/fo/fo_mktlots.csv"))
    sectors = _read_csv(_required("content/indices/ind_niftytotalmarket_list.csv"))
    sectors = sectors[["Symbol", "Industry"]]
    updated = now.replace(tzinfo=None)

    conn.begin()
    conn.execute("DELETE FROM fno_lots")
    conn.execute("INSERT INTO fno_lots SELECT symbol, expiry_month, lot_size FROM lots")
    conn.execute("DELETE FROM fno_stocks")
    conn.execute(
        """
        INSERT INTO fno_stocks (symbol, company_name, lot_size, sector, last_updated)
        SELECT l.symbol, l.company_name, l.lot_size, s.Industry, ?
        FROM lots l LEFT JOIN sectors s ON s.Symbol = l.symbol
        WHERE l.position = 0 AND l.symbol <> 'NIFTY'
        """,
        [updated],
    )
    conn.commit()


def load_ban_list(conn) -> date:
    """Load the current ban list, and return the trade date it is for."""
    lines = _required("content/fo/fo_secban.csv").decode("latin1").splitlines()
    match = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", lines[0]) if lines else None
    if not match:
        raise MarketDataError("The NSE ban list has no trade date")
    ban_date = datetime.strptime(match[1], "%d-%b-%Y").date()
    symbols = [
        parts[1].strip()
        for parts in (line.split(",") for line in lines[1:])
        if len(parts) > 1 and parts[0].strip().isdigit()
    ]
    conn.begin()
    conn.execute("DELETE FROM ban_list WHERE ban_date = ?", [ban_date])
    for symbol in symbols:
        conn.execute("INSERT INTO ban_list VALUES (?, ?)", [symbol, ban_date])
    conn.commit()
    return ban_date


def load_renames(conn) -> None:
    """Record symbol changes, so that a renamed stock keeps its history."""
    renames = pd.DataFrame(
        [
            (row[1].strip(), row[2].strip(), datetime.strptime(row[3].strip(), "%d-%b-%Y").date())
            for row in csv.reader(
                io.StringIO(_required("content/equities/symbolchange.csv").decode("latin1"))
            )
            if len(row) >= 4 and re.match(r"\d{2}-[A-Za-z]{3}-\d{4}$", row[3].strip())
        ],
        columns=["old", "new", "changed"],
    )
    conn.execute("CREATE OR REPLACE TEMP TABLE renames AS SELECT * FROM renames")
    # Follow chains of changes to today's symbol, for the F&O stocks only.
    conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE fno_raw AS
        WITH RECURSIVE names(symbol, raw_symbol, valid_before) AS (
            SELECT symbol, symbol, DATE '9999-12-31' FROM fno_stocks
            UNION
            SELECT n.symbol, r.old, r.changed
            FROM names n JOIN renames r ON r.new = n.raw_symbol AND r.changed < n.valid_before
        )
        SELECT n.symbol AS current_symbol, d.*
        FROM names n JOIN nse_daily_raw d ON d.symbol = n.raw_symbol AND d.date < n.valid_before
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY n.symbol, d.date ORDER BY n.valid_before DESC
        ) = 1
        """
    )


def adjustment_for(purposes: set[str], open_ratio: float) -> tuple[float, str] | None:
    """Return the price factor for a stock's corporate actions on one ex-date.

    A split or bonus is applied only if the opening price moved to match it. A demerger
    has no published ratio, so the opening price itself is used.
    """
    factor = 1.0
    reasons = []
    for purpose in sorted(purposes):
        if bonus := BONUS.search(purpose):
            new, held = int(bonus[1]), int(bonus[2])
            factor *= held / (held + new)
            reasons.append(purpose)
        elif split := SPLIT.search(purpose):
            factor *= float(split[2]) / float(split[1])
            reasons.append(purpose)
    if reasons:
        if abs(open_ratio / factor - 1) <= GAP_TOLERANCE:
            return factor, "; ".join(reasons)
        return None
    if any("DEMERGER" in p for p in purposes):
        return open_ratio, "DEMERGER (opening price ratio)"
    return None


def corporate_actions(day: date) -> dict[str, set[str]] | None:
    """Return the actions that go ex on this day, by symbol. None if there is no file."""
    content = download(f"archives/equities/bhavcopy/pr/PR{day:%d%m%y}.zip")
    if content is None:
        return None
    actions: dict[str, set[str]] = {}
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        name = next((n for n in archive.namelist() if n.lower().startswith("bc")), None)
        if name is None:
            return None
        for row in csv.DictReader(io.StringIO(archive.read(name).decode("latin1"))):
            # NSE has used both 16/06/2025 and 2026-06-16.
            if row["EX_DT"].strip() in (f"{day:%d/%m/%Y}", f"{day:%Y-%m-%d}"):
                actions.setdefault(row["SYMBOL"].strip(), set()).add(row["PURPOSE"].strip())
    return actions


def load_adjustments(conn) -> None:
    """Find the ex-dates behind large overnight falls, and record how to adjust for them."""
    gaps = conn.execute(
        """
        SELECT date, symbol, current_symbol, open / prev_close FROM fno_raw
        WHERE prev_close > 0 AND open / prev_close < ?
          AND (current_symbol, date) NOT IN (SELECT (symbol, ex_date) FROM price_adjustments)
          AND date NOT IN (SELECT date FROM nse_loaded WHERE kind = 'actions')
        ORDER BY date
        """,
        [GAP_RATIO],
    ).fetchall()
    days = sorted({gap[0] for gap in gaps})
    with ThreadPoolExecutor(DOWNLOAD_THREADS) as pool:
        actions = dict(zip(days, pool.map(corporate_actions, days)))

    conn.begin()
    for day, symbol, current_symbol, ratio in gaps:
        purposes = (actions[day] or {}).get(symbol, set()) | MISSING_ACTIONS.get((symbol, day), set())
        found = adjustment_for(purposes, ratio)
        if found is None and ratio < UNEXPLAINED_RATIO:
            logger.warning(
                "%s opened %.0f%% lower on %s with no split, bonus or demerger on file. "
                "Its earlier prices may be on a different scale.",
                symbol, (1 - ratio) * 100, day,
            )
        if found:
            conn.execute(
                "INSERT INTO price_adjustments VALUES (?, ?, ?, ?)",
                [current_symbol, day, *found],
            )
    for day in days:
        if actions[day] is not None:
            conn.execute("INSERT INTO nse_loaded VALUES ('actions', ?)", [day])
    conn.commit()


def rebuild_daily_ohlcv(conn) -> None:
    """Rebuild the table the agent reads: F&O stocks, adjusted, under today's symbols."""
    conn.execute(
        """
        CREATE OR REPLACE TABLE daily_ohlcv AS
        WITH factors AS (
            SELECT r.current_symbol, r.date, COALESCE(PRODUCT(a.factor), 1) AS f,
                   -- prev_close belongs to the day before, so it is adjusted on the ex-date too
                   COALESCE(PRODUCT(a.factor) FILTER (a.ex_date > r.date), 1) AS own
            FROM fno_raw r
            LEFT JOIN price_adjustments a
              ON a.symbol = r.current_symbol AND a.ex_date >= r.date
            GROUP BY ALL
        )
        SELECT r.current_symbol AS symbol, r.date, r.series,
               ROUND(r.open * own, 2) AS open, ROUND(r.high * own, 2) AS high,
               ROUND(r.low * own, 2) AS low, ROUND(r.close * own, 2) AS close,
               ROUND(r.prev_close * f, 2) AS prev_close,
               CAST(r.volume / own AS BIGINT) AS volume, r.value,
               ROUND(r.vwap * own, 2) AS vwap, r.trades,
               CAST(r.delivery_volume / own AS BIGINT) AS delivery_volume, r.delivery_pct
        FROM fno_raw r JOIN factors USING (current_symbol, date)
        ORDER BY symbol, date
        """
    )


def refresh(db_path: str, start: date = DEFAULT_START) -> dict:
    """Bring the database up to date. Raises MarketDataError if NSE data is unusable."""
    now = datetime.now(IST)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(db_path)
    try:
        tables = {name for (name,) in conn.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        if "daily_ohlcv" in tables and "nse_daily_raw" not in tables:
            raise MarketDataError(
                f"{db_path} holds price history that this command did not build, and it would "
                "be replaced. Set database.path to a new file."
            )
        for ddl in TABLES_DDL:
            conn.execute(ddl)
    finally:
        conn.close()
    initialize_database(db_path)

    conn = duckdb.connect(db_path)
    try:
        load_stock_list(conn, now)
        ban_date = load_ban_list(conn)
        load_daily_files(conn, start, now.date())
        load_renames(conn)
        load_adjustments(conn)
        rebuild_daily_ohlcv(conn)
        stocks, rows, first, last = conn.execute(
            "SELECT COUNT(DISTINCT symbol), COUNT(*), MIN(date), MAX(date) FROM daily_ohlcv"
        ).fetchone()
        return {
            "stocks": stocks, "rows": rows, "first": first, "last": last, "ban_date": ban_date,
        }
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or refresh the market database from NSE.")
    parser.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START)
    parser.add_argument("--db", help="database file (default: database.path in config.yaml)")
    args = parser.parse_args()
    db_path = args.db or load_config().database.path

    print(f"Updating {db_path} from NSE")
    try:
        result = refresh(db_path, args.start)
    except MarketDataError as e:
        print(f"FAILED: {e}\nRun the command again to continue.")
        return 1
    except duckdb.IOException as e:
        print(f"FAILED: cannot open the database. Is the agent running? {e}")
        return 1
    print(
        f"Done: {result['stocks']} F&O stocks, {result['rows']} daily rows, "
        f"{result['first']} to {result['last']}. Ban list for {result['ban_date']}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
