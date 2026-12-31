"""Write daily.csv (India VIX close, advances, declines) for the strategy filters.

python -m odta.backtest.build_daily VIX_FOLDER EQUITY_FOLDER OUTPUT_CSV
"""

import gzip
import json
import sys
from itertools import accumulate
from pathlib import Path

import pandas as pd


def read_vix(folder: str) -> pd.Series:
    """Read YYYY.json.gzip files: columns of time, open, high, low, close and volume.

    Each column runs from newest to oldest. It holds the first value, then the amount to
    subtract for each later row. Times are in milliseconds and prices in hundredths.
    """
    parts = []
    for path in sorted(Path(folder).glob("*.json.gzip")):
        columns = json.loads(gzip.decompress(path.read_bytes()))
        times, close = (list(accumulate(columns[i], lambda a, b: a - b)) for i in (0, 4))
        dates = pd.to_datetime(times, unit="ms", utc=True).tz_convert("Asia/Kolkata")
        parts.append(pd.Series(close, index=dates.tz_localize(None).normalize()) / 100)
    vix = pd.concat(parts).sort_index()
    return vix[~vix.index.duplicated()]


def read_breadth(folder: str) -> pd.DataFrame:
    """Count NSE EQ-series stocks that closed above and below their previous close."""
    columns = ["date", "series", "close", "prev_close"]
    paths = sorted(Path(folder).rglob("nse_*.parquet"))
    prices = pd.concat(pd.read_parquet(p, columns=columns) for p in paths)
    prices = prices[prices["series"] == "EQ"]
    change = prices["close"] - prices["prev_close"]
    by_day = change.groupby(pd.to_datetime(prices["date"]))
    return pd.DataFrame(
        {
            "advances": by_day.agg(lambda c: (c > 0).sum()),
            "declines": by_day.agg(lambda c: (c < 0).sum()),
        }
    )


def main() -> None:
    vix_folder, equity_folder, output = sys.argv[1:]
    daily = read_breadth(equity_folder).join(read_vix(vix_folder).rename("vix"), how="inner")
    daily.rename_axis("date").to_csv(output)


if __name__ == "__main__":
    main()
