"""Replay the strategy on 1-minute NIFTY and India VIX history."""

import logging
from datetime import datetime, time
from pathlib import Path

import pandas as pd

from odta.backtest.options import (
    STRIKE_STEP,
    Costs,
    expiry_for,
    option_price,
    years_to_expiry,
)
from odta.constants import MARKET_CLOSE, MARKET_OPEN
from odta.strategy.config import StrategyConfig
from odta.strategy.rules import (
    FLAT,
    LONG,
    Bar,
    add_indicators,
    entry_signal,
    exit_signal,
    position_size,
    resample,
)

logger = logging.getLogger("odta")

MIN_SESSION_MINUTES = 120  # drops the one-hour Diwali session
OFFICIAL_CLOSE_FROM = time(15, 0)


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
    frame = add_indicators(resample(minutes, cfg.bar_minutes), cfg)
    for row in frame.itertuples():
        yield row.Index, Bar(row.Index.time(), *row[1:])


def spot_trades(minutes: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """The video's own test: trade the index at candle closes, before costs.

    A trade still open at the end of the day exits at the official close, which NSE
    computes from the last 30 minutes. That is what reproduces the video's figures.
    """
    closes = minutes["close"]
    official = closes[closes.index.time > OFFICIAL_CLOSE_FROM]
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
    vix: pd.DataFrame,
    cfg: StrategyConfig,
    costs: Costs,
    lot_size: int,
    iv_ratio: float,
    reference_spot: float,
) -> pd.DataFrame:
    """Buy one at-the-money option per signal: a call on LONG, a put on SHORT.

    Premiums are modelled (Black-Scholes, volatility = India VIX x iv_ratio), not traded
    prices. The index is rescaled so that each day opens at reference_spot. That puts all
    years on today's contract size, premium level and charges.

    Orders fill one minute after the candle or stop that triggered them.
    """
    bars = {when: bar for when, bar in _bars(minutes, cfg)}
    vix_close = vix["close"].reindex(minutes.index, method="ffill")
    days = sorted(set(minutes.index.date))
    trades = []

    for day, session in minutes.groupby(minutes.index.date):
        vols = vix_close.loc[session.index] * iv_ratio / 100
        scale = reference_spot / session["open"].iloc[0]
        expiry = expiry_for(day, cfg.min_days_to_expiry, days)
        day_pnl = 0.0
        position = None
        pending = None  # what to do on the next minute: a side to open, or an exit reason

        for when, spot, vol in zip(session.index, session["close"] * scale, vols):
            now = when.to_pydatetime()
            if position and not pending and now.time() >= cfg.square_off_time:
                pending = "square_off"
            if position:
                premium = _premium(spot, position, now, expiry, vol)
                if pending:
                    trade = _close(position, now, premium, pending, costs, lot_size)
                    trades.append(trade)
                    day_pnl += trade["net"]
                    position = pending = None
                elif premium <= position["mid"] - position["stop"]:
                    pending = "stop"
            elif pending:
                position = _open(now, spot, pending, expiry, vol, cfg, lot_size)
                pending = None

            bar = bars.get(when)
            if bar is None or pending:
                continue
            if position:
                if exit_signal(bar, position["side"]):
                    pending = "signal"
            elif now.time() < cfg.square_off_time and day_pnl > -cfg.max_daily_loss:
                pending = entry_signal(bar, cfg) or None

        if position:  # data ended before the square-off time
            trades.append(_close(position, now, premium, "data_end", costs, lot_size))

    return pd.DataFrame(trades)


def _premium(spot, position, now: datetime, expiry, vol) -> float:
    years = years_to_expiry(now, expiry)
    return option_price(spot, position["strike"], years, vol, position["side"] == LONG)


def _open(now, spot, side, expiry, vol, cfg, lot_size) -> dict:
    position = {
        "entry": now,
        "side": side,
        "strike": round(spot / STRIKE_STEP) * STRIKE_STEP,
        "expiry": expiry,
    }
    position["mid"] = _premium(spot, position, now, expiry, vol)
    position["lots"], position["stop"] = position_size(cfg, lot_size, position["mid"])
    return position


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
