"""Replay the strategy on 1-minute NIFTY history."""

import logging
import math
from pathlib import Path

import pandas as pd

from odta.backtest.options import STRIKE_STEP, Costs
from odta.constants import MARKET_CLOSE, MARKET_OPEN
from odta.strategy.config import Filters, StrategyConfig
from odta.strategy.rules import (
    FLAT,
    LONG,
    SHORT,
    Bar,
    candles,
    entry_signal,
    exit_signal,
    position_size,
)

logger = logging.getLogger("odta")

MIN_SESSION_MINUTES = 120  # drops the one-hour Diwali session
OFFICIAL_CLOSE_MINUTES = 30


def load_minutes(folder: str, filename: str) -> pd.DataFrame:
    """Read every copy of filename under folder, such as NIFTY.txt or INDIAVIX.txt.

    Rows are symbol,YYYYMMDD,HH:MM,open,high,low,close with optional extra columns, and
    no header. Files in another format are skipped with a warning.
    Each time marks the END of its minute, so a full day is 09:16 to 15:30.
    """
    paths = [p for p in sorted(Path(folder).rglob("*")) if p.name.lower() == filename.lower()]
    if not paths:
        raise FileNotFoundError(f"No {filename} under {folder}")
    df = pd.concat(_read_file(p) for p in paths)
    df.index = pd.to_datetime(df.pop("date") + df.pop("time").str[:5], format="%Y%m%d%H:%M")
    return keep_sessions(df)


def keep_sessions(df: pd.DataFrame) -> pd.DataFrame:
    """Sort, drop duplicate and out-of-hours minutes, and drop very short sessions."""
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[(df.index.time > MARKET_OPEN) & (df.index.time <= MARKET_CLOSE)]
    sizes = df.groupby(df.index.date)["close"].transform("size")
    return df[sizes >= MIN_SESSION_MINUTES]


def _read_file(path: Path) -> pd.DataFrame:
    names = ["date", "time", "open", "high", "low", "close"]
    try:
        df = pd.read_csv(path, header=None, usecols=range(1, 7), dtype={1: str, 2: str})
    except ValueError as e:
        logger.warning("Skipped %s: %s", path, e)
        return pd.DataFrame(columns=names)
    return df.set_axis(names, axis=1)


def _bars(minutes: pd.DataFrame, cfg: StrategyConfig):
    for row in candles(minutes, cfg).itertuples():
        yield row.Index, Bar(row.Index.time(), *row[1:])


