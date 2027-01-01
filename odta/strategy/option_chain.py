"""Does the NIFTY option chain agree with a signal: for, against or mixed?

Four readings of the nearest expiry each vote up, down or neither:

    pcr         put open interest / call open interest
    oi_change   was more open interest added in puts or in calls today?
    walls       is price near the largest put strike or near the largest call strike?
    premium     with the premium change: are the new positions mostly bought or written?

The chain never creates a signal, and it does not change the tested confidence of a rule. The test
is in docs/strategies/option_chain_check.md. All limits were fixed before it ran.
"""

PCR_UP, PCR_DOWN = 1.2, 0.8
SHARE = 0.2  # of all the change, before one side counts as larger
EDGE = 1 / 3  # of the way between the two largest strikes
NEAR_STRIKES = 2  # on each side of the money, for the premium reading
STRIKE_STEP = 50
MIN_CONTRACTS = 20  # with open interest, of the 42 that 10 strikes on each side give
AGREE = 2  # net votes
TOP = 3  # strikes with the most open interest
BUILD_UPS = {  # (premium up, open interest up): name, and whether that points the option's own way
    (True, True): ("long build-up", 1),
    (False, True): ("short build-up", -1),
    (True, False): ("short covering", 1),
    (False, False): ("long unwinding", -1),
}

# The four setups' trades from 24 May 2021 to 5 August 2025 by what the chain said at the entry:
# trades, Rs per trade after costs, % won. The differences are well within chance.
EVIDENCE = {
    "for": {"trades": 403, "average": 406, "won": 44},
    "mixed": {"trades": 737, "average": 230, "won": 40},
    "against": {"trades": 157, "average": 293, "won": 34},
    "passed": False,
}


def read(contracts: list[dict], spot: float) -> dict | None:
    """The chain's numbers and votes (1 up, -1 down, 0 neither), or None if too much is missing.

    Each contract has strike, option_type, ltp, oi, change_oi (today, in the unit of oi) and
    previous_close. One with no open interest or no change is left out of what needs it.
    """
    rows = [c for c in contracts if c.get("oi")]
    calls = {c["strike"]: c["oi"] for c in rows if c["option_type"] == "CE"}
    puts = {c["strike"]: c["oi"] for c in rows if c["option_type"] == "PE"}
    above = {k: oi for k, oi in calls.items() if k >= spot}
    below = {k: oi for k, oi in puts.items() if k <= spot}
    if len(rows) < MIN_CONTRACTS or not above or not below:
        return None
    pcr = sum(puts.values()) / sum(calls.values())
    call_wall, put_wall = max(above, key=above.get), max(below, key=below.get)
    place = (spot - put_wall) / (call_wall - put_wall) if call_wall > put_wall else 0.5

    changed = [c for c in contracts if c.get("change_oi") is not None]
    added = {
        side: sum(c["change_oi"] for c in changed if c["option_type"] == side)
        for side in ("CE", "PE")
    }
    return {
        "pcr": round(pcr, 2),
        "call_wall": call_wall,
        "put_wall": put_wall,
        "call_oi_change": round(added["CE"]),
        "put_oi_change": round(added["PE"]),
        "votes": {
            "pcr": (pcr >= PCR_UP) - (pcr <= PCR_DOWN),
            "oi_change": _larger(added["PE"] - added["CE"], abs(added["PE"]) + abs(added["CE"])),
            "walls": (place < EDGE) - (place > 1 - EDGE),
            "premium": _premium_vote(changed, spot),
        },
    }


def _premium_vote(contracts: list[dict], spot: float) -> int:
    """New positions near the money. Open interest up with the premium up reads as buying, and
    with the premium down as writing. Bought calls and written puts point up."""
    up = total = 0.0
    for c in contracts:
        before, now = c.get("previous_close"), c.get("ltp")
        if not _near(c, spot) or c["change_oi"] <= 0 or not before or not now or now == before:
            continue
        bought = now > before
        up += c["change_oi"] * (1 if bought == (c["option_type"] == "CE") else -1)
        total += c["change_oi"]
    return _larger(up, total)


