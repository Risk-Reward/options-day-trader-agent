"""Backtest option structures with several legs on traded 1-minute prices."""

from dataclasses import dataclass
from datetime import date, time

import numpy as np
import pandas as pd

from odta.backtest.options import STRIKE_STEP, Costs
from odta.backtest.prices import STALE_MINUTES
from odta.backtest.regime import HIGH_IV_RANGE, LOW_IV_RANGE, TREND

DECISION_TIME = time(9, 30)
EXIT_TIME = time(15, 0)
MAX_DAYS_TO_EXPIRY = 8  # a longer gap means the nearest weekly expiry is missing from the data


@dataclass(frozen=True)
class Leg:
    kind: str  # CE or PE
    side: int  # 1 buy, -1 sell
    width: float = 0.0  # distance out of the money, in at-the-money straddle premiums
    next_expiry: bool = False


@dataclass(frozen=True)
class Structure:
    name: str
    legs: tuple[Leg, ...]
    weekly: bool
    regime: str  # where the playbook says to use it
    directional: bool = False  # legs are for an up move; a down move swaps calls and puts
    start_day: int = 0  # weekly trades: trading days to wait after the previous expiry


def _pair(side: int, width: float = 0.0, next_expiry: bool = False) -> tuple[Leg, Leg]:
    return Leg("CE", side, width, next_expiry), Leg("PE", side, width, next_expiry)


FLY = _pair(-1) + _pair(1, 1.0)
CONDOR = _pair(-1, 1.0) + _pair(1, 1.5)

STRUCTURES = (
    Structure("intraday_fly", FLY, False, HIGH_IV_RANGE),
    Structure("intraday_condor", CONDOR, False, HIGH_IV_RANGE),
    Structure("weekly_fly", FLY, True, HIGH_IV_RANGE),
    Structure("weekly_condor", CONDOR, True, HIGH_IV_RANGE),
    Structure("intraday_straddle", _pair(1), False, LOW_IV_RANGE),
    Structure("weekly_straddle", _pair(1), True, LOW_IV_RANGE),
    # The data for the next expiry starts on the second day of the week.
    Structure(
        "weekly_calendar",
        _pair(-1) + _pair(1, next_expiry=True),
        True,
        LOW_IV_RANGE,
        start_day=1,
    ),
    Structure("weekly_debit_spread", (Leg("CE", 1), Leg("CE", -1, 1.0)), True, TREND, True),
)


class Chain:
    """Prices of one expiry's options over a run of index minutes.

    series maps (strike, "CE" or "PE") to traded prices by minute.
    """

    def __init__(self, series: dict, spot: pd.Series):
        self._series = series
        self._spot = spot
        self._cache = {}

    def quotes(self, strike: int, kind: str) -> np.ndarray:
        """Last traded price, or NaN if the option has not traded for STALE_MINUTES."""
        key = (strike, kind)
        if key not in self._cache:
            traded = self._series.get(key, pd.Series(dtype=float, index=self._spot.index[:0]))
            last = traded.reindex(self._spot.index).ffill(limit=STALE_MINUTES)
            self._cache[key] = last.to_numpy()
        return self._cache[key]

    def intrinsic(self, strike: int, kind: str) -> np.ndarray:
        sign = 1 if kind == "CE" else -1
        return np.maximum(sign * (self._spot.to_numpy() - strike), 0.0)


