"""Option pricing, expiry dates and trading costs for the backtest."""

import math
from bisect import bisect_left
from datetime import date, datetime, time, timedelta

from pydantic import BaseModel

STRIKE_STEP = 50
RISK_FREE_RATE = 0.065
TUESDAY = 1
YEAR_SECONDS = 365 * 24 * 3600


class Costs(BaseModel):
    """NSE index option charges in force in December 2026, as fractions of premium value."""

    brokerage_per_order: float = 20.0
    stt_sell: float = 0.0015
    exchange: float = 0.0003553
    sebi: float = 0.000001
    stamp_buy: float = 0.00003
    gst: float = 0.18
    slippage_points: float = 0.5  # per side; an assumption, not a tariff

    def round_trip(self, buy: float, sell: float, quantity: int) -> float:
        """Rs charged on one buy and one sell. Slippage is not included."""
        turnover = (buy + sell) * quantity
        taxable = 2 * self.brokerage_per_order + turnover * (self.exchange + self.sebi)
        return (
            taxable * (1 + self.gst)
            + sell * quantity * self.stt_sell
            + buy * quantity * self.stamp_buy
        )


def expiry_for(day: date, min_days: int, trading_days: list[date]) -> date:
    """Nearest weekly NIFTY expiry at least min_days away, on today's Tuesday calendar.

    Weekly options began in February 2019 and expired on Thursdays until August 2025.
    Applying today's calendar to every year keeps the results comparable.

    When the Tuesday is a holiday, expiry moves to the previous trading day.
    trading_days must be sorted; past its end, Tuesdays are assumed to be open.
    """
    tuesday = day + timedelta((TUESDAY - day.weekday()) % 7)
    while True:
        expiry = tuesday
        if tuesday <= trading_days[-1]:
            i = bisect_left(trading_days, tuesday)
            if trading_days[i] != tuesday:
                expiry = trading_days[i - 1]
        if (expiry - day).days >= min_days:
            return expiry
        tuesday += timedelta(7)


def years_to_expiry(now: datetime, expiry: date) -> float:
    seconds = (datetime.combine(expiry, time(15, 30)) - now).total_seconds()
    return max(seconds, 60.0) / YEAR_SECONDS


def option_price(spot: float, strike: float, years: float, vol: float, is_call: bool) -> float:
    """Black-Scholes price of a European index option."""
    sd = vol * math.sqrt(years)
    d1 = (math.log(spot / strike) + (RISK_FREE_RATE + vol * vol / 2) * years) / sd
    sign = 1 if is_call else -1
    discounted = strike * math.exp(-RISK_FREE_RATE * years)
    return sign * (spot * _cdf(sign * d1) - discounted * _cdf(sign * (d1 - sd)))


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))