def spot_trades(minutes: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """The video's own test: trade the index at candle closes, before costs.

    A trade still open at the end of the day exits at the official close, which NSE
    computes from the last 30 minutes. That is what reproduces the video's figures.
    """
    closes = minutes["close"]
    official = closes.groupby(closes.index.date).tail(OFFICIAL_CLOSE_MINUTES)
    official = official.groupby(official.index.date).mean()
    trades = []
    side, entry = FLAT, None
    last_bar = None

    def close(when, price):
        trades.append((entry[0], when, side, entry[1], price, side * (price - entry[1])))

    for when, bar in _bars(minutes, cfg):
        if side and when.date() != entry[0].date():
            close(last_bar, official[last_bar.date()])
            side = FLAT
        if side and exit_signal(bar, side):
            close(when, bar.close)
            side = FLAT
        elif not side:
            side = entry_signal(bar, cfg)
            entry = (when, bar.close)
        last_bar = when
    if side:
        close(last_bar, official[last_bar.date()])
    return pd.DataFrame(trades, columns=["entry", "exit", "side", "buy", "sell", "points"])


def option_trades(
    minutes: pd.DataFrame,
    prices,
    cfg: StrategyConfig,
    costs: Costs,
    lot_size: int,
    directions: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Buy one at-the-money option per signal: a call on LONG, a put on SHORT.

    prices is ModelledPrices or TradedPrices. Orders fill one minute after the candle or
    stop that triggered them. A signal with no option price at that minute is dropped.
    directions is the result of allowed_directions, and is required if cfg has filters.
    """
    if directions is None and cfg.filters != Filters():
        raise ValueError(f"{cfg.name} has filters, so it needs daily data")
    bars = {when: bar for when, bar in _bars(minutes, cfg)}
    trades = []
    dropped = 0

    for day, session in minutes.groupby(minutes.index.date):
        allowed = _allowed_sides(directions, day)
        market = prices.for_day(day, session)
        day_pnl = 0.0
        day_trades = 0
        position = None
        pending = None  # what to do on the next minute: a side to open, or an exit reason

        for i, when in enumerate(session.index):
            now = when.to_pydatetime()
            if position and not pending and now.time() >= cfg.square_off_time:
                pending = "square_off"
            if position:
                quote = market.premium(i, position["strike"], position["side"])
                premium = position["last"] if math.isnan(quote) else quote
                position["last"] = premium
                if pending:
                    trade = _close(position, now, premium, pending, costs, lot_size)
                    trades.append(trade)
                    day_pnl += trade["net"]
                    position = pending = None
                elif premium <= position["mid"] - position["stop"]:
                    pending = "stop"
            elif pending:
                position = _open(market, i, now, pending, cfg, lot_size)
                dropped += position is None
                day_trades += position is not None
                pending = None

            bar = bars.get(when)
            if bar is None or pending:
                continue
            if position:
                if exit_signal(bar, position["side"]):
                    pending = "signal"
            elif (
                now.time() < cfg.square_off_time
                and day_pnl > -cfg.max_daily_loss
                and (cfg.max_trades_per_day is None or day_trades < cfg.max_trades_per_day)
            ):
                side = entry_signal(bar, cfg)
                pending = side if side in allowed else None

        if position:  # data ended before the square-off time
            trades.append(_close(position, now, premium, "data_end", costs, lot_size))

    if dropped:
        logger.warning("Dropped %d signals that had no option price", dropped)
    return pd.DataFrame(trades)


def _allowed_sides(directions: pd.DataFrame | None, day) -> set[int]:
    if directions is None:
        return {LONG, SHORT}
    if pd.Timestamp(day) not in directions.index:
        return set()
    row = directions.loc[pd.Timestamp(day)]
    return {side for side, column in ((LONG, "allow_long"), (SHORT, "allow_short")) if row[column]}


def _open(market, i, now, side, cfg, lot_size) -> dict | None:
    strike = round(market.spot[i] / STRIKE_STEP) * STRIKE_STEP
    mid = market.premium(i, strike, side)
    if math.isnan(mid):
        return None
    lots, stop = position_size(cfg, lot_size, mid)
    return {
        "entry": now,
        "side": side,
        "strike": strike,
        "expiry": market.expiry,
        "mid": mid,
        "last": mid,
        "lots": lots,
        "stop": stop,
    }


def _close(position, now, mid, reason, costs: Costs, lot_size) -> dict:
    quantity = position["lots"] * lot_size
    buy = position["mid"] + costs.slippage_points
    sell = max(mid - costs.slippage_points, 0.05)
    gross = (mid - position["mid"]) * quantity
    net = (sell - buy) * quantity - costs.round_trip(buy, sell, quantity)
    return {
        **{k: position[k] for k in ("entry", "side", "strike", "expiry", "lots", "stop")},
        "exit": now,
        "buy": position["mid"],
        "sell": mid,
        "reason": reason,
        "gross": gross,
        "net": net,
    }


def summarise(pnl: pd.Series) -> dict:
    """Headline statistics of a series of trade results, in trade order."""
    equity = pnl.cumsum()
    peak = equity.cummax().clip(lower=0)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    deviation = pnl.std()
    return {
        "trades": len(pnl),
        "total": pnl.sum(),
        "per_trade": pnl.mean(),
        "win_rate": len(wins) / len(pnl) if len(pnl) else float("nan"),
        "profit_factor": wins.sum() / -losses.sum() if len(losses) else float("inf"),
        "t_stat": pnl.mean() / deviation * len(pnl) ** 0.5 if deviation else float("nan"),
        "max_drawdown": (peak - equity).max(),
    }
