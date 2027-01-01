"""Live NIFTY signals: enter, stay out or exit, with every level. No model is involved.

    python -m odta.nifty_signals
    python -m odta.nifty_signals --top7    (one reading of the 7 heaviest stocks)

runs it on its own with INDmoney prices. With `universe: nifty`, main.py runs it next to the
agent. It never places an order. Signals are for paper trading: no setup has passed its test.

Files, in ~/.odta/signals:
- latest.json: the state at the last check
- YYYY-MM-DD.jsonl: one line per entry or exit, only ever added to
- YYYY-MM-DD-oi.jsonl: the option chain's reading every 5 minutes
- heavyweights.json, YYYY-MM-DD-heavyweights.jsonl: the 7 heaviest stocks every 5 minutes
- YYYY-MM-DD-market.json, signal-log.csv and market-log.csv: see odta/signal_log.py
"""

import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta

import pandas as pd
from dotenv import load_dotenv

from odta import signal_log
from odta.broker.paytm.session import PaytmError, home
from odta.constants import DEFAULT_MAX_DAILY_LOSS, DEFAULT_MAX_OPEN_POSITIONS, IST, SATURDAY
from odta.monitor import confidence
from odta.risk.position_book import BrokerError
from odta.strategy import heavyweights, option_chain
from odta.strategy import nifty_setups as rules
from odta.strategy import nifty_team as team
from odta.tools.company_news import get_company_news
from odta.tools.live_market import get_live_market

logger = logging.getLogger("odta")

CHECK_SECONDS = 20
HISTORY_DAYS = 25  # calendar days, for the setups: 11 daily closes
LEVEL_DAYS = 95  # calendar days, for the 3-month levels
CANDLE_DAYS = 30  # the longest period to ask the broker for at once
FRESH_MINUTES = 3  # an older trigger was missed, for example because the PC was off
ENTRY_MINUTES = 5  # how long an entry stays valid
LATE_MINUTES = 3
OI_MINUTES = 5  # between two lines of the open interest file
HEAVY_SECONDS = 300  # between two readings of the 7 heaviest stocks
NEWS_EVERY = 3  # of those readings: their company filings
MARKET_SECONDS = 300  # between two readings of India VIX and the day's prices from NSE
PREMIUM_SHARE = 0.01  # indicator_stack buys the option priced nearest to 1% of the index
PREMIUM_TOLERANCE = 0.3
EXIT_RULES = {
    rules.FADE: "Exit at 15:00",
    rules.BREAKOUT: "Exit when the premium closes at or below its 09:45 to 10:15 low, or at 15:00",
    rules.STACK: "Exit when a 5-minute candle closes on the other side of supertrend, or at 15:00",
    rules.PIVOT: "Exit when the index reaches the stop or the target, or at 15:00",
    team.PAIR: "Exit when the index reaches the stop or the target, or at 15:00",
}


