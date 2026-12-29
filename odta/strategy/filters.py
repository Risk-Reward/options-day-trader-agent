"""Which directions a day may trade, from data known before its open."""

import pandas as pd

from odta.strategy.config import Filters

DIRECTIONS = ["allow_long", "allow_short"]


def allowed_directions(daily: pd.DataFrame, filters: Filters) -> pd.DataFrame:
    """Return allow_long and allow_short for each trading day in daily.

    daily has one row per trading day with vix (close), advances and declines. Each row of
    the result uses only the rows before it. A day without enough history may not trade.
    """
    calm = pd.Series(True, index=daily.index)
    if filters.vix_average_days:
        average = daily["vix"].rolling(filters.vix_average_days).mean()
        calm = daily["vix"] < average
    long = short = calm
    if filters.breadth_direction:
        rising = daily["advances"] > daily["declines"]
        long, short = calm & rising, calm & ~rising
    result = pd.DataFrame({"allow_long": long, "allow_short": short})
    return result.shift(1, fill_value=False)
