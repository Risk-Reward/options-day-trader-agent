"""Paytm Money's instrument list, with option symbols written the way the agent expects.

The risk checks read the stock, expiry and lot size out of symbols such as
RELIANCE24FEB263000CE, so every contract gets a symbol in that form here.
"""

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime

from odta.broker.paytm.api import download_security_master
from odta.broker.paytm.session import PaytmError, home
from odta.constants import IST

# Indices worth watching next to the stocks, by name without spaces
WATCHED_INDICES = {"NIFTY50", "NIFTY", "NIFTYBANK", "BANKNIFTY", "INDIAVIX"}

EXPIRY_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S",
                  "%d %b %Y", "%d-%b-%y")


@dataclass(frozen=True)
class Instrument:
    security_id: str
    kind: str  # EQUITY, INDEX or OPTION, as Paytm Money's price calls name them
    symbol: str  # RELIANCE-EQ, NIFTY 50, RELIANCE24FEB263000CE
    lot_size: int = 1
    underlying: str = ""
    expiry: date | None = None
    strike: float = 0.0
    option_type: str = ""

    @property
    def token(self) -> str:
        """Unique across kinds, which security_id is not."""
        return f"I{self.security_id}" if self.kind == "INDEX" else self.security_id

    @property
    def exchange(self) -> str:
        return "NFO" if self.kind == "OPTION" else "NSE"

    @property
    def preference(self) -> str:
        return f"NSE:{self.security_id}:{self.kind}"


def _parse_expiry(text: str) -> date:
    for fmt in EXPIRY_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    raise PaytmError(f"Unknown expiry date format in the instrument list: {text!r}")


def _option(row: dict) -> Instrument:
    name = row["name"].upper().split()
    last = {"CALL": "CE", "PUT": "PE"}.get(name[-1], name[-1])
    if last not in ("CE", "PE"):
        raise PaytmError(f"Cannot tell call from put in the instrument list: {row['name']!r}")
    underlying = name[0]
    expiry = _parse_expiry(row["expiry_date"])
    strike = float(row["strike_price"])
    strike_text = str(int(strike)) if strike.is_integer() else str(strike)
    return Instrument(
        security_id=row["security_id"],
        kind="OPTION",
        symbol=f"{underlying}{expiry.strftime('%d%b%y').upper()}{strike_text}{last}",
        lot_size=int(float(row["lot_size"])),
        underlying=underlying,
        expiry=expiry,
        strike=strike,
        option_type=last,
    )


class SecurityMaster:
    def __init__(self, text: str):
        self.by_symbol: dict[str, Instrument] = {}
        self.by_token: dict[str, Instrument] = {}
        self._options: dict[str, list[Instrument]] = {}
        try:
            self._read(text)
        except (KeyError, ValueError, IndexError, AttributeError, TypeError) as e:
            raise PaytmError(f"The instrument list is not in the expected form: {e!r}") from e
        if not self._options:
            raise PaytmError("The instrument list has no NSE stock options.")
        if not any(i.kind == "EQUITY" for i in self.watched()):
            raise PaytmError("The stock names on the options match no NSE share.")

    def _read(self, text: str) -> None:
        today = datetime.now(IST).date()
        reader = csv.DictReader(io.StringIO(text), skipinitialspace=True)
        for row in reader:
            if row["exchange"] != "NSE":
                continue
            kind = row["instrument_type"]
            if kind == "OPTSTK":
                option = _option(row)
                if option.expiry >= today:
                    self._add(option)
                    self._options.setdefault(option.underlying, []).append(option)
            elif kind == "ES" and (row.get("series") or "EQ") == "EQ":
                symbol = row["symbol"].upper().removesuffix("-EQ")
                self._add(
                    Instrument(row["security_id"], "EQUITY", f"{symbol}-EQ", underlying=symbol)
                )
            elif kind == "I":
                self._add(Instrument(row["security_id"], "INDEX", row["name"].upper()))

    def _add(self, instrument: Instrument) -> None:
        self.by_symbol[instrument.symbol] = instrument
        self.by_token[instrument.token] = instrument

    def find(self, symbol: str, token: str = "") -> Instrument:
        """Look up a symbol. A token that belongs to something else is an error: without
        this check, a position could be marked to another contract's price."""
        symbol = symbol.strip().upper()
        instrument = self.by_symbol.get(symbol) or self.by_symbol.get(f"{symbol}-EQ")
        if instrument is None:
            raise PaytmError(f"Unknown symbol {symbol}. Use search_scrip to find it.")
        if token and token != instrument.token:
            raise PaytmError(
                f"symboltoken for {instrument.symbol} is {instrument.token}, not {token}."
            )
        return instrument

    def options(self, underlying: str) -> list[Instrument]:
        return self._options.get(underlying.strip().upper(), [])

    def watched(self) -> list[Instrument]:
        """What to record candles for: the main indices, and every stock with options."""
        indices = [
            i for i in self.by_token.values()
            if i.kind == "INDEX" and i.symbol.replace(" ", "") in WATCHED_INDICES
        ]
        stocks = [self.by_symbol.get(f"{name}-EQ") for name in sorted(self._options)]
        return indices + [s for s in stocks if s]


def load_security_master() -> SecurityMaster:
    """Today's list, downloaded once a day."""
    path = home() / f"paytm_instruments_{datetime.now(IST).date().isoformat()}.csv"
    if path.exists():
        return SecurityMaster(path.read_text(encoding="utf-8"))
    text = download_security_master()
    master = SecurityMaster(text)  # keep only a list that can be read
    for old in home().glob("paytm_instruments_*.csv"):
        old.unlink(missing_ok=True)
    partial = path.with_suffix(".part")
    partial.write_text(text, encoding="utf-8", newline="")
    partial.replace(path)
    return master
