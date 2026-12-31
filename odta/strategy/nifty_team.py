"""The specialist agents behind the NIFTY signals. Each answers one question by fixed rules.

    levels         where are support and resistance?
    market_state   trend or range?
    fake_move      did price dip through a level and come back?
    pair           entry, stop, target and time exit, all or none
    risk           may this trade be taken?

odta/nifty_signals.py is the coordinator: it asks each one, and turns the answers into enter, stay
out or exit. Each has a skill of the same name in odta/skills. None uses a model, so signals still
come when Gemini is overloaded.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from odta.strategy import nifty_setups as rules

PAIR = "entry_exit_pair"
WINDOWS = {"5d": "5-day", "1m": "1-month", "2m": "2-month", "3m": "3-month"}
RANGE_BARS = 12  # the average range is that of the last hour
MIN_DIP, MAX_DIP = 0.1, 1.0  # in average ranges. Less is a touch, and more is a real break
RECOVERY_BARS = 3  # the break included
STOP_POINTS = 1.0
DEFAULT_DELTA = 0.5
MIN_LOSS_BUDGET = 2000.0  # Rs. Below this, the stop would be within normal price noise
PREMIUM_LIMIT = 500.0  # premium points per unit. A higher one is a wrong price or strike

# 25 August 2021 to 2 July 2026, Rs per trade for 1 lot after costs. It lost money, so it is shown
# and never bought: see docs/strategies/entry_exit_pair.md.
PAIR_EVIDENCE = {"trades": 534, "average": -181, "low": -334, "high": -22, "passed": False}


# --- levels -----------------------------------------------------------------------------

def levels(windows: dict, spot: float) -> dict:
    """The window levels by price, and the nearest one on each side."""
    found: dict[tuple[str, float], list[str]] = {}
    for key, name in WINDOWS.items():
        for side in ("low", "high"):
            if (price := windows.get(f"{side}_{key}")) is not None:
                found.setdefault((side, price), []).append(name)
    supports = {p: n for (side, p), n in found.items() if side == "low" and p <= spot}
    resistances = {p: n for (side, p), n in found.items() if side == "high" and p >= spot}
    below, above = max(supports, default=None), min(resistances, default=None)
    parts = []
    if below is not None:
        parts.append(f"support {below:,.2f} ({', '.join(supports[below])} low)")
    if above is not None:
        parts.append(f"resistance {above:,.2f} ({', '.join(resistances[above])} high)")
    return {
        "support": below,
        "resistance": above,
        "summary": "; ".join(parts) or "Price is beyond every 5-day and monthly level",
    }


# --- market state -----------------------------------------------------------------------

def market_state(history: pd.DataFrame, today: pd.DataFrame) -> dict:
    """Trend or range over 10 days, as in odta/backtest/regime.py, and today's move.

    Information only. Following the trend lost money in tests, so it does not filter entries.
    """
    closes = history["close"].groupby(history.index.date).last()
    returns = np.log(closes).diff().tail(rules.FADE_DAYS)
    z = float(returns.sum() / (returns.std() * rules.FADE_DAYS**0.5))
    state = "range" if not abs(z) >= 1 else "trend up" if z > 0 else "trend down"
    move = (today["close"].iloc[-1] / today["open"].iloc[0] - 1) * 100
    return {
        "state": state,
        "sigmas": round(z, 2) if np.isfinite(z) else None,
        "today_percent": round(float(move), 2),
        "summary": f"10-day {state}, today {move:+.2f}% from the open",
    }


# --- fake move --------------------------------------------------------------------------

@dataclass(frozen=True)
class FakeMove:
    side: str  # CE after a dip below support, PE after a rise above resistance
    level: float
    extreme: float
    minute: int  # end of the candle that closed back


def fake_moves(bars: pd.DataFrame, day, windows: dict) -> list[FakeMove]:
    """Recoveries at the 5-day and monthly levels today, oldest first, at most one per candle."""
    five = rules.five_minutes(bars)
    first = int((five.index.date < day).sum())
    ends = rules.minute_of(five.index)
    high, low, close = (five[c].to_numpy() for c in ("high", "low", "close"))
    average = (five["high"] - five["low"]).rolling(RANGE_BARS).mean().shift().to_numpy()
    found = []
    for i in range(max(first, RANGE_BARS), len(five)):
        if ends[i] > rules.LAST_ENTRY:
            break
        for side in ("CE", "PE"):
            sign = 1 if side == "CE" else -1
            name = "low" if side == "CE" else "high"
            # Mirrored for resistance, so that both sides read as a dip below support
            lows, closes = (low, close) if side == "CE" else (-high, -close)
            candidates = []
            for price in {windows.get(f"{name}_{key}") for key in WINDOWS} - {None}:
                level = sign * price
                for start in range(max(first, i - RECOVERY_BARS + 1), i + 1):
                    depth = level - lows[start:i + 1].min()
                    if (
                        closes[start - 1] > level > lows[start]
                        and (closes[start:i] <= level).all()
                        and closes[i] > level
                        and MIN_DIP * average[start] <= depth <= MAX_DIP * average[start]
                    ):
                        candidates.append((level - depth, price))
            if candidates:
                extreme, price = min(candidates)
                found.append(FakeMove(side, price, sign * extreme, int(ends[i])))
                break
    return found


# --- entry and exit pair ----------------------------------------------------------------

def pair(
    move: FakeMove, bars: pd.DataFrame, day, windows: dict, previous_high: float,
    previous_low: float,
) -> tuple[rules.Trigger | None, str]:
    """Entry, stop, target and time exit for a fake move, or the reason why there is none."""
    end = pd.Timestamp(day) + pd.Timedelta(minutes=move.minute)
    known = bars[(bars.index.date == day) & (bars.index <= end)]
    entry = float(known["close"].iloc[-1])
    sign = 1 if move.side == "CE" else -1
    stop = move.extreme - sign * STOP_POINTS
    swing_low, swing_high = rules.swings(known)
    if sign > 0:
        targets = [v for k, v in windows.items() if k.startswith("high") and v] + swing_high
        yesterday = previous_high
    else:
        targets = [v for k, v in windows.items() if k.startswith("low") and v] + swing_low
        yesterday = previous_low
    if move.minute <= rules.OPEN + 25:  # no swing is known before 09:40
        targets.append(yesterday)
    beyond = [t for t in targets if sign * (t - entry) > 0]
    if not beyond:
        return None, "there is no target level"
    target = min(beyond, key=lambda t: abs(t - entry))
    if abs(target - entry) < abs(entry - stop):
        return None, "the target is nearer than the stop"
    return (
        rules.Trigger(PAIR, move.side, move.minute, rules.at_the_money(entry),
                      index_stop=round(stop, 2), index_target=float(target)),
        "",
    )


def pair_in_premium(
    trigger: rules.Trigger, spot: float, entry: float, quantity: int, delta: float | None,
    spread: float,
) -> dict:
    """The pair's levels as option prices, estimated with delta, and its cost check."""
    delta = abs(delta) if delta else DEFAULT_DELTA
    risk = delta * abs(spot - trigger.index_stop)
    gain = delta * abs(trigger.index_target - spot)
    cost = (47 + 0.0024 * entry * quantity) / quantity + spread
    return {
        "stop_premium": round(max(entry - risk, rules.TICK), 2),
        "target_premium": round(entry + gain, 2),
        "planned_loss": round((risk + cost) * quantity),
        "covers_cost": gain >= 2 * cost,
    }


# --- risk -------------------------------------------------------------------------------

def risk(max_loss: float, day_pnl: float, at_risk: float, open_count: int, max_open: int) -> dict:
    """How much a new trade may lose, or why none is allowed.

    at_risk is what the open positions lose if each one goes from its last price to its stop.
    """
    budget = max_loss + min(day_pnl, 0) - at_risk
    reason = None
    if day_pnl <= -max_loss:
        reason = f"the daily loss limit of Rs {max_loss:,.0f} is reached"
    elif open_count >= max_open:
        reason = f"{max_open} positions are open"
    elif budget < MIN_LOSS_BUDGET:
        reason = f"only Rs {max(budget, 0):,.0f} of the daily loss limit is left"
    return {
        "allowed": reason is None,
        "loss_budget": round(max(budget, 0)),
        "summary": f"No new trade: {reason}" if reason else f"A new trade may lose Rs {budget:,.0f}",
    }


def contract_problem(contract: dict, premium: float, day) -> str | None:
    """Checks on the contract itself, before a signal names it."""
    if contract.get("expiry") and contract["expiry"] < day.isoformat():
        return "the contract has expired"
    if premium > PREMIUM_LIMIT:
        return f"the premium {premium:,.2f} is too high for these setups"
    return None