def _larger(difference: float, total: float) -> int:
    if not total:
        return 0
    return (difference / total > SHARE) - (difference / total < -SHARE)


def verdict(reading: dict | None, side: str) -> str:
    """for, against or mixed, for buying a CE or a PE. unknown without a reading."""
    if reading is None:
        return "unknown"
    net = sum(reading["votes"].values()) * (1 if side == "CE" else -1)
    return "for" if net >= AGREE else "against" if net <= -AGREE else "mixed"


def _near(contract: dict, spot: float) -> bool:
    return abs(contract["strike"] - spot) <= (NEAR_STRIKES + 0.5) * STRIKE_STEP


def open_interest(contracts: list[dict], spot: float) -> dict:
    """What open interest shows today, in words. It adds no vote: only read() was tested.

    The build-up compares the premiums and the open interest near the money with yesterday's.
    """
    result = {}
    for side, key, sign in (("CE", "calls", 1), ("PE", "puts", -1)):
        rows = [c for c in contracts if c["option_type"] == side and c.get("oi")]
        top = sorted(rows, key=lambda c: -c["oi"])[:TOP]
        near = [
            c for c in rows
            if _near(c, spot) and c.get("change_oi") is not None
            and c.get("ltp") and c.get("previous_close")
        ]
        premium = sum(c["ltp"] - c["previous_close"] for c in near)
        change = sum(c["change_oi"] for c in near)
        name, way = BUILD_UPS[premium > 0, change > 0] if premium and change else (None, 0)
        result[key] = {
            "build_up": name,
            "points": {1: "up", -1: "down", 0: None}[way * sign],
            "premium_change": round(premium, 2),
            "oi_change": round(change),
            "largest": [
                {"strike": c["strike"], "oi": c["oi"], "change_oi": c.get("change_oi")} for c in top
            ],
        }
    return result


def shift(first: dict, now: dict) -> dict:
    """How far the largest strikes moved since the first reading of the day."""
    moved = {k: now[k] - first[k] for k in ("put_wall", "call_wall")}
    names = {"put_wall": "support", "call_wall": "resistance"}
    parts = [
        f"{names[k]} moved from {first[k]:,.0f} to {now[k]:,.0f}" if points
        else f"{names[k]} still {now[k]:,.0f}"
        for k, points in moved.items()
    ]
    return {"since": first["time"], "support": moved["put_wall"], "resistance": moved["call_wall"],
            "summary": f"Since {first['time']}: {', '.join(parts)}"}


def view(contracts: list[dict], spot: float, all_strikes: dict | None = None) -> dict:
    """The chain check for both sides, as one more agent's answer.

    The votes use only the strikes near the money, as in the test. all_strikes has the ratio and the
    largest strikes of the whole expiry, which other sites show. It is for reading, not for voting.
    """
    reading = read(contracts, spot)
    result = {"CE": verdict(reading, "CE"), "PE": verdict(reading, "PE"), "reading": reading,
              "blocks_entries": False, "evidence": EVIDENCE,
              "open_interest": open_interest(contracts, spot), "all_strikes": all_strikes}
    if reading is None:
        return result | {"summary": "Too little open interest data to read the option chain"}
    built = [
        f"{side}: {found['build_up']} (points {found['points']})"
        for side, found in result["open_interest"].items() if found["build_up"]
    ]
    near = len({c["strike"] for c in contracts})
    whole = "" if not all_strikes else (
        f" Whole expiry: PCR {all_strikes['pcr']:.2f}, largest put OI "
        f"{all_strikes['largest_put_strike']:,.0f}, largest call OI "
        f"{all_strikes['largest_call_strike']:,.0f}."
    )
    return result | {"summary": (
        f"Call: {result['CE']}, put: {result['PE']}.{whole} Nearest {near} strikes: PCR "
        f"{reading['pcr']:.2f}, largest put OI {reading['put_wall']:,.0f}, largest call OI "
        f"{reading['call_wall']:,.0f}"
        + "".join(f". {text.capitalize()}" for text in built)
    )}
