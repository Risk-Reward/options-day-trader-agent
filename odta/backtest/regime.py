"""Label each trading day with a volatility regime, using only earlier days."""

import numpy as np
import pandas as pd

TREND = "trend"
HIGH_IV_RANGE = "high_iv_range"
LOW_IV_RANGE = "low_iv_range"

TREND_DAYS = 10
TREND_SIGMAS = 1.0
VIX_DAYS = 252


def classify_regimes(closes: pd.Series, vix: pd.Series) -> pd.DataFrame:
    """Regime and direction (1 up, -1 down) for each day in closes.

    closes and vix hold end-of-day values by date. Both are shifted by one trading day, so
    the label for a day is known before it opens. Days without enough history are left out.
    """
    returns = np.log(closes).diff()
    move = returns.rolling(TREND_DAYS).sum()
    sigmas = move / (returns.rolling(TREND_DAYS).std() * TREND_DAYS**0.5)
    high_iv = vix >= vix.rolling(VIX_DAYS).median()

    days = pd.DataFrame({"sigmas": sigmas}).join(
        pd.DataFrame(
            {"vix": vix, "high_iv": high_iv.where(vix.rolling(VIX_DAYS).count() == VIX_DAYS)}
        )
    )
    days = days.shift(1).dropna()
    days["regime"] = np.where(days["high_iv"].astype(bool), HIGH_IV_RANGE, LOW_IV_RANGE)
    days.loc[days["sigmas"].abs() >= TREND_SIGMAS, "regime"] = TREND
    days["direction"] = np.where(days["sigmas"] >= 0, 1, -1)
    return days[["regime", "direction", "sigmas", "vix"]]
