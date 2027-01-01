"""Every entry that could still come, as lines for the chart, each with its confidence.

PLAN (pair_plan.py), STACK and PIVOT have a price on the index that can be drawn before the entry.
FADE enters at 09:30 whatever the price, and BREAKOUT waits for an option's own premium, so the chart
shows those two only when the agent has signalled them.
"""

import numpy as np
import pandas as pd

from odta.monitor import confidence
from odta.monitor.pair_plan import plan
from odta.strategy import nifty_setups as rules

MIN_CANDLES = 150  # supertrend depends on its start. After two days that no longer matters
SEARCH = 0.01  # a level further away than 1% will not be reached by one candle


def _line(rule: str, side: str, price: float, role: str, detail: str = "") -> dict:
    """role is entry, stop-loss, target or exit. detail is the condition of an entry."""
    return {"rule": rule, "side": side, "price": round(float(price), 2), "role": role,
            "detail": detail}


def _labels(lines: list[dict]) -> list[dict]:
    """One short label per price and rule. The chart has no room for the conditions."""
    groups: dict[tuple[str, float], list[dict]] = {}
    for line in lines:
        groups.setdefault((line["rule"], line["price"]), []).append(line)
    result = []
    for (rule, price), group in groups.items():
        found = confidence.of(rule)
        entry = any(line["role"] == "entry" for line in group)
        what = " + ".join(f"{line['side']} {line['role']}" for line in group)
        sides = {line["side"] for line in group}
        result.append({
            "price": price, "side": sides.pop() if len(sides) == 1 else "both",
            "takeable": found.takeable,
            "text": f"{found.tag if entry else found.percent} | {found.name} {what}",
        })
    return result


def _conditions(lines: list[dict]) -> str:
    found: dict[str, None] = {}
    for line in lines:
        if line["role"] == "entry":
            name = confidence.of(line["rule"]).name
            found[f"{name} {line['side']}: {line['detail']}"] = None
    return ". ".join(found)


def _edge(holds, near: float, far: float) -> float | None:
    """The price nearest to `near` from which `holds` is true, or None if it is not at `far`."""
    if not holds(far):
        return None
    if holds(near):
        return near
    while abs(far - near) > rules.TICK:
        middle = (near + far) / 2
        near, far = (near, middle) if holds(middle) else (middle, far)
    return far


def _with(five: pd.DataFrame, close: float) -> pd.DataFrame:
    """The candles and one more that goes straight from the last close to `close`."""
    start = five["close"].iloc[-1]
    row = pd.DataFrame(
        {"open": start, "high": max(start, close), "low": min(start, close), "close": close},
        index=[five.index[-1] + pd.Timedelta(minutes=5)],
    )
    return pd.concat([five, row])


def _stack_agrees(five: pd.DataFrame, side: str, pivots: tuple[float, float]) -> bool:
    """Whether the last candle meets the four conditions of rules.indicator_stack."""
    close = five["close"]
    last, recent = close.iloc[-1], close.tail(20)
    spread = 2 * recent.std(ddof=0)
    if side == "CE":
        return (last > pivots[0] and last > recent.mean() + spread
                and rules.rsi(close).iloc[-1] > 70 and rules.supertrend(five)[-1] > 0)
    return (last < pivots[1] and last < recent.mean() - spread
            and rules.rsi(close).iloc[-1] < 30 and rules.supertrend(five)[-1] < 0)


def stack(five: pd.DataFrame, yesterday: pd.DataFrame, done: set[str]) -> list[dict]:
    last = float(five["close"].iloc[-1])
    minute = int(rules.minute_of(five.index[-1:])[0])
    if len(five) < MIN_CANDLES or minute + 5 > rules.LAST_ENTRY:
        return []
    high, low = yesterday["high"].max(), yesterday["low"].min()
    pivot = (high + low + yesterday["close"].iloc[-1]) / 3
    pivots = (2 * pivot - low, 2 * pivot - high)
    lines = []
    for side, sign in (("CE", 1), ("PE", -1)):
        if side in done:
            continue
        if _stack_agrees(five, side, pivots):
            price = float(five["high" if side == "CE" else "low"].iloc[-1])
            text, after = f"1-min close beyond {price:,.2f} within 5 minutes", five
        else:
            price = _edge(lambda p, side=side: _stack_agrees(_with(five, p), side, pivots),
                          last, last * (1 + sign * SEARCH))
            if price is None:
                continue
            word = "above" if side == "CE" else "below"
            text = f"5-min close {word} {price:,.2f}, then a break of that candle"
            after = _with(five, price)
        lines.append(_line(rules.STACK, side, price, "entry", text))
        turned = _edge(lambda p, after=after, sign=sign: rules.supertrend(_with(after, p))[-1] == -sign,
                       price, price * (1 - sign * 2 * SEARCH))
        if turned is not None:
            lines.append(_line(rules.STACK, side, turned, "exit"))
    return lines


