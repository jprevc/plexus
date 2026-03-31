"""Briefing agent service entrypoint.

APScheduler fires the morning briefing at the time configured in config.yaml.
"""

from __future__ import annotations

import uvicorn

from agent import BriefingAgent
from shared.telegram import send_message


def create_app():
    briefing_agent = BriefingAgent()

    async def morning_briefing() -> None:
        """Scheduled task: generate and send the morning briefing."""
        result = await briefing_agent.agent.run(
            "Generate my morning briefing for today."
        )
        await send_message(str(result.output))

    briefing_agent.register_scheduled_task(morning_briefing)
    return briefing_agent.app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8004, reload=False)
