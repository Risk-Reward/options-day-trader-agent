from datetime import time
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, BeforeValidator, Field

from odta.constants import parse_time_str


def _to_time(value):
    return parse_time_str(value) if isinstance(value, str) else value


ClockTime = Annotated[time, BeforeValidator(_to_time)]


class BollingerLevels(BaseModel, extra="forbid"):
    """Enter outside the bands. Exit across a moving average."""

    kind: Literal["bollinger"]
    band_period: int = Field(gt=1)
    band_std: float = Field(gt=0)
    exit_ma_period: int = Field(gt=1)


class OpeningRangeLevels(BaseModel, extra="forbid"):
    """Enter outside the first minutes' range. Exit across its opposite side."""

    kind: Literal["opening_range"]
    range_end: ClockTime


class Filters(BaseModel, extra="forbid"):
    """Conditions known before the open. Each is off by default."""

    vix_average_days: int = Field(default=0, ge=0)
    breadth_direction: bool = False


class StrategyConfig(BaseModel, extra="forbid"):
    """Fixed rules of one strategy. See strategies/*.yaml."""

    name: str
    bar_minutes: int = Field(gt=0)
    levels: BollingerLevels | OpeningRangeLevels = Field(discriminator="kind")
    min_body_ratio: float = Field(default=0, ge=0, lt=1)
    entry_start: ClockTime
    entry_end: ClockTime
    max_trades_per_day: int | None = Field(default=None, gt=0)
    filters: Filters = Filters()
    square_off_time: ClockTime
    risk_per_trade: float = Field(gt=0)
    max_daily_loss: float = Field(gt=0)
    max_lots: int = Field(gt=0)
    min_days_to_expiry: int = Field(ge=0)


def load_strategy(path: str) -> StrategyConfig:
    with open(path) as f:
        return StrategyConfig(**yaml.safe_load(f))
