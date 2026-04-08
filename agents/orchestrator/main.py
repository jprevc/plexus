"""Orchestrator agent service entrypoint.
"""

from __future__ import annotations

import logging
import os

import uvicorn

from agent import OrchestratorAgent
from plexus_core.observability import configure_logfire
from plexus_core.telegram import send_message

configure_logfire("orchestrator")
logger = logging.getLogger(__name__)


def _default_user_id() -> int:
    """Return the first Telegram user ID from TELEGRAM_ALLOWED_USER_IDS."""
    allowed = os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "")
    try:
        return int(allowed.split(",")[0].strip())
    except (ValueError, IndexError):
        return 0


def create_app():
    orchestrator_agent = OrchestratorAgent()

    async def morning_briefing() -> None:
        """Scheduled task: compile and send the morning briefing via Telegram."""
        try:
            user_id = _default_user_id()
            memory_ctx = await orchestrator_agent._dynamic_system_prompt(
                user_id, "morning briefing news calendar tasks"
            )
            prompt = (
                "Generate my morning briefing: top news stories, today's calendar events, "
                "high-priority tasks, and any learning progress."
            )
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{prompt}"

            async with orchestrator_agent.agent.run_mcp_servers():
                result = await orchestrator_agent.agent.run(prompt)

            await send_message(str(result.output))
        except Exception:
            logger.exception("morning_briefing scheduled task failed")

    orchestrator_agent.register_scheduled_task(morning_briefing)
    return orchestrator_agent.app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8006, reload=False)
