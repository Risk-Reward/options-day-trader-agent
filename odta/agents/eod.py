from google.adk.agents import LlmAgent

from odta.tools.paper_tracker import get_paper_positions
from odta.tools.trade_diary import read_trade_diary, write_trade_diary
from odta.tools.decision_logger import log_decision
from odta.prompts.eod import EOD_INSTRUCTION


def build_eod_agent(config):
    tools = [read_trade_diary, write_trade_diary, log_decision]
    if config.mode == "paper":
        tools.append(get_paper_positions)

    return LlmAgent(
        model=config.llm.model,
        name="eod_agent",
        instruction=EOD_INSTRUCTION,
        tools=tools,
        output_key="daily_summary",
    )
