from datetime import time
from typing import Annotated

import yaml
from pydantic import BaseModel, BeforeValidator, Field

from odta.constants import parse_time_str


def _to_time(value):
    return parse_time_str(value) if isinstance(value, str) else value


ClockTime = Annotated[time, BeforeValidator(_to_time)]


class StrategyConfig(BaseModel, extra="forbid"):
    """Fixed rules of the Bollinger breakout strategy. See strategies/*.yaml."""

    name: str
    bar_minutes: int = Field(gt=0)
    band_period: int = Field(gt=1)
    band_std: float = Field(gt=0)
    exit_ma_period: int = Field(gt=1)
    min_body_ratio: float = Field(ge=0, lt=1)
    entry_start: ClockTime
    entry_end: ClockTime
    square_off_time: ClockTime
    risk_per_trade: float = Field(gt=0)
    max_daily_loss: float = Field(gt=0)
    max_lots: int = Field(gt=0)
    min_days_to_expiry: int = Field(ge=0)


def load_strategy(path: str) -> StrategyConfig:
    with open(path) as f:
        return StrategyConfig(**yaml.safe_load(f))