def pick_strikes(structure: Structure, spot: float, straddle: float, direction: int) -> list:
    """(strike, kind, side, next_expiry) for each leg. Wings are at least one strike apart."""
    atm = round(spot / STRIKE_STEP) * STRIKE_STEP
    widths = sorted({leg.width for leg in structure.legs})
    distance = {}
    for width in widths:
        steps = round(width * straddle / STRIKE_STEP)
        if width and distance:
            steps = max(steps, max(distance.values()) // STRIKE_STEP + 1)
        distance[width] = steps * STRIKE_STEP
    picked = []
    for leg in structure.legs:
        kind = leg.kind
        if structure.directional and direction < 0:
            kind = "PE" if kind == "CE" else "CE"
        offset = distance[leg.width] * (1 if kind == "CE" else -1)
        picked.append((atm + offset, kind, leg.side, leg.next_expiry))
    return picked


def simulate(
    structure: Structure,
    near: Chain,
    following: Chain | None,
    spot: pd.Series,
    direction: int,
    costs: Costs,
    lot_size: int,
    max_loss: float | None,
) -> dict | str:
    """Trade the structure once: decide on the first minute of spot, exit on the last.

    Orders fill one minute after the decision. max_loss closes the trade, also one minute
    later, once the open loss reaches it. Returns the trade, or the reason it was dropped.
    """
    atm = round(spot.iloc[0] / STRIKE_STEP) * STRIKE_STEP
    straddle = near.quotes(atm, "CE")[0] + near.quotes(atm, "PE")[0]
    if np.isnan(straddle):
        return "no straddle price"

    legs = pick_strikes(structure, spot.iloc[0], straddle, direction)
    values = []
    estimated = np.zeros(len(spot), dtype=bool)
    for strike, kind, side, next_expiry in legs:
        chain = following if next_expiry else near
        if chain is None:
            return "no next expiry"
        quotes = chain.quotes(strike, kind)
        if np.isnan(quotes[1]):
            return "no entry price"
        # An option that has stopped trading is valued at intrinsic, or at its last price if
        # that is worse for us.
        stale = np.isnan(quotes)
        floor = chain.intrinsic(strike, kind)
        if side < 0:
            floor = np.maximum(floor, pd.Series(quotes).ffill().to_numpy())
        values.append(np.where(stale, floor, quotes))
        estimated |= stale

    sides = np.array([leg[2] for leg in legs])
    prices = np.array(values)
    open_pnl = (sides[:, None] * (prices - prices[:, [1]])).sum(axis=0) * lot_size
    open_pnl[0] = 0.0
    last = len(spot) - 1
    reason = "time"
    if max_loss is not None:
        breaches = np.flatnonzero(open_pnl[:last] <= -max_loss)
        if len(breaches):
            last, reason = breaches[0] + 1, "stop"

    entry, exit_ = prices[:, 1], prices[:, last]
    slip = costs.slippage_points
    buys = np.where(sides > 0, entry, exit_) + slip
    sells = np.maximum(np.where(sides > 0, exit_, entry) - slip, 0.05)
    charges = sum(costs.round_trip(b, s, lot_size) for b, s in zip(buys, sells))
    day_ends = open_pnl[: last + 1][_last_minute_of_day(spot.index[: last + 1])]
    return {
        "structure": structure.name,
        "entry": spot.index[1],
        "exit": spot.index[last],
        "spot": spot.iloc[0],
        "straddle": straddle,
        "legs": " ".join(f"{side:+d}{strike}{kind}" for strike, kind, side, _ in legs),
        "premium": float((sides * entry).sum()),  # positive is paid, negative is received
        "reason": reason,
        "estimated_exit": bool(estimated[last]),
        "gross": float(open_pnl[last]),
        "net": float((sells - buys).sum() * lot_size - charges),
        "worst_open": float(open_pnl[: last + 1].min()),
        "worst_day": float(np.diff(day_ends, prepend=0.0).min()),
    }


def _last_minute_of_day(index: pd.DatetimeIndex) -> np.ndarray:
    days = index.normalize()
    return np.append(days[1:] != days[:-1], True)


def holding_windows(days: list[date], previous: date | None, expiry: date) -> dict:
    """Days on which expiry is the nearest one, and whether they form a complete week.

    days must be sorted trading days. previous is the expiry before this one.
    """
    near = [
        d
        for d in days
        if (previous is None or d > previous)
        and d <= expiry
        and (expiry - d).days <= MAX_DAYS_TO_EXPIRY
    ]
    # The first file has no previous expiry, so where its week starts is unknown.
    complete = previous is not None and len(near) > 1 and near[-1] == expiry
    if complete:
        first_day = next(d for d in days if d > previous)
        complete = near[0] == first_day
    return {"days": near, "weekly": complete}
