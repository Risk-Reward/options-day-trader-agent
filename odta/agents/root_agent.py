import logging
import os
import sys

from google.adk.agents import SequentialAgent, LoopAgent
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset, StdioConnectionParams
from mcp import StdioServerParameters

from odta.agents.pre_market import build_pre_market_agent
from odta.agents.market_gate import MarketGateAgent
from odta.agents.trader import build_trader_agent
from odta.agents.loop_controller import LoopController
from odta.agents.eod import build_eod_agent
from odta.agents.square_off import SquareOffAgent
from odta.models.config import load_config
from odta.nifty_signals import NiftySignals
from odta.risk.callbacks import RiskManager
from odta.risk.instruments import largest_lot_size
from odta.risk.position_book import BrokerError, PositionBook

logger = logging.getLogger("odta")


# These give real prices and simulated orders. They have no code that sends an order.
PAPER_BROKER_SERVERS = {
    "paytm_money": "odta.broker.paytm.server",
    "indmoney": "odta.broker.indmoney.server",
}


def _build_broker_toolset(config) -> McpToolset:
    """Connect to the MCP server of the configured broker."""
    if config.broker.name in PAPER_BROKER_SERVERS:
        return _build_paper_toolset(config)
    return _build_angel_one_toolset(config)


def _max_order_quantity(config) -> str:
    """In shares. The risk manager applies the exact cap per stock."""
    return str(largest_lot_size() * config.guardrails.max_lots_per_order)


def _build_paper_toolset(config) -> McpToolset:
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(
                command=sys.executable,
                args=["-m", PAPER_BROKER_SERVERS[config.broker.name]],
                env={**os.environ, "MAX_ORDER_QUANTITY": _max_order_quantity(config)},
            ),
            timeout=60,
        ),
    )


def _build_angel_one_toolset(config) -> McpToolset:
    mcp_path = config.broker.mcp_server_path
    is_paper = config.mode == "paper"

    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(
                command="python",
                args=["-m", "angel_one_mcp.server"],
                cwd=os.path.abspath(mcp_path),
                env={
                    **os.environ,
                    "DRY_RUN_MODE": "true" if is_paper else "false",
                    "MAX_ORDER_QUANTITY": _max_order_quantity(config),
                },
            ),
            timeout=60,
        ),
    )


def build_root_agent():
    config = load_config()
    broker_tools = _build_broker_toolset(config)
    book = PositionBook(broker_tools, config.mode)
    signals = None
    if config.universe == "nifty":
        signals = NiftySignals(
            book.call, config.guardrails.max_daily_loss, book, config.guardrails.max_open_positions
        )
    risk_manager = RiskManager(
        book,
        config.guardrails,
        nifty_only=signals is not None,
        nifty_signals=signals if config.nifty.entries == "signals" else None,
    )

    async def connect_if_holding(callback_context):
        """After a restart with a position open, its stop must work during pre-market too."""
        if book.is_paper and await book.open_positions():
            try:
                await book.connect()
            except BrokerError as e:
                logger.warning("Stops are not watched until the broker connects: %s", e)

    pre_market = build_pre_market_agent(config)
    pre_market.before_agent_callback = connect_if_holding
    market_gate = MarketGateAgent(name="market_gate", book=book)
    trader = build_trader_agent(config, broker_tools, risk_manager, signals)
    loop_ctrl = LoopController(
        name="loop_controller",
        guardrails=config.guardrails,
        risk_manager=risk_manager,
    )
    square_off = SquareOffAgent(name="square_off", book=book, nifty_signals=signals)
    eod = build_eod_agent(config)

    # Trading loop: loop_controller sleeps & checks limits -> trader reasons -> repeat
    trading_loop = LoopAgent(
        name="trading_loop",
        sub_agents=[loop_ctrl, trader],
        max_iterations=400,  # safety cap (a full day at the 60s interval is 345)
    )

    # Daily session: pre-market prep -> gate check -> trading loop -> square-off -> EOD summary
    return SequentialAgent(
        name="daily_session",
        sub_agents=[pre_market, market_gate, trading_loop, square_off, eod],
    )
