"""The trader can load the index option playbook, and the skill's links work."""

import asyncio
import re

from google.adk.skills import load_skill_from_dir

from odta.agents.trader import PLAYBOOK
from tests.test_session_flow import BUY, Day


def test_references_named_in_the_skill_exist():
    skill = load_skill_from_dir(PLAYBOOK)
    named = set(re.findall(r"references/([\w.-]+\.md)", skill.instructions))
    assert named == set(skill.resources.list_references())


def test_trader_loads_the_playbook_and_can_still_trade(
    trading_db, tmp_path, monkeypatch, set_clock
):
    day = Day(tmp_path, monkeypatch, set_clock(11))
    seen = []
    generate = type(day.trader).generate_content_async

    async def spy(self, llm_request, stream=False):
        for content in llm_request.contents:
            for part in content.parts:
                if part.function_response and part.function_response.name == "load_skill":
                    seen.append(str(part.function_response.response))
        async for response in generate(self, llm_request, stream):
            yield response

    monkeypatch.setattr(type(day.trader), "generate_content_async", spy)
    # ADK renamed the argument from "name" to "skill_name"; each version ignores the other.
    args = {"name": PLAYBOOK.name, "skill_name": PLAYBOOK.name}
    day.trader.script = [("load_skill", args), BUY]

    asyncio.run(day.run())

    assert "None has passed" in seen[0]
    assert trading_db.execute("SELECT count(*) FROM paper_positions").fetchone() == (1,)