def pivot(today: pd.DataFrame, yesterday: pd.DataFrame, done: set[str]) -> list[dict]:
    """Rules of rules.sneaky_pivot, on five-minute candles. It can only enter from 09:45 to 10:00."""
    minutes = rules.minute_of(today.index)
    if not rules.OPEN + 30 <= minutes[-1] < rules.OPEN + 45:
        return []
    first, second = today[minutes <= rules.OPEN + 15], today[
        (minutes > rules.OPEN + 15) & (minutes <= rules.OPEN + 30)]
    high, low = yesterday["high"].max(), yesterday["low"].min()
    low_reached, high_reached = first["low"].min() <= low, first["high"].max() >= high
    side, sign = ("CE", 1) if low_reached else ("PE", -1)
    turned = sign * (second["close"].iloc[-1] - second["open"].iloc[0]) > 0
    if low_reached == high_reached or not turned or side in done:
        return []
    both = pd.concat([first, second])
    if side == "CE":
        level, stop, target = second["high"].max() + rules.TICK, both["low"].min() - rules.TICK, high
    else:
        level, stop, target = second["low"].min() - rules.TICK, both["high"].max() + rules.TICK, low
    later = today[minutes > rules.OPEN + 30]
    touched = (later["high"] >= level if side == "CE" else later["low"] <= level).any()
    if touched or not sign * stop < sign * level < sign * target:
        return []
    word = "above" if side == "CE" else "below"
    return [
        _line(rules.PIVOT, side, level, "entry", f"trades {word} {level:,.2f} before 10:00"),
        _line(rules.PIVOT, side, stop, "stop-loss"),
        _line(rules.PIVOT, side, target, "target"),
    ]


def _plan_lines(planned: dict) -> list[dict]:
    lines = []
    for w in planned["waiting"]:
        side, (a, b) = w["side"], sorted((w["near"], w["far"]))
        move, word = ("dip", "above") if side == "CE" else ("rise", "below")
        lines += [
            _line(confidence.PLAN, side, w["level"], "entry",
                  f"{move} to {a:,.2f}-{b:,.2f}, then 5-min close back {word} {w['level']:,.2f}"),
            _line(confidence.PLAN, side, w["stop"], "stop-loss"),
            _line(confidence.PLAN, side, w["target"], "target"),
        ]
    return lines


def overview(days: dict[str, np.ndarray], today: str, windows: list, events: list) -> dict | None:
    """The plan's trades so far, the lines of all possible entries, and a sentence about them."""
    planned = plan(days, today, windows)
    if planned is None:
        return None
    frames = {
        day: pd.DataFrame(rows[:, 1:], columns=["open", "high", "low", "close"],
                          index=pd.Timestamp(day) + pd.to_timedelta(rows[:, 0], unit="min"))
        for day, rows in sorted(days.items()) if day <= today
    }
    yesterday = frames[max(day for day in frames if day < today)]
    done = {rule: {e["side"] for e in events if e.get("setup") == rule}
            for rule in (rules.STACK, rules.PIVOT)}
    lines = (
        _plan_lines(planned)
        + stack(pd.concat(frames.values()), yesterday, done[rules.STACK])
        + pivot(frames[today], yesterday, done[rules.PIVOT])
    )
    good = sum(line["role"] == "entry" and confidence.of(line["rule"]).takeable for line in lines)
    what = (
        f"{good} possible entry at {confidence.LIMIT}% or above" if good
        else f"No possible entry is at {confidence.LIMIT}% or above, so no trade"
    )
    return {
        "pairs": planned["pairs"], "lines": _labels(lines),
        "note": f"{what}. All exits at 15:00 at the latest. {_conditions(lines) or planned['note']}",
    }
