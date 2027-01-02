"""Keeps the board and every share's zones up to date, and describes them for the page."""

import json
import logging
import math
import time
from datetime import datetime, timedelta

import pandas as pd

from odta.broker.paytm.session import home
from odta.constants import IST, SATURDAY
from odta.monitor.confidence import LIMIT
from odta.strategy.option_chain import BUILD_UPS
from odta.utils.files import replace_text
from odta.zones import feed, rules

logger = logging.getLogger("odta.zones")

TIMEFRAMES = {"5": 5, "15": 15, "60": 60, "D": None}  # minutes per candle
MAIN = "15"  # the board's zones and the test
SHOWN = {"5": 225, "15": 200, "60": 150, "D": 180}  # candles sent to the page
SHOWN_ZONES, SHOWN_LEVELS, SHOWN_TRAPS = 3, 3, 6  # on each side of the price, and traps in all
NEAR = 0.5  # average day ranges from a zone to count as near
VOLUME_DAYS = 10
RANGE_DAYS = 14
RECENT_TRAP = 4  # 15-minute candles
CANDLE_SECONDS, PRICE_SECONDS = 300, 60
AFTER_CLOSE = 5  # minutes to go on reading, for the last candle
DELAY_SECONDS = 20  # after a candle closes, until Yahoo has it
MARKS_FILE = "zones.json"  # in ~/.odta/signals, for the marks on INDmoney's chart
MARKS = 2  # order blocks and levels on each side of the price
IST_SECONDS = 19800

# docs/strategies/order_blocks.md, 15-minute candles, target twice the risk, after costs.
# Shares: Rs per Rs 10,000 trade. NIFTY: Rs per lot of an at-the-money option, without time decay.
EVIDENCE = {
    "shares": {
        "zone": {"won": 25.3, "trades": 8562, "average": -35},
        "trap": {"won": 28.9, "trades": 33297, "average": -29},
        # The board's 20 strongest shares each way, from 10:30, 11:30 or 12:30 to 15:00
        "board": {"won": 35.2, "trades": 5609, "average": -30},
    },
    "nifty": {
        "zone": {"won": 34.4, "trades": 1652, "average": -165},
        "trap": {"won": 36.9, "trades": 7208, "average": -96},
    },
}


RULES_TESTED = [
    (f"{name} on {where}", e["won"])
    for group, where in (("shares", "shares"), ("nifty", "NIFTY"))
    for key, e in EVIDENCE[group].items()
    if (name := {"zone": "the order block", "trap": "the trap", "board": "the strongest list"}[key])
]


def takeable(evidence: dict) -> bool:
    return evidence["won"] >= LIMIT and evidence["average"] > 0


def resample(five: pd.DataFrame, minutes: int) -> pd.DataFrame:
    if minutes == 5:
        return five
    # Hours start at 09:15, like the session
    offset = "15min" if minutes == 60 else "0min"
    return five.resample(f"{minutes}min", origin="start_day", offset=offset).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    ).dropna()


def closed(candles: pd.DataFrame, minutes: int | None, now: datetime) -> pd.DataFrame:
    """Without the candle that is still forming."""
    if minutes:
        end = candles.index + timedelta(minutes=minutes)
        # The last hour candle is a short one
        done = (end <= now) | (candles.index.normalize() < pd.Timestamp(now.date())) | (
            now.hour * 60 + now.minute >= feed.CLOSE)
    else:
        over = now.hour * 60 + now.minute >= feed.CLOSE
        done = (candles.index < pd.Timestamp(now.date())) | over
    return candles[done]


def number(value, digits=2):
    return None if value is None or not math.isfinite(value) else round(float(value), digits)


