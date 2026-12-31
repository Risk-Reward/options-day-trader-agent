"""Backtest a strategy file: python -m odta.backtest DATA_FOLDER [--help]"""

import argparse

import pandas as pd

from odta.backtest.engine import load_minutes, option_trades, spot_trades, summarise
from odta.backtest.options import Costs
from odta.backtest.prices import ModelledPrices, TradedPrices, load_daily, load_index
from odta.strategy.config import Filters, load_strategy
from odta.strategy.filters import allowed_directions


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest a strategy as option buying.")
    parser.add_argument("data", help="data folder; see docs/strategies")
    parser.add_argument(
        "--modelled",
        action="store_true",
        help="data holds NIFTY.txt and INDIAVIX.txt files: model the premiums from India VIX. "
        "By default, data holds index/ and options/ parquet files with traded prices.",
    )
    parser.add_argument("--strategy", default="strategies/nifty_bollinger_breakout.yaml")
    parser.add_argument("--lot-size", type=int, default=65)
    parser.add_argument("--slippage", type=float, default=0.5, help="premium points per side")
    parser.add_argument("--iv-ratio", type=float, default=0.93, help="option IV / India VIX")
    parser.add_argument("--reference-spot", type=float, default=24000)
    parser.add_argument("--split", default="2024-01-01", help="report the periods either side")
    args = parser.parse_args()

    cfg = load_strategy(args.strategy)
    if args.modelled:
        nifty = load_minutes(args.data, "NIFTY.txt")
        prices = ModelledPrices(
            load_minutes(args.data, "INDIAVIX.txt"),
            sorted(set(nifty.index.date)),
            cfg.min_days_to_expiry,
            args.iv_ratio,
            args.reference_spot,
        )
    else:
        nifty = load_index(args.data)
        prices = TradedPrices(args.data, cfg.min_days_to_expiry)

    filtered = cfg.filters != Filters()
    directions = allowed_directions(load_daily(args.data), cfg.filters) if filtered else None
    trades = option_trades(
        nifty, prices, cfg, Costs(slippage_points=args.slippage), args.lot_size, directions
    )
    print(f"{cfg.name}: Rs after costs, {'modelled' if args.modelled else 'traded'} premiums")
    early = trades["entry"] < args.split
    for label, part in (
        (f"before {args.split}", trades[early]),
        (f"from {args.split}", trades[~early]),
    ):
        if len(part):
            print(f"\n{label}\n{pd.Series(summarise(part['net'])).round(2).to_string()}")

    by_year = pd.DataFrame(
        {
            "trades": trades.groupby(trades["entry"].dt.year).size(),
            "net Rs": trades.groupby(trades["entry"].dt.year)["net"].sum().round(),
        }
    )
    if not filtered and cfg.max_trades_per_day is None:  # spot_trades applies neither
        points = spot_trades(nifty, cfg)
        by_year["index points"] = points.groupby(points["entry"].dt.year)["points"].sum().round()
    print("\n" + by_year.to_string())


if __name__ == "__main__":
    main()
