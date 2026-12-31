import gzip
import json
from datetime import date, datetime, time

import numpy as np
import pandas as pd
import pytest

from odta.backtest.build_daily import read_vix
from odta.backtest.engine import load_minutes, option_trades, spot_trades, summarise
from odta.backtest.options import Costs, expiry_for, option_price, years_to_expiry
from odta.backtest.prices import ModelledPrices, TradedPrices, load_index
from odta.strategy.config import Filters, load_strategy

CFG = load_strategy("strategies/nifty_bollinger_breakout.yaml")
FREE = Costs(
    brokerage_per_order=0, stt_sell=0, exchange=0, sebi=0, stamp_buy=0, gst=0, slippage_points=0
)


def flat_day(day):
    index = pd.date_range(f"{day} 09:16", f"{day} 15:30", freq="min")
    return 24000 + pd.Series(np.where(np.arange(len(index)) % 2, 1.0, -1.0), index=index)


def session(breakout, after):
    """A flat day to warm up the averages, then a day that breaks out from 12:00 to 12:05
    by breakout points and drifts by after points over the next two hours."""
    today = flat_day("2022-01-04")
    minute = np.arange(len(today)) - 164  # minutes since 12:00
    today = today.where(minute <= 0, 24000.0)
    today += np.clip(minute / 5, 0, 1) * breakout + np.clip((minute - 5) / 120, 0, 1) * after
    close = pd.concat([flat_day("2022-01-03"), today])
    open_ = close.shift(1, fill_value=24000.0)
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close),
            "low": np.minimum(open_, close),
            "close": close,
        }
    )


def run(minutes, cfg=CFG, costs=FREE):
    days = sorted(set(minutes.index.date))
    prices = ModelledPrices(minutes.assign(close=15.0), days, 1, 1.0, 24000)
    return option_trades(minutes, prices, cfg, costs, 65)


def test_breakout_buys_a_call_one_minute_after_the_candle_and_squares_off():
    trades = run(session(40, 200))
    assert len(trades) == 1
    trade = trades.iloc[0]
    assert (trade.side, trade.reason) == (1, "square_off")
    assert trade.entry.time() == time(12, 6)
    assert trade.exit.time() == time(15, 0)
    assert trade.gross > 0


def test_breakdown_buys_a_put():
    trade = run(session(-40, -200)).iloc[0]
    assert trade.side == -1
    assert trade.gross > 0


def test_stop_closes_the_trade():
    # A spike down inside one candle: the exit average only sees closed candles.
    minutes = session(40, 0)
    minutes.loc["2022-01-04 12:12":"2022-01-04 12:14", "close"] -= 200
    trade = run(minutes).iloc[0]
    assert (trade.reason, trade.exit.time()) == ("stop", time(12, 13))
    assert trade.gross <= -2500


def test_no_new_entry_after_the_daily_loss_limit():
    minutes = session(40, -600)
    loose = run(minutes, CFG.model_copy(update={"max_daily_loss": 1e9}))
    tight = run(minutes, CFG.model_copy(update={"max_daily_loss": 1}))
    assert loose.iloc[0].net < 0
    assert len(tight) == 1 < len(loose)


def test_costs_reduce_the_result_by_charges_and_slippage():
    minutes = session(40, 200)
    free, paid = run(minutes).iloc[0], run(minutes, costs=Costs()).iloc[0]
    charges = Costs().round_trip(paid.buy + 0.5, paid.sell - 0.5, 65)
    assert free.net == pytest.approx(free.gross)
    assert paid.gross - paid.net == pytest.approx(charges + 2 * 0.5 * 65)


def test_round_trip_charges_worked_by_hand():
    # Buy 100, sell 120, 65 units: turnover 14,300
    exchange_and_sebi = 14300 * (0.0003553 + 0.000001)
    expected = (40 + exchange_and_sebi) * 1.18 + 7800 * 0.0015 + 6500 * 0.00003
    assert Costs().round_trip(100, 120, 65) == pytest.approx(expected)


def test_spot_trade_open_at_the_end_exits_at_the_last_half_hour_average():
    minutes = session(40, 200)
    trade = spot_trades(minutes, CFG).iloc[0]
    last_half_hour = minutes.loc["2022-01-04 15:01":, "close"]
    assert trade.sell == pytest.approx(last_half_hour.mean())


def test_expiry_skips_expiry_day_and_moves_before_a_holiday():
    days = [d.date() for d in pd.bdate_range("2022-01-03", "2022-02-28")]
    assert expiry_for(date(2022, 1, 3), 1, days) == date(2022, 1, 4)
    assert expiry_for(date(2022, 1, 4), 1, days) == date(2022, 1, 11)
    days.remove(date(2022, 1, 11))
    assert expiry_for(date(2022, 1, 5), 1, days) == date(2022, 1, 10)
    assert expiry_for(date(2022, 1, 10), 1, days) == date(2022, 1, 18)


