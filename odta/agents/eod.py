from google.adk.agents import LlmAgent

from odta.agents.llm import EOD_PATIENCE, build_model, continue_without_model
from odta.tools.paper_tracker import get_paper_positions
from odta.tools.trade_diary import read_trade_diary, write_trade_diary
from odta.tools.decision_logger import log_decision
from odta.prompts.eod import EOD_INSTRUCTION


def build_eod_agent(config):
    tools = [read_trade_diary, write_trade_diary, log_decision]
    if config.mode == "paper":
        tools.append(get_paper_positions)

    return LlmAgent(
        model=build_model(config, EOD_PATIENCE, stop_at_square_off=False),
        on_model_error_callback=continue_without_model,
        name="eod_agent",
        instruction=EOD_INSTRUCTION,
        tools=tools,
        output_key="daily_summary",
    )
