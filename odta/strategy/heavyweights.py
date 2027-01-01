"""Do the 7 heaviest Nifty stocks lean to calls or to puts, and does Nifty itself agree?

Futures and option open interest since yesterday's close, over all live contracts:

    futures   long build-up +1, short covering +0.5, long unwinding -0.5, short build-up -1
    options   clearly more open interest added in puts +1, in calls -1, else 0 (the writers' view)

The average of the two puts a stock in a group: CALL from +0.5, PUT from -0.5, else NEUTRAL. The
groups, weighted with the index, give one number from -1 to +1: CALL above +0.25, PUT below -0.25.

Information only. In the test the 7 stocks moved with Nifty on the same day but did not show its next
move (docs/strategies/heavyweights.md), so nothing may buy, skip or raise a confidence from this.
"""

from odta.strategy.option_chain import BUILD_UPS, larger

# Percent of the Nifty 50, from NSE's factsheet of WEIGHTS_DATE. It is published every month at
# https://nsearchives.nseindia.com/content/indices/ind_nifty50.pdf
WEIGHTS_DATE = "2026-12-31"
WEIGHTS = {
    "HDFCBANK": 11.10, "ICICIBANK": 9.94, "RELIANCE": 7.02, "BHARTIARTL": 5.09, "LT": 4.19,
    "SBIN": 3.82, "AXISBANK": 3.44,
}
INDEX = "NIFTY"
GROUP_AT = 0.5
NEUTRAL_BAND = 0.25
FUTURES_VOTES = {
    "long build-up": 1, "short covering": 0.5, "long unwinding": -0.5, "short build-up": -1,
}
# NSE's daily files, 8 July 2024 to 31 December 2026
EVIDENCE = {
    "days": 617,
    "same_day_percent": 86,
    "next_day_percent": {"CALL": 48, "PUT": 52},
    "passed": False,
}


def group(reading: dict) -> dict:
    """One underlying's group. reading is what the broker's get_build_up gives for it."""
    price, oi = reading.get("future_change_percent"), reading.get("future_oi_change")
    calls, puts = reading.get("call_oi_change"), reading.get("put_oi_change")
    if None in (price, oi, calls, puts):
        return reading | {"build_up": None, "group": None}
    name = BUILD_UPS[price > 0, oi > 0][0] if price else None
    options = larger(puts - calls, abs(puts) + abs(calls))
    score = (FUTURES_VOTES.get(name, 0) + options) / 2
    side = "CALL" if score >= GROUP_AT else "PUT" if score <= -GROUP_AT else "NEUTRAL"
    return reading | {"build_up": name, "option_vote": options, "score": score, "group": side}


def view(readings: dict[str, dict]) -> dict:
    """The 7 stocks, their weighted average, and Nifty's own reading next to it."""
    stocks = {
        name: {"weight": weight} | group(readings.get(name) or {})
        for name, weight in WEIGHTS.items()
    }
    nifty = group(readings.get(INDEX) or {})
    missing = [name for name, s in stocks.items() if s["group"] is None]
    average = side = None
    if not missing:  # a part of the 7 was never tested
        points = {"CALL": 1, "PUT": -1, "NEUTRAL": 0}
        total = sum(WEIGHTS.values())
        average = round(sum(points[s["group"]] * s["weight"] for s in stocks.values()) / total, 2)
        side = "CALL" if average > NEUTRAL_BAND else "PUT" if average < -NEUTRAL_BAND else "NEUTRAL"
    agree = side == nifty["group"] if side and nifty["group"] else None
    return {
        "average": average,
        "group": side,
        "nifty": nifty,
        "agree": agree,
        "stocks": stocks,
        "covers_percent": round(sum(WEIGHTS.values()), 1),
        "weights_date": WEIGHTS_DATE,
        "blocks_entries": False,
        "evidence": EVIDENCE,
        "summary": _summary(stocks, missing, average, side, nifty["group"], agree),
    }


def _summary(stocks, missing, average, side, nifty, agree) -> str:
    if missing:
        return f"No weighted average: no complete open interest for {', '.join(missing)}"
    groups = "; ".join(
        f"{name}: {', '.join(found)}" for name in ("CALL", "PUT", "NEUTRAL")
        if (found := [s for s, row in stocks.items() if row["group"] == name])
    )
    own = f"Nifty itself {nifty}" if nifty else "Nifty's own reading is missing"
    return f"Top 7 {side} ({average:+.2f}), {own}" + (
        "" if agree is None else ", they agree" if agree else ", they differ"
    ) + f". {groups}"


def table(found: dict) -> str:
    """The reading as text, for the command line."""
    rows = [f"{'':11}{'weight':>7}{'future':>8}{'OI':>8}{'PCR':>6}  {'group':8}build-up"]
    for name, s in [*found["stocks"].items(), (INDEX, found["nifty"])]:
        cells = [
            _cell(s.get("weight"), ".2f"), _cell(s.get("future_change_percent"), "+.2f"),
            _cell(s.get("future_oi_change_percent"), "+.1f"), _cell(s.get("pcr"), ".2f"),
        ]
        rows.append(
            f"{name:11}{cells[0]:>7}{cells[1]:>8}{cells[2]:>8}{cells[3]:>6}  "
            f"{s['group'] or '-':8}{s['build_up'] or s.get('problem') or '-'}"
        )
    return "\n".join([*rows, "OI and PCR (put-call ratio) cover all expiries.", found["summary"]])


def _cell(value, form: str) -> str:
    return "-" if value is None else format(value, form)