def test_put_call_parity():
    years = years_to_expiry(datetime(2022, 1, 3, 12), date(2022, 1, 11))
    call = option_price(24010, 24000, years, 0.15, True)
    put = option_price(24010, 24000, years, 0.15, False)
    assert call - put == pytest.approx(24010 - 24000 * np.exp(-0.065 * years))


def test_drawdown_counts_an_opening_loss():
    assert summarise(pd.Series([-100.0, 50.0, -80.0]))["max_drawdown"] == 130


def test_loader_reads_files_in_subfolders_and_drops_short_sessions(tmp_path):
    def rows(day, minutes):
        times = pd.date_range(f"{day} 09:08", periods=minutes, freq="min")
        return "".join(f"NIFTY,{t:%Y%m%d,%H:%M},1,1,1,1,0,0\n" for t in times)

    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "NIFTY.txt").write_text(rows("2022-01-03", 300))
    (tmp_path / "NIFTY.txt").write_text(rows("2022-10-24", 60))
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "nifty.TXT").write_text("20220105 091659;1;1;1;1;1\n")  # skipped
    loaded = load_minutes(str(tmp_path), "NIFTY.txt")
    assert set(loaded.index.date) == {date(2022, 1, 3)}
    assert loaded.index[0].time() == time(9, 16)


def write_parquet(folder, minutes, premium_at):
    """Write files in the traded-price layout, which stamps the start of each minute."""
    pytest.importorskip("pyarrow")
    start = (minutes.index - pd.Timedelta(minutes=1)).tz_localize("Asia/Kolkata")
    (folder / "index").mkdir()
    (folder / "options" / "NIFTY").mkdir(parents=True)
    minutes.assign(timestamp=start).to_parquet(folder / "index" / "NIFTY.parquet", index=False)
    chain = pd.DataFrame(
        {
            "timestamp": start,
            "strike": 24050.0,
            "option_type": "CE",
            "close": [premium_at(t) for t in minutes.index],
        }
    ).dropna()
    for expiry in ("2022-01-04", "2022-01-11"):
        scale = 1 if expiry == "2022-01-11" else 1000  # the expiry-day file must not be used
        chain.assign(close=chain["close"] * scale).to_parquet(
            folder / "options" / "NIFTY" / f"{expiry}.parquet", index=False
        )


def run_traded(folder):
    return option_trades(load_index(folder), TradedPrices(folder, 1), CFG, FREE, 65)


def test_traded_prices_fill_at_the_minute_after_the_signal(tmp_path):
    write_parquet(tmp_path, session(40, 200), lambda t: 100 + t.hour + t.minute / 100)
    trade = run_traded(tmp_path).iloc[0]
    assert trade.entry.time() == time(12, 6)
    assert (trade.buy, trade.sell) == pytest.approx((112.06, 115.00))


def test_signal_without_a_recent_option_price_is_dropped(tmp_path):
    early = time(11, 55)
    write_parquet(tmp_path, session(40, 200), lambda t: 100.0 if t.time() < early else np.nan)
    assert run_traded(tmp_path).empty


def test_held_option_that_stops_trading_exits_at_its_last_price(tmp_path):
    write_parquet(
        tmp_path,
        session(40, 200),
        lambda t: 100.0 + t.minute if t.time() <= time(12, 30) else np.nan,
    )
    trade = run_traded(tmp_path).iloc[0]
    assert (trade.buy, trade.sell) == (106, 130)


def test_filters_need_daily_data_and_block_the_other_direction():
    cfg = CFG.model_copy(update={"filters": Filters(breadth_direction=True)})
    minutes = session(40, 200)
    with pytest.raises(ValueError):
        run(minutes, cfg)
    prices = ModelledPrices(
        minutes.assign(close=15.0), sorted(set(minutes.index.date)), 1, 1, 24000
    )
    for long in (True, False):
        directions = pd.DataFrame(
            {"allow_long": [long], "allow_short": [not long]}, index=[pd.Timestamp("2022-01-04")]
        )
        trades = option_trades(minutes, prices, cfg, FREE, 65, directions)
        assert len(trades) == (1 if long else 0)


def test_trade_limit_per_day():
    minutes = session(40, -300)
    once = run(minutes, CFG.model_copy(update={"max_trades_per_day": 1}))
    assert len(once) == 1 < len(run(minutes))


def test_vix_files_decode_from_newest_to_oldest(tmp_path):
    day = 86_400_000
    newest = int(pd.Timestamp("2022-01-05 09:15", tz="Asia/Kolkata").timestamp() * 1000)
    unused = [0, 0, 0]
    columns = [[newest, day, day], unused, unused, unused, [1500, 100, -50], unused]
    (tmp_path / "2022.json.gzip").write_bytes(gzip.compress(json.dumps(columns).encode()))
    vix = read_vix(str(tmp_path))
    assert vix.to_dict() == {
        pd.Timestamp("2022-01-03"): 14.5,
        pd.Timestamp("2022-01-04"): 14.0,
        pd.Timestamp("2022-01-05"): 15.0,
    }