class Desk:
    def __init__(self, live: feed.LiveQuotes | None = None):
        self._live = live or feed.LiveQuotes()
        self._shares: dict[str, dict] = {}
        self._five: dict[str, pd.DataFrame] = {}
        self._daily: dict[str, pd.DataFrame] = {}
        self._prices: dict[str, float] = {}
        self._quotes: dict[str, dict] = {}
        self._scans: dict[tuple, tuple] = {}
        self._failed: dict[str, str] = {}
        self._loaded_day = None
        self._prices_at: datetime | None = None
        self._board: dict = {"ready": False, "message": "Starting", "rows": []}

    # --- reading prices ---

    def load(self, symbols=None) -> None:
        """A month of five-minute and a year of daily candles for every share."""
        now = current_time()
        self._say("Reading the list of F&O shares from NSE")
        shares = feed.fno_shares()
        if symbols:
            shares = {s: v for s, v in shares.items() if s in symbols or s == feed.NIFTY}
        five, daily = {}, {}

        def keep(into, text):
            def each(symbol, frame):
                into[symbol] = frame
                self._say(f"Reading {text}: {len(into)} of {len(shares)}")
            return each

        failed = feed.many(shares, "5m", "1mo", keep(five, "candles"))
        failed |= feed.many(shares, "1d", "1y", keep(daily, "daily prices"))
        if feed.NIFTY not in five or feed.NIFTY not in daily:
            raise feed.FeedError("NIFTY has no prices. Check the internet connection.")
        self._shares, self._five, self._daily = shares, five, daily
        self._failed, self._scans = failed, {}
        self._prices, self._quotes = {}, {}
        self._loaded_day, self._prices_at = now.date(), now
        self.build()

    def update_candles(self) -> None:
        def each(symbol, today):
            if today.empty:
                return
            old = self._five.get(symbol)
            if old is not None:
                today = pd.concat([old[old.index < today.index[0]], today])
            self._five[symbol] = today

        self._failed = feed.many(self._shares, "5m", "1d", each)
        self._prices, self._prices_at = {}, current_time()

    def update_prices(self) -> None:
        self._quotes = self._live.read(self._shares)
        live = {s: q["price"] for s, q in self._quotes.items() if "price" in q}
        rest = [s for s in self._shares if s not in live]
        self._prices = feed.last_prices(rest) | live
        if self._prices:
            self._prices_at = current_time()

    def run(self) -> None:
        """Until the program stops. A failure is shown on the page, and tried again."""
        next_candles = 0.0
        while True:
            try:
                now = current_time()
                if self._loaded_day != now.date():
                    self.load()
                    next_candles = _next_candle(time.time())
                    self.update_prices()  # adds INDmoney's open interest, also after the close
                    self.build()
                elif is_open(now - timedelta(minutes=AFTER_CLOSE)) or is_open(now):
                    if time.time() >= next_candles:
                        self.update_candles()
                        next_candles = _next_candle(time.time())
                    else:
                        self.update_prices()
                    self.build()
                self.save_marks()
            except Exception as e:
                logger.exception("The update failed, trying again")
                self._say(f"The last update failed: {e}. Trying again.")
            time.sleep(PRICE_SECONDS)

    def save_marks(self) -> None:
        """NIFTY's order blocks and liquidity for INDmoney's chart, so that it shows the same ones."""
        folder = home() / "signals"
        folder.mkdir(exist_ok=True)
        try:
            replace_text(folder / MARKS_FILE, json.dumps(self.marks()))
        except OSError as e:
            logger.warning("The marks for the chart were not saved: %s", e)

    def marks(self) -> dict:
        now, tested = current_time(), EVIDENCE["nifty"]["zone"]
        frame = self._timeframe(feed.NIFTY, MAIN, now, self._board["nifty"]["price"])
        tag = f"{'TAKEABLE' if takeable(tested) else 'SKIP'} {tested['won']:.0f}%"

        def both(items):
            return [x for side in (1, -1) for x in [i for i in items if i["side"] == side][:MARKS]]

        return {
            "checked_at": now.isoformat(timespec="seconds"),
            "zones": [
                {"side": z["side"], "low": z["low"], "high": z["high"],
                 "time": z["time"] - IST_SECONDS,
                 "text": f"{'Demand' if z['side'] > 0 else 'Supply'} order block, {z['state']} | {tag}"}
                for z in both(frame["zones"])
            ],
            "levels": [
                {"side": x["side"], "price": x["price"],
                 "text": "liquidity" + (f" x{x['touches']}" if x["touches"] > 1 else "")}
                for x in both(frame["levels"])
            ],
        }

    def _say(self, message: str) -> None:
        self._board = self._board | {"message": message}

    # --- what the page shows ---

    def board(self) -> dict:
        return self._board

    def build(self) -> None:
        now = current_time()
        five = dict(self._five)
        day = five[feed.NIFTY].index[-1].date()
        nifty = self._describe(feed.NIFTY, now, day, 0.0, 0)
        rows, missing = [], dict(self._failed)
        for symbol in self._shares:
            if symbol == feed.NIFTY:
                continue
            try:
                rows.append(self._describe(symbol, now, day, nifty["move"], nifty["trend"]))
            except (KeyError, IndexError, ValueError) as e:
                missing.setdefault(symbol, str(e) if isinstance(e, ValueError) else "no prices")
        rows.sort(key=lambda r: (-r["score"], -abs(r["change"])))
        up = sum(r["change"] > 0 for r in rows)
        down = sum(r["change"] < 0 for r in rows)
        sectors = {}
        for r in rows:
            sectors.setdefault(r["sector"], []).append(r["change"])
        self._board = {
            "ready": True,
            "message": None,
            "open": is_open(now),
            "day": day.isoformat(),
            "prices_at": self._price_time(day),
            "live": bool(self._quotes),
            "nifty": nifty,
            "rows": rows,
            "up": up,
            "down": down,
            "sectors": sorted(
                ({"name": k, "change": number(sum(v) / len(v)), "count": len(v),
                  "up": sum(c > 0 for c in v)} for k, v in sectors.items()),
                key=lambda s: -s["change"],
            ),
            "missing": missing,
            "evidence": EVIDENCE,
            "limit": LIMIT,
            "mood": self._mood(rows, up, down),
        }

    def _price_time(self, day) -> str:
        at = self._prices_at
        over = at.date() > day or at.hour * 60 + at.minute >= feed.CLOSE
        return f"{feed.CLOSE // 60}:{feed.CLOSE % 60}" if over else f"{at:%H:%M}"

    @staticmethod
    def _mood(rows, up, down) -> str:
        mood = (
            "Most shares are rising" if up > 1.5 * down else
            "Most shares are falling" if down > 1.5 * up else "The market is mixed"
        )
        at_zone = sum(1 for r in rows if r["zone"] and r["zone"]["inside"])
        return f"{mood}: {up} up, {down} down. {at_zone} shares are inside an order block."

    def _frame(self, symbol: str, timeframe: str) -> pd.DataFrame:
        minutes = TIMEFRAMES[timeframe]
        if minutes is None:
            daily, five = self._daily[symbol], self._five[symbol]
            today = five[five.index.normalize() == five.index[-1].normalize()]
            row = pd.DataFrame(
                [[today["open"].iloc[0], today["high"].max(), today["low"].min(),
                  today["close"].iloc[-1], today["volume"].sum()]],
                columns=feed.COLUMNS, index=[five.index[-1].normalize()],
            )
            return pd.concat([daily[daily.index < row.index[0]], row])
        return resample(self._five[symbol], minutes)

    def _scan(self, symbol: str, timeframe: str, now: datetime) -> tuple[pd.DataFrame, rules.Scan]:
        """All candles, and what the closed ones show. Scanned again only after a new candle."""
        frame = self._frame(symbol, timeframe)
        done = closed(frame, TIMEFRAMES[timeframe], now)
        key = (len(done), done.index[-1], float(done["close"].iloc[-1]))
        known = self._scans.get((symbol, timeframe))
        if not known or known[0] != key:
            known = (key, rules.scan(done, daily_levels=timeframe != "D"))
            self._scans[symbol, timeframe] = known
        return frame, known[1]

    def _describe(self, symbol, now, day, nifty_move, nifty_trend) -> dict:
        five, daily = self._five[symbol], self._daily[symbol]
        today = five[five.index.date == day]
        if today.empty:
            raise ValueError(f"no trades on {day:%d %b}")
        earlier = five[five.index.date < day]
        past = daily[daily.index.date < day]
        if earlier.empty or len(past) < RANGE_DAYS:
            raise ValueError("too few earlier days")
        previous = float(past["close"].iloc[-1])  # the official close
        day_range = float((past["high"] - past["low"]).tail(RANGE_DAYS).mean())
        price = float(self._prices.get(symbol) or today["close"].iloc[-1])
        days = sorted(set(earlier.index.date))[-VOLUME_DAYS:]
        before = earlier[
            (earlier.index.date >= days[0]) & (earlier.index.time <= today.index[-1].time())
        ]
        _, found = self._scan(symbol, MAIN, now)
        strong = rules.strength(
            today, previous, day_range, nifty_move, found.trend,
            before["volume"].sum() / len(days),
        )
        quote = self._quotes.get(symbol) or {}
        build_up = None
        if quote.get("oi_change") and quote.get("future_change"):
            build_up = BUILD_UPS[quote["future_change"] > 0, quote["oi_change"] > 0][0]
        info = self._shares[symbol]
        return {
            "symbol": symbol,
            "name": info["name"],
            "sector": info["sector"],
            "lot": info["lot"],
            "price": number(price),
            "change": number((price / previous - 1) * 100),
            "move": number((price - previous) / day_range),
            "day_range": number(day_range),
            "trend": found.trend,
            "zone": self._nearest_zone(found, price, day_range),
            "trap": self._last_trap(symbol, found, now),
            "oi_change": number(quote.get("oi_change"), 1),
            "build_up": build_up,
        } | strong | {"average_price": number(strong["average_price"])}

    @staticmethod
    def _nearest_zone(found: rules.Scan, price: float, day_range: float) -> dict | None:
        """The closest order block that price has not closed through, if it is near."""
        best = None
        for zone in found.zones:
            if zone.broken is not None or zone.side * (price - zone.stop) <= 0:
                continue
            away = max(zone.low - price, price - zone.high, 0) / day_range
            if away <= NEAR and (best is None or away < best[0]):
                best = (away, zone)
        if not best:
            return None
        away, zone = best
        return _zone(zone) | {"inside": bool(away == 0), "away": number(away * day_range / price * 100)}

    def _last_trap(self, symbol, found: rules.Scan, now) -> dict | None:
        if not found.traps:
            return None
        done = closed(self._frame(symbol, MAIN), TIMEFRAMES[MAIN], now)
        trap = found.traps[-1]
        same_day = done.index[trap.known].date() == done.index[-1].date()
        if not same_day or len(done) - 1 - trap.known > RECENT_TRAP:
            return None
        end = done.index[trap.known] + timedelta(minutes=TIMEFRAMES[MAIN])
        return {"side": trap.side, "level": number(trap.level), "time": f"{end:%H:%M}"}

    def share(self, symbol: str) -> dict:
        """One share in every timeframe, for its chart."""
        now = current_time()
        row = self._board["nifty"] if symbol == feed.NIFTY else next(
            r for r in self._board["rows"] if r["symbol"] == symbol)
        frames = {t: self._timeframe(symbol, t, now, row["price"]) for t in TIMEFRAMES}
        kind = "nifty" if symbol == feed.NIFTY else "shares"
        return {
            "row": row, "frames": frames,
            "plans": self._plans(frames[MAIN], EVIDENCE[kind], row),
        }

    def _timeframe(self, symbol, timeframe, now, price) -> dict:
        frame, found = self._scan(symbol, timeframe, now)
        # The page's chart has no time zones, so IST is sent as if it were UTC
        seconds = [int(t.timestamp()) for t in frame.index]
        first = max(0, len(frame) - SHOWN[timeframe])
        active = [z for z in found.zones if z.broken is None]
        zones = []
        traps = {(t.at, t.side): t for t in found.traps if t.at >= first}  # one candle can pass two levels
        for side in (1, -1):
            own = [z for z in active if z.side == side and side * (price - z.stop) > 0]
            own.sort(key=lambda z: side * (price - z.entry))
            zones += own[:SHOWN_ZONES]
        levels = []
        for side in (1, -1):
            own = [x for x in found.levels if x.side == side and side * (x.price - price) > 0]
            own.sort(key=lambda x: side * (x.price - price))
            levels += own[:SHOWN_LEVELS]
        return {
            "candles": [
                [s, *(number(v) for v in row)]
                for s, row in zip(seconds[first:], frame[feed.COLUMNS[:4]].to_numpy()[first:])
            ],
            "zones": [_zone(z) | {"time": seconds[z.at]} for z in zones],
            "levels": [
                {"side": x.side, "price": number(x.price), "touches": x.touches, "name": x.name,
                 "time": seconds[x.at]} for x in levels
            ],
            "traps": [
                {"side": t.side, "level": number(t.level), "extreme": number(t.extreme),
                 "time": seconds[t.at]}
                for t in list(traps.values())[-SHOWN_TRAPS:]
            ],
            "trend": found.trend,
        }

    @staticmethod
    def _plans(frame: dict, evidence: dict, row: dict) -> list[dict]:
        """What the tested rule would do at the nearest order block on each side."""
        plans = []
        for side in (1, -1):
            zone = next((z for z in frame["zones"] if z["side"] == side), None)
            if not zone:
                continue
            entry = zone["high"] if side > 0 else zone["low"]
            risk = abs(entry - zone["stop"])
            tested = zone["state"] == rules.FRESH and frame["trend"] == side
            plans.append({
                "side": side,
                "entry": entry,
                "stop": zone["stop"],
                "target": number(entry + side * rules.REWARD * risk),
                "risk_percent": number(risk / entry * 100),
                "state": zone["state"],
                "with_trend": frame["trend"] == side,
                "fits_rule": tested,
                "confidence": evidence["zone"]["won"],
                "average": evidence["zone"]["average"],
                "trades": evidence["zone"]["trades"],
                "action": "ENTER" if tested and takeable(evidence["zone"]) else "SKIP",
            })
        return plans


def _zone(zone: rules.Zone) -> dict:
    return {
        "side": zone.side, "low": number(zone.low), "high": number(zone.high),
        "stop": number(zone.stop), "state": zone.state, "strength": number(zone.move, 1),
    }


def current_time() -> datetime:
    return datetime.now(IST).replace(tzinfo=None)


def is_open(now: datetime) -> bool:
    return now.weekday() < SATURDAY and feed.OPEN <= now.hour * 60 + now.minute < feed.CLOSE


def _next_candle(seconds: float) -> float:
    return ((seconds - DELAY_SECONDS) // CANDLE_SECONDS + 1) * CANDLE_SECONDS + DELAY_SECONDS
