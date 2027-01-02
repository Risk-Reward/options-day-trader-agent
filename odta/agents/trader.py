from datetime import datetime
from pathlib import Path

from google.adk.agents import LlmAgent
from google.adk.models import LlmResponse
from google.adk.skills import load_skill_from_dir
from google.adk.tools import agent_tool
from google.adk.tools.skill_toolset import SkillToolset

from odta.tools.sql_agent import query_database
from odta.tools.greeks import calculate_greeks
from odta.tools.indicators import calculate_indicator
from odta.tools.live_market import get_live_market
from odta.tools.market_sentiment import get_market_regime, get_sector_sentiment
from odta.tools.trade_diary import read_trade_diary, write_trade_diary
from odta.tools.decision_logger import log_decision
from odta.tools.charts import generate_chart, generate_index_chart
from odta.tools.paper_tracker import get_paper_positions, set_stop_loss
from odta.tools.time_helpers import get_current_time
from odta.prompts.trader import nifty_trader_instruction, trader_instruction
from odta.agents.llm import NOT_DONE, TRADER_PATIENCE, build_model, continue_without_model
from odta.agents.messages import text_content
from odta.agents.news import build_news_agent
from odta.constants import IST, StateKeys

SKILLS = Path(__file__).parent.parent / "skills"
PLAYBOOK = SKILLS / "index-option-playbook"
# One for each agent behind the NIFTY signals (odta/strategy/nifty_team.py)
NIFTY_SKILLS = [
    SKILLS / name
    for name in ("nifty-levels", "nifty-market-state", "nifty-fake-move",
                 "nifty-entry-exit-pair", "nifty-option-chain",
                 "nifty-heavyweights", "nifty-risk")
]


def _nifty_tools(config, signals) -> list:
    tools = [
        signals.get_nifty_signal,
        query_database,
        calculate_greeks,
        get_live_market,
        get_market_regime,
        log_decision,
        generate_index_chart,
        get_current_time,
        get_paper_positions,
    ]
    if config.news.source == "google_search":  # company filings say nothing about an index
        tools.append(agent_tool.AgentTool(agent=build_news_agent(config)))
    return tools


def _stock_tools(config) -> list:
    news_agent = build_news_agent(config)
    news_tool = agent_tool.AgentTool(agent=news_agent)

    native_tools = [
        query_database,
        calculate_greeks,
        calculate_indicator,
        get_live_market,
        get_market_regime,
        get_sector_sentiment,
        read_trade_diary,
        write_trade_diary,
        log_decision,
        generate_chart,
        generate_index_chart,
        get_current_time,
        news_tool,
    ]

    # Fills are recorded by the risk manager, never by the LLM
    if config.mode == "paper":
        native_tools += [get_paper_positions, set_stop_loss]
    return native_tools


def build_trader_agent(config, broker_tools, risk_manager, nifty_signals=None):
    """nifty_signals: work on NIFTY options only, from these signals."""
    if nifty_signals:
        native_tools = _nifty_tools(config, nifty_signals)
    else:
        native_tools = _stock_tools(config)
    skills = [PLAYBOOK, *(NIFTY_SKILLS if nifty_signals else [])]

    def check_before_model_call(callback_context, llm_request):
        """End a long turn at square-off time, and never trade without a watchlist."""
        if datetime.now(IST).strftime("%H:%M") >= config.guardrails.square_off_time:
            return LlmResponse(content=text_content("Square-off time reached."))
        state = callback_context.state
        watchlist = state.get(StateKeys.WATCHLIST)
        if not watchlist or NOT_DONE in (watchlist, state.get("watchlist_candidates")):
            return LlmResponse(content=text_content("No watchlist today, so no trading."))
        if nifty_signals and not risk_manager.has_unused_signal():
            # Nothing to decide, so save the model call. The system does the exits.
            return LlmResponse(content=text_content("No new NIFTY entry signal, so no buy."))
        return None

    return LlmAgent(
        model=build_model(config, TRADER_PATIENCE),
        on_model_error_callback=continue_without_model,
        name="trader",
        instruction=nifty_trader_instruction if nifty_signals else trader_instruction,
        tools=[broker_tools, SkillToolset(skills=[load_skill_from_dir(s) for s in skills])]
        + native_tools,
        before_model_callback=check_before_model_call,
        before_tool_callback=risk_manager.before_tool,
        after_tool_callback=risk_manager.after_tool,
        output_key="trader_output",
    )
