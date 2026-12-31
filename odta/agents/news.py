import logging

from google.adk.agents import LlmAgent
from google.adk.models import LlmResponse
from google.adk.tools import google_search

from odta.agents.llm import TRADER_PATIENCE, build_model
from odta.agents.messages import text_content
from odta.prompts.news import FILINGS_INSTRUCTION, NEWS_INSTRUCTION
from odta.tools.company_news import get_company_news

logger = logging.getLogger("odta")

NEWS_UNAVAILABLE = (
    "NEWS UNAVAILABLE: the news search failed, so no news was checked. "
    "Company results, events and market news are unknown. Do not assume there are none."
)


def continue_without_news(callback_context, llm_request, error):
    """Answer in place of a failed search. Otherwise the error would end the whole session."""
    logger.warning("News search failed, continuing without news: %s", error)
    return LlmResponse(content=text_content(NEWS_UNAVAILABLE))


def build_news_agent(config):
    search = config.news.source == "google_search"
    return LlmAgent(
        model=build_model(config, TRADER_PATIENCE),
        name="news_analyst",
        instruction=NEWS_INSTRUCTION if search else FILINGS_INSTRUCTION,
        tools=[google_search if search else get_company_news],
        output_key="news_analysis",
        on_model_error_callback=continue_without_news,
    )
