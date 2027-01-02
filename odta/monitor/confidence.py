"""The confidence written on every entry of the chart: how often the same rule won in its test.

The trades are those of docs/strategies and of EVIDENCE in nifty_setups.py: real NIFTY option prices
from 2021 to 2 July 2026, 1 lot, after costs. A number changes only with a new backtest, never to
reach the limit. Winning often is not the same as making money, so an entry also needs a positive
average result.
"""

from dataclasses import dataclass

from odta.strategy import nifty_setups as rules
from odta.strategy.nifty_team import PAIR

PLAN = "pair_all"
LIMIT = 55  # percent. Pritam's rule of 1 January 2027: a trade needs this confidence or more


@dataclass(frozen=True)
class Confidence:
    name: str  # short, for the chart
    won: int | None  # percent of trades with a profit after costs
    trades: int
    average: int  # Rs per trade
    low: int  # 95% range of the average
    high: int

    @property
    def takeable(self) -> bool:
        return self.won is not None and self.won >= LIMIT and self.average > 0

    @property
    def percent(self) -> str:
        if self.won is None:
            return "SKIP, not tested"
        return f"{'TAKEABLE' if self.takeable else 'SKIP'} {self.won}%"

    @property
    def tag(self) -> str:
        return self.percent if self.won is None else f"{self.percent}, avg Rs {self.average:+,}"


TESTED = {
    rules.FADE: Confidence("FADE", 45, 382, 345, -163, 864),
    rules.STACK: Confidence("STACK", 45, 592, 300, -57, 659),
    rules.PIVOT: Confidence("PIVOT", 36, 250, -38, -487, 419),
    rules.BREAKOUT: Confidence("BREAKOUT", 30, 313, 109, -371, 615),
    PLAN: Confidence("PLAN", 29, 4847, -174, -208, -140),
    PAIR: Confidence("PAIR", 28, 534, -181, -334, -22),
}


def of(rule: str) -> Confidence:
    return TESTED.get(rule) or Confidence(rule, None, 0, 0, 0, 0)
