"""Where the backtest gets option premiums: a pricing model, or traded prices."""

from datetime import date
from pathlib import Path

import pandas as pd

from odta.backtest.engine import keep_sessions
from odta.backtest.options import expiry_for, option_price, years_to_expiry
from odta.strategy.rules import LONG

STALE_MINUTES = 5


class ModelledPrices:
    """Black-Scholes premiums, with volatility = India VIX x iv_ratio.

    The index is rescaled so that each day opens at reference_spot. That puts all years
    on today's contract size, premium level and charges.
    """

    def __init__(
        self,
        vix: pd.DataFrame,
        days: list[date],
        min_days_to_expiry: int,
        iv_ratio: float,
        reference_spot: float,
    ):
        self._vol = vix["close"] * iv_ratio / 100
        self._days = days
        self._min_days = min_days_to_expiry
        self._reference_spot = reference_spot

    def for_day(self, day: date, session: pd.DataFrame) -> "_ModelledDay":
        spot = session["close"] * self._reference_spot / session["open"].iloc[0]
        vol = self._vol.reindex(session.index, method="ffill")
        return _ModelledDay(spot, vol, expiry_for(day, self._min_days, self._days))


class _ModelledDay:
    def __init__(self, spot: pd.Series, vol: pd.Series, expiry: date):
        self.spot = spot.to_numpy()
        self.expiry = expiry
        self._vol = vol.to_numpy()
        self._times = spot.index.to_pydatetime()

    def premium(self, i: int, strike: int, side: int) -> float:
        years = years_to_expiry(self._times[i], self.expiry)
        return option_price(self.spot[i], strike, years, self._vol[i], side == LONG)


class TradedPrices:
    """Last traded premiums from options/NIFTY/YYYY-MM-DD.parquet, one file per expiry."""

    def __init__(self, folder: str, min_days_to_expiry: int):
        files = sorted(Path(folder, "options", "NIFTY").glob("*.parquet"))
        self._files = {date.fromisoformat(f.stem): f for f in files}
        self._min_days = min_days_to_expiry
        self._expiry = None
        self._chain = None

    def for_day(self, day: date, session: pd.DataFrame) -> "_TradedDay":
        expiry = next((e for e in self._files if (e - day).days >= self._min_days), None)
        if expiry != self._expiry:
            self._expiry = expiry
            self._chain = _read_chain(self._files[expiry]) if expiry else {}
        return _TradedDay(session, self._chain, expiry)


class _TradedDay:
    def __init__(self, session: pd.DataFrame, chain: dict, expiry: date | None):
        self.spot = session["close"].to_numpy()
        self.expiry = expiry
        self._index = session.index
        self._chain = chain
        self._series = {}

    def premium(self, i: int, strike: int, side: int) -> float:
        """Last traded price, or NaN if the option has not traded for STALE_MINUTES."""
        key = (strike, "CE" if side == LONG else "PE")
        if key not in self._series:
            traded = self._chain.get(key, pd.Series(dtype=float, index=self._index[:0]))
            quotes = traded.reindex(self._index).ffill(limit=STALE_MINUTES)
            self._series[key] = quotes.to_numpy()
        return self._series[key][i]


def load_index(folder: str) -> pd.DataFrame:
    """Read index/NIFTY.parquet."""
    df = pd.read_parquet(
        Path(folder, "index", "NIFTY.parquet"),
        columns=["timestamp", "open", "high", "low", "close"],
    )
    return keep_sessions(_stamp_minute_end(df))


def load_daily(folder: str) -> pd.DataFrame:
    """Read daily.csv: date, vix (India VIX close), advances, declines. One row per trading day."""
    return pd.read_csv(Path(folder, "daily.csv"), index_col="date", parse_dates=True).sort_index()


def _read_chain(path: Path) -> dict:
    df = pd.read_parquet(path, columns=["timestamp", "strike", "option_type", "close"])
    df = _stamp_minute_end(df)
    df = df.set_index([df["strike"].astype(int), "option_type"], append=True)["close"]
    df = df[~df.index.duplicated(keep="last")]
    return {key: g.droplevel([1, 2]) for key, g in df.groupby(level=[1, 2])}


def _stamp_minute_end(df: pd.DataFrame) -> pd.DataFrame:
    """These files stamp the START of each minute, in IST. The strategy uses the end."""
    df.index = pd.DatetimeIndex(df.pop("timestamp")).tz_localize(None) + pd.Timedelta(minutes=1)
    return df
