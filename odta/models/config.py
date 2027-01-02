from typing import Literal

from pydantic import BaseModel, Field, model_validator
import yaml

from odta.constants import (
    DEFAULT_MAX_DAILY_LOSS,
    DEFAULT_MAX_OPEN_POSITIONS,
    DEFAULT_MAX_LOTS_PER_ORDER,
    SQUARE_OFF_TIME_STR,
    PRE_MARKET_START_STR,
)


class LLMConfig(BaseModel):
    model: str  # No default - must be configured in config.yaml


class DatabaseConfig(BaseModel):
    path: str = "./data/stocks.duckdb"


class BrokerConfig(BaseModel):
    name: Literal["angel_one", "paytm_money", "indmoney"] = "angel_one"
    # Used by angel_one only
    mcp_server_path: str = "./angel-one-mcp-server"


class GuardrailsConfig(BaseModel):
    max_daily_loss: int = DEFAULT_MAX_DAILY_LOSS
    max_open_positions: int = DEFAULT_MAX_OPEN_POSITIONS
    max_lots_per_order: int = DEFAULT_MAX_LOTS_PER_ORDER
    square_off_time: str = SQUARE_OFF_TIME_STR
    pre_market_start: str = PRE_MARKET_START_STR


class NewsConfig(BaseModel):
    # nse_filings is free. google_search needs billing on the Gemini API key's project.
    source: Literal["nse_filings", "google_search"] = "nse_filings"


class NiftyConfig(BaseModel):
    """Used with universe: nifty."""

    # signals: the agent may buy only what a current signal of odta/nifty_signals.py names.
    # none: the signals are shown, and the agent buys nothing.
    entries: Literal["signals", "none"] = "signals"


class StockSignalsConfig(BaseModel):
    """Signals on the NIFTY 50 shares (odta/stock_signals.py). Shown only, nothing buys from them."""

    enabled: bool = True
    capital: float = Field(default=10_000, gt=0)  # Rs per trade, for the quantity and the costs


class MonitorConfig(BaseModel):
    """The live chart page. It runs in paper mode only."""

    enabled: bool = True
    host: str = "127.0.0.1"  # "0.0.0.0" also lets phones on the same Wi-Fi open it
    port: int = 8765
    indices: list[Literal["NIFTY 50", "NIFTY BANK"]] = ["NIFTY 50"]
    watchlist: bool = False  # also chart the stocks on the day's watchlist


class CompanionsConfig(BaseModel):
    """What main.py opens beside the agent, in paper mode with universe: nifty only."""

    chart: bool = True  # INDmoney's Nifty chart in Edge with the agent's marks
    zone_desk: bool = True  # the app with order blocks and all signals, also for the phone


class AppConfig(BaseModel):
    llm: LLMConfig
    database: DatabaseConfig = DatabaseConfig()
    broker: BrokerConfig = BrokerConfig()
    guardrails: GuardrailsConfig = GuardrailsConfig()
    monitor: MonitorConfig = MonitorConfig()
    news: NewsConfig = NewsConfig()
    # What the agent works on: F&O stocks, or only NIFTY index options (paper mode, INDmoney)
    universe: Literal["stocks", "nifty"] = "stocks"
    nifty: NiftyConfig = NiftyConfig()
    stock_signals: StockSignalsConfig = StockSignalsConfig()
    companions: CompanionsConfig = CompanionsConfig()
    mode: str = "paper"

    @model_validator(mode="after")
    def only_angel_one_can_go_live(self):
        if self.broker.name != "angel_one" and self.mode != "paper":
            raise ValueError(f"{self.broker.name} supports paper mode only. Set mode to paper.")
        return self

    @model_validator(mode="after")
    def nifty_is_for_paper_trading_only(self):
        if self.universe == "nifty" and self.mode != "paper":
            raise ValueError("universe nifty supports paper mode only: no NIFTY setup has passed.")
        if self.universe == "nifty" and self.broker.name != "indmoney":
            raise ValueError("universe nifty needs broker indmoney, which has the NIFTY options.")
        return self


def load_config(path: str = "config.yaml") -> AppConfig:
    with open(path) as f:
        data = yaml.safe_load(f)
    return AppConfig(**data)
