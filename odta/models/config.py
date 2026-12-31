from typing import Literal

from pydantic import BaseModel, model_validator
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
    name: Literal["angel_one", "paytm_money"] = "angel_one"
    # Used by angel_one only
    mcp_server_path: str = "./angel-one-mcp-server"


class GuardrailsConfig(BaseModel):
    max_daily_loss: int = DEFAULT_MAX_DAILY_LOSS
    max_open_positions: int = DEFAULT_MAX_OPEN_POSITIONS
    max_lots_per_order: int = DEFAULT_MAX_LOTS_PER_ORDER
    square_off_time: str = SQUARE_OFF_TIME_STR
    pre_market_start: str = PRE_MARKET_START_STR


class MonitorConfig(BaseModel):
    """The live chart page. It runs in paper mode only."""

    enabled: bool = True
    host: str = "127.0.0.1"  # "0.0.0.0" also lets phones on the same Wi-Fi open it
    port: int = 8765


class AppConfig(BaseModel):
    llm: LLMConfig
    database: DatabaseConfig = DatabaseConfig()
    broker: BrokerConfig = BrokerConfig()
    guardrails: GuardrailsConfig = GuardrailsConfig()
    monitor: MonitorConfig = MonitorConfig()
    mode: str = "paper"

    @model_validator(mode="after")
    def paytm_money_is_paper_only(self):
        if self.broker.name == "paytm_money" and self.mode != "paper":
            raise ValueError("paytm_money supports paper mode only. Set mode to paper.")
        return self


def load_config(path: str = "config.yaml") -> AppConfig:
    with open(path) as f:
        data = yaml.safe_load(f)
    return AppConfig(**data)
