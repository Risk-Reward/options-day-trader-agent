"""INDmoney's instrument lists, with option symbols written the way the agent expects.

INDmoney documents the columns but shows no F&O row. So this does not trust one reading of
them: the ticker column must name security 2885 RELIANCE, and an option's expiry month must
match its trading symbol. A list that fails either check is refused.
"""

import csv
import io
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from odta.broker.indmoney.api import download_instruments
from odta.broker.indmoney.session import IndmoneyError
from odta.broker.paytm.instruments import Instrument, SecurityMaster, _parse_expiry
from odta.broker.paytm.session import PaytmError, home
from odta.constants import IST

logger = logging.getLogger("odta.indmoney")

SOURCES = ("equity", "fno", "index")
PREFIXES = {"EQUITY": "NSE", "OPTION": "NFO", "FUTURE": "NFO", "INDEX": "NIDX"}

_MONTH = "JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC"
# What follows the ticker: "26AUG25...", "-Aug2026-..." or " 25 AUG ...". Without this check,
# M&M would match the options of M&MFIN.
_AFTER_TICKER = re.compile(rf"[\s-]*(\d{{1,2}}[\s-]*)?({_MONTH})[\s-]*\d")


@dataclass(frozen=True)
class IndInstrument(Instrument):
    @property
    def token(self) -> str:
        """INDmoney's own code, such as NFO_51011. It is unique across segments."""
        return f"{PREFIXES[self.kind]}_{self.security_id}"


def _rows(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), skipinitialspace=True)
    return [row for row in reader if row["EXCH"] == "NSE"]


def _ticker(value: str) -> str:
    return value.strip().upper().removesuffix("-EQ")


def _split(symbol: str, tickers: set[str]) -> tuple[str, str] | None:
    """The ticker and the expiry month in an option's trading symbol."""
    symbol = symbol.strip().upper()
    for end in range(len(symbol) - 1, 0, -1):
        if symbol[:end] in tickers and (rest := _AFTER_TICKER.match(symbol[end:])):
            return symbol[:end], rest.group(2)
    return None


def _expiry(text: str) -> date:
    if "/" in text:  # month first, as INDmoney documents for its commodity list
        try:
            return datetime.strptime(text.split()[0], "%m/%d/%Y").date()
        except ValueError:
            raise IndmoneyError(f"Unknown expiry date format: {text!r}") from None
    return _parse_expiry(text)