class NiftySignals:
    """The coordinator of the agents in odta/strategy/nifty_team.py.

    call(tool, **args) reaches the broker's tools, as PositionBook.call does.

    With book, paper positions are sold when their signal is over, without waiting for the
    trader's next turn or for a model.
    """

    def __init__(
        self, call, max_loss: float = DEFAULT_MAX_DAILY_LOSS, book=None,
        max_open: int = DEFAULT_MAX_OPEN_POSITIONS,
    ):
        self._call = call
        self._max_loss = max_loss
        self._book = book
        self._max_open = max_open
        self._agents: dict = {}  # what each agent said at the last check
        self._lock = asyncio.Lock()
        self._day = None
        self._history: pd.DataFrame | None = None
        self._windows: dict = {}  # levels of the last 5 days and 1 to 3 months
        self._token = ""
        self._signals: list[dict] = []
        self._oi_readings: list[dict] = []  # today's, every 5 minutes
        self._live: dict = {}  # NSE's last values: India VIX, the day's prices, stocks up and down
        self._heavy: dict = {}  # the last reading of the 7 heaviest stocks
        self._filings: dict = {}
        self.latest: dict = {}

    # --- what the agent and the risk checks use ---

    def entries(self) -> list[dict]:
        """The signals that allow a buy now."""
        now = datetime.now(IST).replace(tzinfo=None)
        return [s for s in self._open() if now <= datetime.fromisoformat(s["valid_until"])]

    def _open(self) -> list[dict]:
        return [s for s in self._signals if "exit_reason" not in s and s.get("tradable", True)]

    def _skipped(self) -> str:
        """The running signals that are not bought because of their confidence."""
        return ", ".join(
            f"{s['setup']} {s['option_symbol']} ({confidence.of(s['setup']).percent})"
            for s in self._signals
            if "exit_reason" not in s and not s.get("tradable", True) and s["setup"] != team.PAIR
        )

    async def get_nifty_signal(self) -> dict:
        """Get the current NIFTY signal, calculated by fixed rules: ENTER, HOLD or NO_TRADE.

        open_signals has the option to buy, its stop-loss, target and exit rule. A signal below
        the confidence limit is only named in reason, and is not to be bought. closed_today
        says which signals are over. The system sells those options by itself.
        """
        try:
            await self.check()
        except (BrokerError, PaytmError) as e:
            return {"action": "NO_TRADE", "reason": f"No prices: {e}", "open_signals": [],
                    "closed_today": [s for s in self._signals if "exit_reason" in s]}
        return self.latest | {"closed_today": [s for s in self._signals if "exit_reason" in s]}

    # --- one check ---

    async def check(self) -> dict:
        async with self._lock:
            now = datetime.now(IST).replace(tzinfo=None)
            if self._day != now.date():
                self._start_day(now)
            minute = now.hour * 60 + now.minute
            if now.weekday() >= SATURDAY or not rules.OPEN <= minute < rules.CLOSE:
                return self._publish(now, "NO_TRADE", "The market is closed")
            if self._history is None:
                await self._load_history(now)
            return await self._check_market(now, minute)

    def _start_day(self, now: datetime) -> None:
        self._day, self._history, self._signals, self._agents = now.date(), None, [], {}
        self._live, self._heavy, self._filings = {}, {}, {}
        self._oi_readings = _json_lines(_folder() / f"{self._day}-oi.jsonl")
        path = _folder() / f"{now.date()}.jsonl"
        if not path.exists():
            return
        by_id = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
                by_id[event["id"]] = by_id.get(event["id"], {}) | event
            except (ValueError, KeyError, TypeError):
                logger.warning("Skipped an unreadable line in %s", path)
        self._signals = list(by_id.values())

    async def _load_history(self, now: datetime) -> None:
        found = await self._call("search_scrip", exchange="NSE", searchscrip="NIFTY 50")
        index = next((r for r in found["data"] if r["tradingsymbol"] == "NIFTY 50"), None)
        if index is None:
            raise BrokerError("The broker does not list NIFTY 50")
        self._token = index["symboltoken"]
        end = now.replace(hour=15, minute=30) - timedelta(days=1)
        recent = now.replace(hour=9, minute=15) - timedelta(days=HISTORY_DAYS)
        found = await self._candles("NSE", self._token, recent, end)
        bars = rules.full_sessions(rules.session_bars(found))
        if bars.empty:
            raise BrokerError("No NIFTY 50 candles for the previous days")
        with_close = found[found.index.normalize().isin(bars.index.normalize())]
        self._windows = rules.window_levels(await self._older_and(with_close, recent, now))
        self._history = bars

    async def _older_and(self, bars, start: datetime, now: datetime) -> pd.DataFrame:
        """bars, with the candles before them for the levels. The setups work without these."""
        parts, first = [bars], now - timedelta(days=LEVEL_DAYS)
        while start > first:
            begin = max(first, start - timedelta(days=CANDLE_DAYS)).replace(hour=9, minute=15)
            try:
                part = await self._candles("NSE", self._token, begin, start)
            except (BrokerError, PaytmError) as e:
                logger.warning("No older NIFTY candles, so some levels are missing: %s", e)
                break
            if part.empty:
                break
            parts.insert(0, part)
            start = begin
        return pd.concat(parts)

    async def _candles(self, exchange: str, token: str, start: datetime, end: datetime):
        result = await self._call(
            "get_candle_data", exchange=exchange, symboltoken=token, interval="ONE_MINUTE",
            fromdate=start.strftime("%Y-%m-%d %H:%M"), todate=end.strftime("%Y-%m-%d %H:%M"),
        )
        unusable = {result.get("forming_candle"), *result.get("incomplete_candles", [])}
        return rules.minute_bars([r for r in result["data"] if r[0] not in unusable])

    async def _check_market(self, now: datetime, minute: int) -> dict:
        opened = now.replace(hour=9, minute=15, second=0, microsecond=0)
        today = await self._candles("NSE", self._token, opened, now)
        today = rules.session_bars(today[today.index <= now])
        history = self._history
        last_day = history[history.index.date == history.index[-1].date()]
        levels = {
            "previous_high": float(last_day["high"].max()),
            "previous_low": float(last_day["low"].min()),
        }
        known = opened + timedelta(minutes=len(today))
        usable = bool(len(today)) and today.index[-1] == known
        if usable:
            spot = float(today["close"].iloc[-1])
            support, resistance = rules.support_and_resistance(
                today, spot, levels["previous_high"], levels["previous_low"]
            )
            levels |= {"spot": spot, "support": support, "resistance": resistance}
        levels |= self._windows
        usable = usable and now - today.index[-1] <= timedelta(minutes=LATE_MINUTES)

        await self._close_signals(now, minute, today if usable else None, levels)
        if minute >= rules.EXIT or not usable:
            await self._chain_alone(now, levels)
        if minute >= rules.EXIT:
            return self._publish(now, "NO_TRADE", "Past 15:00, no trades until tomorrow", levels)
        if not usable:
            reason = "Waiting for the first candles" if minute < rules.OPEN + LATE_MINUTES else (
                "NIFTY candles are late or incomplete, so no setup can be checked"
            )
            return self._publish(now, "NO_TRADE", reason, levels)

        chain = await self._chain()
        self._agents = {
            "levels": team.levels(self._windows, levels["spot"]),
            "market_state": team.market_state(self._history, today),
            "option_chain": self._read_chain(now, chain, levels["spot"]),
        }
        triggers, setups = await self._evaluate(minute, today, levels, chain)
        for trigger in triggers:
            setups[trigger.setup] += await self._open_signal(now, minute, trigger, chain, levels)
        await self._watch_pair(now, minute, today, chain, levels)
        self._agents["risk"] = self._risk()
        still_open = self._open()
        fresh = self.entries()
        if fresh:
            action, reason = "ENTER", "; ".join(f"{s['setup']}: buy {s['option_symbol']}" for s in fresh)
        elif still_open:
            action, reason = "HOLD", "No new entry. Hold until the exit rule or the stop-loss"
        elif skipped := self._skipped():
            action, reason = "NO_TRADE", (
                f"Shown only: {skipped}. A trade needs {confidence.LIMIT}% or more and a profit in the test"
            )
        else:
            action, reason = "NO_TRADE", "No setup gives a signal now"
        return self._publish(now, action, reason, levels, setups, chain["expiry"])

    async def _chain(self) -> dict:
        found = await self._call("get_option_chain", underlying="NIFTY", expiry="", strikes=10)
        return found["data"]

    async def _chain_alone(self, now: datetime, levels: dict) -> None:
        """Keep the chain check live when no entry is possible: after 15:00, or with late candles."""
        try:
            chain = await self._chain()
        except (BrokerError, PaytmError) as e:
            logger.warning("No option chain: %s", e)
            return
        spot = chain.get("spot") or levels.get("spot")
        if spot:
            self._agents["option_chain"] = self._read_chain(now, chain, spot)

    def _read_chain(self, now: datetime, chain: dict, spot: float) -> dict:
        found = {"time": f"{now:%H:%M:%S}"} | option_chain.view(
            chain["contracts"], spot, chain.get("all_strikes")
        )
        if found["reading"] is None:
            return found
        line = {"time": f"{now:%H:%M}", "expiry": chain["expiry"], "spot": spot, **found["reading"],
                "open_interest": found["open_interest"], "all_strikes": found["all_strikes"]}
        last = self._oi_readings[-1]["time"] if self._oi_readings else "00:00"
        if f"{now - timedelta(minutes=OI_MINUTES):%H:%M}" >= last:
            self._oi_readings.append(line)
            try:
                with open(_folder() / f"{self._day}-oi.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(line) + "\n")
            except OSError as e:  # information only, so it must not stop the signals
                logger.warning("Could not save the open interest: %s", e)
            print(f"{line['time']}  OPTION CHAIN  {found['summary']}")
        moved = option_chain.shift(self._oi_readings[0], line)
        return found | {"shift": moved, "summary": f"{found['summary']}. {moved['summary']}"}

    async def _evaluate(self, minute, today, levels, chain) -> tuple[list, dict]:
        expiry_day = chain["expiry"] == self._day.isoformat()
        setups, triggers = {}, []
        fade, setups[rules.FADE] = rules.fade(self._history, today, expiry_day)
        pivot, setups[rules.PIVOT] = rules.sneaky_pivot(
            today, levels["previous_high"], levels["previous_low"], minute
        )
        stack, setups[rules.STACK] = rules.indicator_stack(
            pd.concat([self._history, today]), self._day
        )
        options = {}
        if expiry_day and rules.RANGE_END <= minute:
            options = await self._range_options(today, chain)
        breakout, setups[rules.BREAKOUT] = rules.premium_breakout(
            today, options, expiry_day, minute
        )
        triggers = [t for t in (fade, pivot, *stack, *breakout) if t]
        return triggers, setups

    async def _range_options(self, today, chain) -> dict:
        """Today's candles of the two options that were at the money at 09:45."""
        at = today["close"][rules.minute_of(today.index) == rules.RANGE_START]
        if at.empty:
            return {}
        strike, result = rules.at_the_money(float(at.iloc[0])), {}
        for side in ("CE", "PE"):
            contract = await self._contract(chain["expiry"], strike, side)
            start = today.index[0] - timedelta(minutes=1)
            result[side] = await self._candles(
                "NFO", contract["symboltoken"], start, today.index[-1]
            )
        return result

    async def _contract(self, expiry: str, strike: float, side: str) -> dict:
        day = datetime.fromisoformat(expiry).strftime("%d%b%y").upper()
        symbol = f"NIFTY{day}{strike:g}{side}"
        found = await self._call("search_scrip", exchange="NFO", searchscrip=symbol)
        contract = next((c for c in found["data"] if c["tradingsymbol"] == symbol), None)
        if contract is None:
            raise BrokerError(f"The broker does not list {symbol}")
        return contract

    async def _price(self, option_symbol: str, token: str) -> float:
        quote = await self._call(
            "get_ltp_data", exchange="NFO", tradingsymbol=option_symbol, symboltoken=token
        )
        return float(quote["data"]["ltp"])

    # --- signals ---

    async def _open_signal(self, now, minute, trigger, chain, levels) -> str:
        """Announce a new trigger once. Returns what to add to the setup's state."""
        signal_id = f"{self._day}-{trigger.setup}-{trigger.side}"
        if any(s["id"] == signal_id for s in self._signals):
            return ""
        if minute - trigger.minute > FRESH_MINUTES:
            return " (seen too late, not an entry)"
        if trigger.strike is None:
            wanted = PREMIUM_SHARE * levels["spot"]
            priced = [
                c for c in chain["contracts"] if c["option_type"] == trigger.side and c["ltp"]
            ]
            contract = min(priced, key=lambda c: abs(c["ltp"] - wanted), default=None)
            if contract is None or abs(contract["ltp"] - wanted) > PREMIUM_TOLERANCE * wanted:
                return f" (no option is priced near {wanted:.0f})"
        else:
            contract = await self._contract(chain["expiry"], trigger.strike, trigger.side)
        entry = await self._price(contract["tradingsymbol"], contract["symboltoken"])
        risk, problem = self._risk(), team.contract_problem(contract, entry, self._day)
        if problem or not risk["allowed"]:
            return f" (risk agent: {problem or risk['summary']})"
        quantity = contract["lot_size"]
        # The tests also sold at the daily limit. The stop is nearer if part of that is used.
        stop = max(entry - risk["loss_budget"] / quantity, trigger.premium_stop or 0, rules.TICK)
        if stop >= entry:
            return " (the premium is already at its stop)"
        self._announce(now, trigger, contract, chain, levels, signal_id, entry, {
            "stop_premium": round(stop, 2),
            "loss_at_stop": round((entry - stop) * quantity),
            # The owner's rule. A signal below it is recorded to its exit, and never bought
            "tradable": confidence.of(trigger.setup).takeable,
            "evidence": rules.EVIDENCE[trigger.setup],
        })
        return ""

    def _announce(
        self, now, trigger, contract, chain, levels, signal_id, entry, details
    ) -> None:
        signal = {
            "id": signal_id,
            "event": "ENTER",
            "time": now.isoformat(timespec="seconds"),
            "valid_until": (now + timedelta(minutes=ENTRY_MINUTES)).isoformat(timespec="seconds"),
            "setup": trigger.setup,
            "side": trigger.side,
            "trigger_time": rules.clock(trigger.minute),
            "option_symbol": contract["tradingsymbol"],
            "symboltoken": contract["symboltoken"],
            "quantity": contract["lot_size"],
            "entry_premium": entry,
            "expiry": chain["expiry"],
            "index_stop": trigger.index_stop,
            "index_target": trigger.index_target,
            "exit_rule": EXIT_RULES[trigger.setup],
            # How the chain stood at the entry. Recorded to be measured, it blocks nothing.
            "chain_check": self._agents["option_chain"][trigger.side],
            "chain": self._agents["option_chain"]["reading"],
            "confidence": confidence.of(trigger.setup).won,
            "market": signal_log.snapshot(levels | {"agents": self._agents}, self._live),
            **levels,
            "paper_only": True,
            **details,
        }
        self._signals.append(signal)
        self._record(signal)

    async def _watch_pair(self, now, minute, today, chain, levels) -> None:
        """The entry and exit pair. It lost money in tests, so it is shown and never bought."""
        moves = team.fake_moves(pd.concat([self._history, today]), self._day, self._windows)
        last = moves[-1] if moves else None
        below, above = self._agents["levels"]["support"], self._agents["levels"]["resistance"]
        self._agents["fake_move"] = {
            "side": last.side if last else None,
            "level": last.level if last else None,
            "extreme": last.extreme if last else None,
            "time": rules.clock(last.minute) if last else None,
            "summary": (
                f"{rules.clock(last.minute)}: price passed {last.level:,.2f} and came back"
                if last else "No dip or spike past a 5-day or monthly level today"
            ),
        }
        state, reason = "WAITING", "Needs a small dip or spike past a level, and a close back"
        running = self._running_pair()
        if not running and last and minute - last.minute <= FRESH_MINUTES:
            signal_id = f"{self._day}-{team.PAIR}-{rules.clock(last.minute)}"
            if all(s["id"] != signal_id for s in self._signals):
                reason = await self._open_pair(now, last, today, chain, levels, signal_id)
                state, running = "CANCELLED", self._running_pair()
        if running:
            state = "OPEN"
            reason = (
                f"{running['option_symbol']} from {running['entry_premium']:,.2f}, index stop "
                f"{running['index_stop']:,.2f}, target {running['index_target']:,.2f}, out by 15:00"
            )
        elif minute > rules.LAST_ENTRY:
            state, reason = "CANCELLED", "No new pair after 14:45"
        self._agents["entry_exit_pair"] = {
            "state": state, "pair": running, "watch": {"support": below, "resistance": above},
            "tradable": False, "evidence": team.PAIR_EVIDENCE, "summary": reason,
        }

    def _running_pair(self) -> dict | None:
        return next(
            (s for s in self._signals if s["setup"] == team.PAIR and "exit_reason" not in s), None
        )

    async def _open_pair(self, now, move, today, chain, levels, signal_id) -> str:
        """Returns why there is no pair, or an empty text if there is one now."""
        trigger, reason = team.pair(
            move, today, self._day, self._windows, levels["previous_high"], levels["previous_low"]
        )
        if trigger is None:
            return f"No pair: {reason}"
        contract = await self._contract(chain["expiry"], trigger.strike, trigger.side)
        entry = await self._price(contract["tradingsymbol"], contract["symboltoken"])
        row = next(
            (c for c in chain["contracts"] if c["tradingsymbol"] == contract["tradingsymbol"]), {}
        )
        bid, ask = row.get("bid"), row.get("ask")
        premium = team.pair_in_premium(
            trigger, levels["spot"], entry, contract["lot_size"], row.get("delta"),
            ask - bid if bid and ask else 1.0,
        )
        if not premium.pop("covers_cost"):
            return "No pair: the expected gain is less than twice the cost"
        planned = premium.pop("planned_loss")
        if planned > self._risk()["loss_budget"]:
            return f"No pair: the planned loss of Rs {planned:,} is more than the loss budget"
        self._announce(now, trigger, contract, chain, levels, signal_id, entry, premium | {
            "loss_at_stop": planned,
            "premiums_estimated": True,
            "tradable": False,
            "evidence": team.PAIR_EVIDENCE,
        })
        return ""

    def _risk(self) -> dict:
        """Counts every tradable signal as if 1 lot was bought, also without the agent."""
        pnl = at_risk = 0.0
        for s in self._signals:
            if not s.get("tradable", True):
                continue
            over = "exit_reason" in s
            price = s.get("exit_premium") if over else s.get("last_premium", s["entry_premium"])
            price = s["stop_premium"] if price is None else price
            pnl += (price - s["entry_premium"]) * s["quantity"]
            if not over:
                at_risk += max(price - s["stop_premium"], 0) * s["quantity"]
        return team.risk(self._max_loss, pnl, at_risk, len(self._open()), self._max_open)

    async def _close_signals(self, now, minute, today, levels) -> None:
        for signal in self._signals:
            if "exit_reason" in signal:
                continue
            try:
                price = await self._price(signal["option_symbol"], signal["symboltoken"])
            except (BrokerError, PaytmError) as e:
                logger.warning("No price for %s: %s", signal["option_symbol"], e)
                price = None
            if price is not None:
                signal["last_premium"] = price
            reason = self._exit_reason(signal, minute, today, price)
            if reason:
                signal |= levels | {
                    "event": "EXIT",
                    "time": now.isoformat(timespec="seconds"),
                    "exit_premium": price,
                    "exit_reason": reason,
                }
                self._record(signal)
        if self._book:
            await self._sell_finished()

    async def _sell_finished(self) -> None:
        """Repeated at every check, so that a sale that found no price is tried again."""
        running = {s["option_symbol"] for s in self._open()}
        over = {
            s["option_symbol"] for s in self._signals
            if "exit_reason" in s and s.get("tradable", True)
        } - running
        for position in await self._book.open_positions():
            if position.option_symbol.upper() in over:
                await self._book.exit_on_signal(position)

    def _exit_reason(self, signal, minute, today, price) -> str | None:
        if minute >= rules.EXIT:
            return "15:00"
        # A pair's premiums are estimates. As in its test, it ends at the index levels.
        if (
            signal["setup"] != team.PAIR
            and price is not None and price <= signal["stop_premium"]
        ):
            return "stop-loss"
        if today is None:
            return None
        entered = pd.Timestamp(signal["trigger_time"]).time()
        since = today[today.index.time > entered]
        call = signal["side"] == "CE"
        if signal["index_stop"] is not None and len(since):
            if (
                since["low"].min() <= signal["index_stop"] if call
                else since["high"].max() >= signal["index_stop"]
            ):
                return "index stop"
            if (
                since["high"].max() >= signal["index_target"] if call
                else since["low"].min() <= signal["index_target"]
            ):
                return "target"
        against = -1 if call else 1
        if signal["setup"] == rules.STACK and against == rules.supertrend_now(
            pd.concat([self._history, today])
        ):
            return "supertrend turned"
        return None

    # --- files ---

    def _record(self, signal: dict) -> None:
        with open(_folder() / f"{self._day}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(signal) + "\n")
        self._update_log()
        level = signal.get("exit_premium") if signal["event"] == "EXIT" else signal["entry_premium"]
        text = f"{signal['event']} {signal['option_symbol']} at {level}, {signal['setup']}"
        if signal["event"] == "ENTER":
            text += f", option chain: {signal['chain_check']}"
        if not signal.get("tradable", True):
            text += f" (shown only, not bought: {confidence.of(signal['setup']).percent})"
        logger.info("PAPER SIGNAL. %s", text)
        print(f"\n*** PAPER SIGNAL *** {text}\n")

    def _publish(self, now, action, reason, levels=None, setups=None, expiry=None) -> dict:
        self.latest = {
            "checked_at": now.isoformat(timespec="seconds"),
            "underlying": "NIFTY",
            "expiry": expiry,
            "action": action,
            "reason": reason,
            "spot": None,
            "support": None,
            "resistance": None,
            "previous_high": None,
            "previous_low": None,
            **self._windows,
            **(levels or {}),
            "setups": setups or {},
            "agents": self._agents | ({"heavyweights": self._heavy} if self._heavy else {}),
            "open_signals": self._open(),
            "paper_only": True,
            "note": "No NIFTY setup has made reliable money after costs in tests.",
        }
        path = _folder() / "latest.json"
        partial = path.with_suffix(".part")
        partial.write_text(json.dumps(self.latest, indent=1), encoding="utf-8")
        partial.replace(path)
        return self.latest

    def _update_log(self) -> None:
        """The log is information only, so a failure must not stop the signals."""
        try:
            signal_log.write(_folder())
        except Exception as e:  # noqa: BLE001  for example a table open in Excel. Tried again later
            logger.warning("Could not update the signal log: %s", e)

    async def update_market(self) -> None:
        """Save the market of the day for the log."""
        now = datetime.now(IST).replace(tzinfo=None)
        minute = now.hour * 60 + now.minute
        # A little past the close, to get the day's last prices
        if now.weekday() >= SATURDAY or not rules.OPEN <= minute < rules.CLOSE + LATE_MINUTES:
            return
        live = await get_live_market()
        if self._day != now.date():
            return  # no check yet today
        if live["status"] == "success":
            self._live = live
        latest = self.latest if self.latest.get("checked_at", "")[:10] == str(self._day) else {}
        market = signal_log.snapshot(latest, self._live)
        if market:
            signal_log.save_day(_folder(), str(self._day), market)
        self._update_log()

    async def _watch_market(self) -> None:
        """Beside the checks and not in them, because NSE can take 30 seconds to answer."""
        while True:
            try:
                await self.update_market()
            except Exception:
                logger.exception("Could not save the market for the signal log, trying again")
            # Until the first success, try again soon: a signal can come at 09:30
            await asyncio.sleep(MARKET_SECONDS if self._live else CHECK_SECONDS)

    async def update_heavyweights(self, with_news: bool = False) -> dict | None:
        """Read the 7 heaviest stocks and Nifty in market hours. It changes no signal."""
        now = datetime.now(IST).replace(tzinfo=None)
        minute = now.hour * 60 + now.minute
        if now.weekday() >= SATURDAY or not rules.OPEN <= minute < rules.CLOSE:
            return None
        if self._day != now.date():
            return None  # no check yet today
        names = [*heavyweights.WEIGHTS, heavyweights.INDEX]
        found = heavyweights.view((await self._call("get_build_up", underlyings=names))["data"])
        if with_news:
            self._filings = await _filings()
        self._heavy = {"time": now.isoformat(timespec="seconds")} | found | {"news": self._filings}
        path = _folder() / "heavyweights.json"
        partial = path.with_suffix(".part")
        partial.write_text(json.dumps(self._heavy, indent=1), encoding="utf-8")
        partial.replace(path)
        line = {k: v for k, v in self._heavy.items() if k not in ("news", "evidence")}
        with open(_folder() / f"{self._day}-heavyweights.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
        return self._heavy

    async def _watch_heavyweights(self, ready) -> None:
        """Beside the checks and not in them: about 3,000 contracts take a few seconds."""
        readings = 0
        while True:
            found = None
            try:
                if ready():
                    found = await self.update_heavyweights(with_news=readings % NEWS_EVERY == 0)
            except (BrokerError, PaytmError) as e:
                logger.warning("No reading of the 7 heaviest stocks: %s", e)
                self._heavy = {}  # an old one must not look current
                found = {}
            except Exception:
                logger.exception("Could not read the 7 heaviest stocks, trying again")
                self._heavy = {}
                found = {}
            readings += bool(found)
            await asyncio.sleep(CHECK_SECONDS if found is None else HEAVY_SECONDS)

    # --- running ---

    async def run(self, ready=lambda: True) -> None:
        """Check until cancelled. ready says whether the broker may be called yet."""
        beside = [
            asyncio.create_task(self._watch_market()),
            asyncio.create_task(self._watch_heavyweights(ready)),
        ]
        try:
            while True:
                try:
                    if ready():
                        await self.check()
                except (BrokerError, PaytmError) as e:
                    logger.warning("NIFTY signals: %s", e)
                except Exception:
                    logger.exception("NIFTY signal check failed, trying again")
                await asyncio.sleep(CHECK_SECONDS)
        finally:
            for task in beside:
                task.cancel()


async def _filings() -> dict:
    """Today's and yesterday's filings of the 7 stocks. Press news, such as oil or a war, is not in them."""
    found = await get_company_news(list(heavyweights.WEIGHTS), days_back=1)
    if found["status"] != "success":
        return {"problem": found["reason"]}
    return {
        "as_of": found["as_of"],
        "source": found["source"],
        "not_covered": found["not_covered"],
        "filings": {
            name: company["announcements"][:3] for name, company in found["companies"].items()
            if company.get("announcements")
        },
    }


def _json_lines(path) -> list[dict]:
    """The readable lines of the day's open interest file."""
    found = []
    for text in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            line = json.loads(text)
            if {"time", "put_wall", "call_wall"} <= line.keys():
                found.append(line)
        except (ValueError, AttributeError):
            logger.warning("Skipped an unreadable line in %s", path)
    return found


def _folder():
    folder = home() / "signals"
    folder.mkdir(exist_ok=True)
    return folder


async def _run_alone() -> None:
    from odta.broker.indmoney.server import IndmoneyBroker

    broker = IndmoneyBroker()
    steps = {
        "search_scrip": lambda a: broker.search(a["exchange"], a["searchscrip"]),
        "get_ltp_data": lambda a: broker.ltp(a["exchange"], a["tradingsymbol"], a["symboltoken"]),
        "get_option_chain": lambda a: broker.chain(a["underlying"], a["expiry"], a["strikes"]),
        "get_build_up": lambda a: broker.build_up(a["underlyings"]),
    }

    async def call(tool: str, **a) -> dict:
        if tool == "get_candle_data":
            return await broker.candles(a["symboltoken"], a["interval"], a["fromdate"], a["todate"])
        return {"data": await steps[tool](a)}

    signals = NiftySignals(call)
    try:
        await broker.connect()
        task = asyncio.create_task(signals.run())
        shown = None
        while not task.done():
            await asyncio.sleep(1)
            state = (signals.latest.get("action"), signals.latest.get("reason"))
            if signals.latest and state != shown:
                shown = state
                print(f"{signals.latest['checked_at'][11:16]}  {state[0]}: {state[1]}")
    finally:
        await broker.close()


async def _show_heavyweights() -> None:
    """One reading, at any time of the day and next to a running agent. It writes no file."""
    from odta.broker.indmoney.server import IndmoneyBroker

    broker = IndmoneyBroker()
    try:
        names = [*heavyweights.WEIGHTS, heavyweights.INDEX]
        print(heavyweights.table(heavyweights.view(await broker.build_up(names))))
    finally:
        await broker.close()


def main() -> int:
    load_dotenv()
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(_show_heavyweights() if "--top7" in sys.argv[1:] else _run_alone())
    except PaytmError as e:
        print(e)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
