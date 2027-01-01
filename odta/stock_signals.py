"""Live signals on the NIFTY 50 shares, next to the NIFTY ones. No model is involved.

    python -m odta.stock_signals

runs it on its own with INDmoney prices, and with --check once, as of 15:29 if the market has closed,
without writing any file. main.py runs it with `stock_signals: enabled: true`.
It never places an order, not even on paper: no rule has passed its test on shares.

Files, in ~/.odta/signals:
- stocks-latest.json: every share at the last check, and today's signals
- YYYY-MM-DD-stocks.jsonl: one line per entry or exit, only ever added to
"""

import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta

import pandas as pd
from dotenv import load_dotenv

from odta.broker.paytm.session import PaytmError, home
from odta.constants import IST, SATURDAY
from odta.risk.position_book import BrokerError
from odta.strategy import nifty_setups as rules
from odta.strategy import stock_setups as stocks

logger = logging.getLogger("odta")

HISTORY_DAYS = 30  # calendar days, for 12 complete sessions even with holidays and gaps
CANDLE_MINUTES = 5
DELAY_SECONDS = 15  # after a candle closes, so that the broker has it
LATE_MINUTES = 10  # with an older last candle, the share is not checked
DEFAULT_CAPITAL = 10_000


class StockSignals:
    """call(tool, **args) reaches the broker's tools, as PositionBook.call does.

    The shares are asked for one after the other. The broker allows five calls a second, and the
    stop-losses and the NIFTY signals must not wait behind fifty of these.
    """

    def __init__(self, call, capital: float = DEFAULT_CAPITAL, symbols=stocks.NIFTY_50):
        self._call = call
        self._capital = capital
        self._symbols = symbols
        self._day = None
        self._tokens: dict[str, str] = {}
        self._history: dict[str, pd.DataFrame] = {}
        self._recorded: set[str] = set()
        self.latest: dict = {}

    async def check(self, at: datetime | None = None) -> dict:
        """at looks back to an earlier time of today, and writes no file."""
        now = at or datetime.now(IST).replace(tzinfo=None)
        if self._day != now.date():
            self._day, self._history = now.date(), {}
            self._recorded = self._read_recorded()
        minute = now.hour * 60 + now.minute
        if now.weekday() >= SATURDAY or not rules.OPEN <= minute < rules.CLOSE:
            return self._publish(now, [], [], {}, "The market is closed")
        shares, signals, skipped = [], [], {}
        for symbol in self._symbols:
            try:
                found, levels = await self._check_share(symbol, now)
            except (BrokerError, PaytmError, ValueError) as e:
                skipped[symbol] = str(e)
                continue
            shares.append({"symbol": symbol} | levels)
            signals += [self._describe(symbol, trade, levels["price"]) for trade in found]
        if at is None:
            for signal in signals:
                self._record(signal, now)
        return self._publish(now, shares, signals, skipped, write=at is None)

    async def _check_share(self, symbol: str, now: datetime) -> tuple[list[dict], dict]:
        opened = now.replace(hour=9, minute=15, second=0, microsecond=0)
        if symbol not in self._history:
            start = opened - timedelta(days=HISTORY_DAYS)
            end = opened.replace(hour=15, minute=25) - timedelta(days=1)
            self._history[symbol] = stocks.usable_days(await self._candles(symbol, start, end))
        today = await self._candles(symbol, opened, now)
        closed = today.index + timedelta(minutes=CANDLE_MINUTES) <= now
        today = stocks.usable_days(today[closed])
        if today.empty:
            raise ValueError("today's candles are missing or have a gap")
        if now - today.index[-1] > timedelta(minutes=CANDLE_MINUTES + LATE_MINUTES):
            raise ValueError(f"the last candle is from {today.index[-1]:%H:%M}")
        return stocks.evaluate(pd.concat([self._history[symbol], today]), now.date())

    async def _candles(self, symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
        if symbol not in self._tokens:
            found = await self._call("search_scrip", exchange="NSE", searchscrip=f"{symbol}-EQ")
            row = next((r for r in found["data"] if r["tradingsymbol"] == f"{symbol}-EQ"), None)
            if row is None:
                raise BrokerError("the broker does not list this share")
            self._tokens[symbol] = row["symboltoken"]
        result = await self._call(
            "get_candle_data", exchange="NSE", symboltoken=self._tokens[symbol],
            interval="FIVE_MINUTE", fromdate=start.strftime("%Y-%m-%d %H:%M"),
            todate=end.strftime("%Y-%m-%d %H:%M"),
        )
        unusable = {result.get("forming_candle"), *result.get("incomplete_candles", [])}
        rows = [r for r in result["data"] if r[0] not in unusable]
        frame = pd.DataFrame(
            [r[1:5] for r in rows], columns=stocks.PRICES, dtype=float,
            index=pd.DatetimeIndex([pd.Timestamp(r[0]).tz_localize(None) for r in rows]),
        )
        return frame[~frame.index.duplicated(keep="last")].sort_index()

    def _describe(self, symbol: str, trade: dict, price: float) -> dict:
        evidence = stocks.EVIDENCE[trade["setup"]]
        sign = 1 if trade["side"] == "BUY" else -1
        quantity = int(self._capital // trade["entry"])
        last = trade["exit"] or price
        # The cost already holds the slippage
        result = (
            quantity * sign * (last - trade["entry"])
            - stocks.intraday_cost(quantity * trade["entry"])
        ) if quantity else None
        return {
            "id": f"{self._day}-{symbol}-{trade['setup']}-{trade['side']}",
            "symbol": symbol,
            "rule": evidence.name,
            "side": trade["side"],
            "time": rules.clock(trade["minute"]),
            "entry": round(trade["entry"], 2),
            "stop": round(trade["stop"], 2),
            "target": round(trade["target"], 2) if trade["target"] else None,
            "exit_time": rules.clock(trade["exit_minute"]) if trade["exit_minute"] else None,
            "exit": round(trade["exit"], 2) if trade["exit"] else None,
            "exit_reason": trade["exit_reason"],
            "quantity": quantity,
            "result_after_costs": None if result is None else round(result),
            "confidence": evidence.won,
            "average_after_costs": evidence.average,
            "tested_trades": evidence.trades,
            "action": "ENTER" if evidence.takeable and quantity else "SKIP",
        }

    # --- files ---

    def _path(self):
        return _folder() / f"{self._day}-stocks.jsonl"

    def _read_recorded(self) -> set[str]:
        found = set()
        if self._path().exists():
            for line in self._path().read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                    found.add(f"{event['event']} {event['id']}")
                except (ValueError, KeyError, TypeError):
                    logger.warning("Skipped an unreadable line in %s", self._path())
        return found

    def _record(self, signal: dict, now: datetime) -> None:
        for event in ("SIGNAL", "EXIT") if signal["exit_reason"] else ("SIGNAL",):
            key = f"{event} {signal['id']}"
            if key in self._recorded:
                continue
            self._recorded.add(key)
            line = {"event": event, "seen_at": now.isoformat(timespec="seconds")} | signal
            with open(self._path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")

    def _publish(self, now, shares, signals, skipped, problem=None, write=True) -> dict:
        entries = [s for s in signals if s["action"] == "ENTER" and not s["exit_reason"]]
        names = ", ".join(f"{s['side']} {s['symbol']}" for s in entries)
        best = max(stocks.EVIDENCE.values(), key=lambda e: e.won)
        self.latest = {
            "checked_at": now.isoformat(timespec="seconds"),
            "conclusion": problem or (
                f"ENTER: {names}" if entries else
                f"NO TRADE: no rule wins more than {stocks.LIMIT}% after costs with a profit. "
                f"The best is {best.name} with {best.won:g}%"
            ),
            "signals": signals,
            "shares": shares,
            "not_checked": skipped,
            "capital": self._capital,
            "signals_only": True,
        }
        if not write:
            return self.latest
        path = _folder() / "stocks-latest.json"
        partial = path.with_suffix(".part")
        partial.write_text(json.dumps(self.latest, indent=1), encoding="utf-8")
        partial.replace(path)
        return self.latest

    # --- running ---

    async def run(self, ready=lambda: True) -> None:
        """Check after every five-minute candle, until cancelled."""
        while True:
            try:
                if ready():
                    await self.check()
            except Exception:
                logger.exception("Stock signal check failed, trying again")
            await asyncio.sleep(_seconds_to_next_candle(datetime.now(IST)))


def _seconds_to_next_candle(now: datetime) -> float:
    length = CANDLE_MINUTES * 60
    passed = (now.minute * 60 + now.second + now.microsecond / 1e6 - DELAY_SECONDS) % length
    return length - passed


def table(latest: dict) -> str:
    """Today's signals and the conclusion, as text."""
    lines = [f"Stocks at {latest['checked_at'][11:16]}"]
    if latest["signals"]:
        lines.append(f"{'Time':6}{'Share':12}{'Rule':7}{'Side':7}{'Entry':>10}{'Stop':>10}"
                     f"{'Exit':>10}{'Rs':>7}  Confidence")
    for s in latest["signals"]:
        rupees = "-" if s["result_after_costs"] is None else f"{s['result_after_costs']:+,}"
        out = f"{s['exit']:,.2f}" if s["exit"] else "open"
        lines.append(f"{s['time']:6}{s['symbol']:12}{s['rule']:7}{s['side']:7}{s['entry']:>10,.2f}"
                     f"{s['stop']:>10,.2f}{out:>10}{rupees:>7}  {s['confidence']:g}% {s['action']}")
    if latest["not_checked"]:
        lines.append("Not checked: " + "; ".join(
            f"{symbol} ({why})" for symbol, why in latest["not_checked"].items()))
    return "\n".join([*lines, f"Conclusion: {latest['conclusion']}"])


def _folder():
    folder = home() / "signals"
    folder.mkdir(exist_ok=True)
    return folder


async def _run_alone(once: bool) -> None:
    from odta.broker.indmoney.server import IndmoneyBroker

    broker = IndmoneyBroker()

    async def call(tool: str, **a) -> dict:
        if tool == "get_candle_data":
            return await broker.candles(a["symboltoken"], a["interval"], a["fromdate"], a["todate"])
        return {"data": await broker.search(a["exchange"], a["searchscrip"])}

    signals = StockSignals(call)
    try:
        await broker.connect()
        print("Reading 50 shares. The first check takes a few minutes.")
        if once:
            now = datetime.now(IST).replace(tzinfo=None)
            latest = await signals.check(min(now, now.replace(hour=15, minute=29, second=0)))
            print("\n" + table(latest))
            print(f"Checked {len(latest['shares'])} of {len(stocks.NIFTY_50)} shares")
            return
        while True:
            print("\n" + table(await signals.check()))
            await asyncio.sleep(_seconds_to_next_candle(datetime.now(IST)))
    finally:
        await broker.close()


def main() -> int:
    load_dotenv()
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(_run_alone("--check" in sys.argv[1:]))
    except PaytmError as e:
        print(e)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
