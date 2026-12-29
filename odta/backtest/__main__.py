"""Backtest a strategy file: python -m odta.backtest DATA_FOLDER [--help]"""

import argparse

import pandas as pd

from odta.backtest.engine import load_minutes, option_trades, spot_trades, summarise
from odta.backtest.options import Costs
from odta.strategy.config import load_strategy


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest a strategy as option buying.")
    parser.add_argument("data", help="folder holding NIFTY.txt and INDIAVIX.txt files")
    parser.add_argument("--strategy", default="strategies/nifty_bollinger_breakout.yaml")
    parser.add_argument("--lot-size", type=int, default=65)
    parser.add_argument("--slippage", type=float, default=0.5, help="premium points per side")
    parser.add_argument("--iv-ratio", type=float, default=0.93, help="option IV / India VIX")
    parser.add_argument("--reference-spot", type=float, default=24000)
    parser.add_argument(
        "--split", default="2020-01-01", help="first day the strategy's author tested on"
    )
    args = parser.parse_args()

    cfg = load_strategy(args.strategy)
    nifty = load_minutes(args.data, "NIFTY.txt")
    vix = load_minutes(args.data, "INDIAVIX.txt")
    trades = option_trades(
        nifty,
        vix,
        cfg,
        Costs(slippage_points=args.slippage),
        args.lot_size,
        args.iv_ratio,
        args.reference_spot,
    )

    unseen = trades["entry"] < args.split
    table = pd.DataFrame(
        {
            f"before {args.split}": summarise(trades.loc[unseen, "net"]),
            f"from {args.split}": summarise(trades.loc[~unseen, "net"]),
        }
    )
    print(f"{cfg.name}: Rs after costs, modelled premiums\n{table.round(2).to_string()}\n")

    points = spot_trades(nifty, cfg)
    by_year = pd.DataFrame(
        {
            "option trades": trades.groupby(trades["entry"].dt.year).size(),
            "option net Rs": trades.groupby(trades["entry"].dt.year)["net"].sum().round(),
            "index points": points.groupby(points["entry"].dt.year)["points"].sum().round(),
        }
    )
    print(by_year.to_string())


if __name__ == "__main__":
    main()
