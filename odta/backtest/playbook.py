"""Backtest the regime playbook: python -m odta.backtest.playbook DATA_FOLDER [--help]"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd

from odta.backtest.engine import summarise
from odta.backtest.multileg import (
    DECISION_TIME,
    EXIT_TIME,
    STRUCTURES,
    Chain,
    holding_windows,
    simulate,
)
from odta.backtest.options import Costs
from odta.backtest.prices import _read_chain, load_daily, load_index
from odta.backtest.regime import classify_regimes

INTRADAY_MAX_LOSS = 5000.0
SPLIT_YEAR = 2024
BOOTSTRAPS = 10000


def run_expiry(job, folder: str, costs: Costs, lot_size: int) -> tuple[list, list]:
    """Every trade on one nearest expiry. job is (expiry, next expiry, windows, minutes,
    direction by day)."""
    expiry, following, windows, minutes, directions = job
    near_series = _read_chain(_path(folder, expiry))
    next_series = _read_chain(_path(folder, following)) if following else None
    trades, dropped = [], []

    def trade(structures, start: date, end: date, max_loss):
        spot = minutes[datetime.combine(start, DECISION_TIME) : datetime.combine(end, EXIT_TIME)]
        if (
            len(spot) < 3
            or spot.index[0] != datetime.combine(start, DECISION_TIME)
            or spot.index[-1] != datetime.combine(end, EXIT_TIME)
        ):
            dropped.extend((s.name, start, "index minutes missing") for s in structures)
            return
        near = Chain(near_series, spot)
        later = Chain(next_series, spot) if next_series else None
        for s in structures:
            result = simulate(
                s, near, later, spot, directions.get(start, 1), costs, lot_size, max_loss
            )
            if isinstance(result, str):
                dropped.append((s.name, start, result))
            else:
                trades.append({"day": start, "expiry": expiry, **result})

    for day in windows["days"]:
        trade([s for s in STRUCTURES if not s.weekly], day, day, INTRADAY_MAX_LOSS)
    if windows["weekly"]:
        for s in STRUCTURES:
            if s.weekly and s.start_day < len(windows["days"]) - 1:
                trade([s], windows["days"][s.start_day], expiry, None)
    return trades, dropped


def _path(folder: str, expiry: date) -> Path:
    return Path(folder, "options", "NIFTY", f"{expiry}.parquet")


def run(folder: str, regimes: pd.DataFrame, minutes: pd.DataFrame, costs: Costs, lot_size: int):
    """All trades with their regime, and the trades that could not be priced."""
    expiries = sorted(
        date.fromisoformat(p.stem) for p in _path(folder, "x").parent.glob("*.parquet")
    )
    days = sorted(set(minutes.index.date))
    directions = regimes["direction"].to_dict()
    jobs = []
    for i, expiry in enumerate(expiries):
        windows = holding_windows(days, expiries[i - 1] if i else None, expiry)
        if windows["days"]:
            following = expiries[i + 1] if i + 1 < len(expiries) else None
            first, last = windows["days"][0], windows["days"][-1]
            spot = minutes["close"][str(first) : str(last)]
            jobs.append((expiry, following, windows, spot, directions))
    with ProcessPoolExecutor() as pool:
        results = list(
            pool.map(partial(run_expiry, folder=folder, costs=costs, lot_size=lot_size), jobs)
        )
    trades = pd.DataFrame([t for ts, _ in results for t in ts])
    trades = trades.join(regimes[["regime", "direction", "vix"]], on="day")
    trades["intended"] = trades["structure"].map({s.name: s.regime for s in STRUCTURES})
    dropped = pd.DataFrame(
        [d for _, ds in results for d in ds], columns=["structure", "day", "reason"]
    )
    return trades, dropped


def interval(pnl: pd.Series, level: float, rng) -> tuple[float, float]:
    """Bootstrap interval of the mean."""
    values = pnl.to_numpy()
    means = [rng.choice(values, len(values)).mean() for _ in range(BOOTSTRAPS)]
    tail = (1 - level) / 2 * 100
    return tuple(np.percentile(means, [tail, 100 - tail]))


def scorecard(trades: pd.DataFrame) -> pd.DataFrame:
    """One row per structure: its result in the intended regime against the pass mark."""
    rng = np.random.default_rng(0)
    rows = []
    for s in STRUCTURES:
        own = trades[trades["structure"] == s.name].dropna(subset=["regime"])
        inside = own[own["regime"] == s.regime]
        years = pd.to_datetime(inside["day"]).dt.year
        stats = summarise(inside["net"])
        low, high = interval(inside["net"], 0.95, rng)
        strict_low, _ = interval(inside["net"], 1 - 0.05 / len(STRUCTURES), rng)
        first = inside.loc[years < SPLIT_YEAR, "net"].mean()
        second = inside.loc[years >= SPLIT_YEAR, "net"].mean()
        outside = own.loc[own["regime"] != s.regime, "net"].mean()
        rows.append(
            {
                "structure": s.name,
                "trades": stats["trades"],
                "gross": inside["gross"].mean(),
                "net": stats["per_trade"],
                "low95": low,
                "high95": high,
                "2021-23": first,
                "2024-26": second,
                "outside": outside,
                "win": stats["win_rate"],
                "drawdown": stats["max_drawdown"],
                "worst": inside["net"].min(),
                "pass": low > 0 and first > 0 and second > 0 and stats["per_trade"] > outside,
                "strict": strict_low > 0,
            }
        )
    return pd.DataFrame(rows).set_index("structure")


def variance_premium(trades: pd.DataFrame, minutes: pd.DataFrame) -> pd.DataFrame:
    """Implied against realised volatility from each week's entry to its exit, in % of spot.

    Implied is the straddle premium x sqrt(pi / 2) / spot. Realised uses 5-minute and
    overnight moves.
    """
    weeks = trades[trades["structure"] == "weekly_straddle"].dropna(subset=["regime"])
    closes = np.log(minutes["close"])
    realised = []
    for entry, exit_ in zip(weeks["entry"], weeks["exit"]):
        moves = closes[entry:exit_].iloc[::5].diff()
        realised.append((moves**2).sum() ** 0.5)
    weeks = weeks.assign(
        implied=weeks["straddle"] * (np.pi / 2) ** 0.5 / weeks["spot"] * 100,
        realised=np.array(realised) * 100,
    )
    weeks["implied_higher"] = weeks["implied"] > weeks["realised"]
    columns = ["implied", "realised", "implied_higher"]
    table = weeks.groupby("regime")[columns].mean()
    table.loc["all"] = weeks[columns].mean()
    return table


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest the regime playbook.")
    parser.add_argument("data", help="folder with index/, options/ and daily.csv")
    parser.add_argument("--lot-size", type=int, default=65)
    parser.add_argument("--slippage", type=float, default=0.5, help="points per leg per side")
    parser.add_argument("--save", help="write every trade to this CSV")
    args = parser.parse_args()

    minutes = load_index(args.data)
    closes = minutes["close"].groupby(minutes.index.date).last()
    vix = load_daily(args.data)["vix"].dropna()
    vix.index = vix.index.date
    regimes = classify_regimes(closes, vix)
    costs = Costs(slippage_points=args.slippage)
    trades, dropped = run(args.data, regimes, minutes, costs, args.lot_size)

    pd.set_option("display.width", 200)
    print(regimes["regime"].value_counts().to_string())
    print("\nRs per trade after costs, in the intended regime")
    print(scorecard(trades).round(2).to_string())
    print("\nRs per trade after costs, by regime")
    print(trades.pivot_table(index="structure", columns="regime", values="net").round().to_string())
    print("\nImplied and realised volatility over the week, % of spot")
    print(variance_premium(trades, minutes).round(2).to_string())
    if len(dropped):
        print("\nDropped\n" + dropped.groupby(["structure", "reason"]).size().to_string())
    if args.save:
        trades.to_csv(args.save, index=False)


if __name__ == "__main__":
    main()
