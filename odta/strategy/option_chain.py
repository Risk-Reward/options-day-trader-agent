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
        near = abs(c["strike"] - spot) <= (NEAR_STRIKES + 0.5) * STRIKE_STEP
        if not near or c["change_oi"] <= 0 or not before or not now or now == before:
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