class IndmoneyMaster(SecurityMaster):
    """Built from the three lists: {"equity": csv, "fno": csv, "index": csv}."""

    def futures(self, underlying: str) -> list[IndInstrument]:
        """For their open interest only: search and orders do not find them."""
        return self._futures.get(underlying, [])

    def _read(self, texts: dict[str, str]) -> None:
        shares = [r for r in _rows(texts["equity"]) if (r.get("SERIES") or "EQ") == "EQ"]
        tickers = self._read_shares(shares)
        contracts = _rows(texts["fno"])
        self._read_options(contracts, tickers)
        self._read_futures(contracts, tickers)
        # The index list's second column is headed SEGMENT but holds the name.
        for row in list(csv.reader(io.StringIO(texts["index"])))[1:]:
            if len(row) >= 3 and row[0].strip() == "NSE":
                self._add(IndInstrument(row[2].strip(), "INDEX", row[1].strip().upper()))

    def _read_shares(self, rows: list[dict]) -> set[str]:
        reliance = next((r for r in rows if r["SECURITY_ID"] == "2885"), {})
        for column in ("SYMBOL_NAME", "TRADING_SYMBOL"):
            if _ticker(reliance.get(column) or "") == "RELIANCE":
                break
        else:
            raise IndmoneyError(f"The share list does not name security 2885 RELIANCE: {reliance}")
        tickers = set()
        for row in rows:
            if ticker := _ticker(row[column] or ""):
                tickers.add(ticker)
                self._add(
                    IndInstrument(row["SECURITY_ID"], "EQUITY", f"{ticker}-EQ", underlying=ticker)
                )
        return tickers

    def _read_options(self, rows: list[dict], tickers: set[str]) -> None:
        today = datetime.now(IST).date()
        unknown = set()
        underlyings = {"OPTSTK": tickers, "OPTIDX": {"NIFTY"}}
        for row in rows:
            kind = row["INSTRUMENT_NAME"]
            if kind not in underlyings:
                continue
            # Weekly NIFTY options of one month share a trading symbol, such as
            # NIFTY-Jan2027-25100-CE. The expiry date tells them apart.
            split = _split(row["TRADING_SYMBOL"], underlyings[kind])
            if split is None and kind == "OPTIDX":
                continue  # another index
            if split is None:
                unknown.add(row["TRADING_SYMBOL"])
                continue
            underlying, month = split
            expiry = _expiry(row["EXPIRY_DATE"])
            if expiry.strftime("%b").upper() != month:
                if kind == "OPTIDX":  # must not stop the stock options from being read
                    unknown.add(row["TRADING_SYMBOL"])
                    continue
                raise IndmoneyError(
                    f"Expiry {row['EXPIRY_DATE']!r} does not match {row['TRADING_SYMBOL']!r}."
                )
            side = row["OPTION_TYPE"].strip().upper()
            if side not in ("CE", "PE"):
                raise IndmoneyError(f"Unknown option type {side!r} on {row['TRADING_SYMBOL']!r}.")
            if expiry < today:
                continue
            strike = float(row["STRIKE_PRICE"])
            strike_text = str(int(strike)) if strike.is_integer() else str(strike)
            option = IndInstrument(
                security_id=row["SECURITY_ID"],
                kind="OPTION",
                symbol=f"{underlying}{expiry.strftime('%d%b%y').upper()}{strike_text}{side}",
                lot_size=int(float(row["LOT_UNITS"])),
                underlying=underlying,
                expiry=expiry,
                strike=strike,
                option_type=side,
            )
            self._add(option)
            self._options.setdefault(underlying, []).append(option)
        if unknown:
            logger.warning(
                "%d options left out, no share or expiry matches them, such as %s",
                len(unknown), sorted(unknown)[:3],
            )

    def _read_futures(self, rows: list[dict], tickers: set[str]) -> None:
        """Nothing that trades needs these, so a row that cannot be read is left out."""
        self._futures: dict[str, list[IndInstrument]] = {}
        today, unread = datetime.now(IST).date(), []
        underlyings = {"FUTSTK": tickers, "FUTIDX": {"NIFTY"}}
        for row in rows:
            kind = row["INSTRUMENT_NAME"]
            if kind not in underlyings:
                continue
            try:
                split = _split(row["TRADING_SYMBOL"], underlyings[kind])
                if split is None and kind == "FUTIDX":
                    continue  # another index
                expiry = _expiry(row["EXPIRY_DATE"])
                if split is None or expiry.strftime("%b").upper() != split[1]:
                    raise ValueError("no share or expiry matches")
            except (PaytmError, ValueError):
                unread.append(row["TRADING_SYMBOL"])
                continue
            if expiry >= today:
                self._futures.setdefault(split[0], []).append(IndInstrument(
                    row["SECURITY_ID"], "FUTURE", f"{split[0]}{expiry:%d%b%y}FUT".upper(),
                    underlying=split[0], expiry=expiry,
                ))
        for contracts in self._futures.values():
            contracts.sort(key=lambda i: i.expiry)
        if unread:
            logger.warning("%d futures left out, such as %s", len(unread), unread[:3])


def load_master(token: str) -> IndmoneyMaster:
    """Today's lists, downloaded once a day."""
    day = datetime.now(IST).date().isoformat()
    paths = {s: home() / f"indmoney_instruments_{day}_{s}.csv" for s in SOURCES}
    if all(p.exists() for p in paths.values()):
        return IndmoneyMaster({s: p.read_text(encoding="utf-8") for s, p in paths.items()})
    texts = {s: download_instruments(s, token) for s in SOURCES}
    master = IndmoneyMaster(texts)  # keep only lists that can be read
    for old in home().glob("indmoney_instruments_*"):
        old.unlink(missing_ok=True)
    for source, path in paths.items():
        partial = path.with_suffix(".part")
        partial.write_text(texts[source], encoding="utf-8", newline="")
        partial.replace(path)
    return master
