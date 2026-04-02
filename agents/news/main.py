"""News agent service entrypoint.

Starts FastAPI (with /chat, /health, /mcp routes) and registers the daily
digest scheduled task via APScheduler.
"""

from __future__ import annotations

import logging

import uvicorn

from agent import NewsAgent
from shared.observability import configure_logfire
from shared.telegram import send_message

configure_logfire("news")
logger = logging.getLogger(__name__)


def create_app():
    news_agent = NewsAgent()

    async def daily_digest() -> None:
        """Scheduled task: send a morning news digest via Telegram."""
        try:
            result = await news_agent.agent.run(
                "Give me a brief morning news digest covering the events that are currently relevant in the world. "
                "Use find_rss_feeds with to discover feeds, "
                "fetch articles from 2-3 of them, and summarise the top 5 stories "
                "in 1-2 sentences each."
            )
            await send_message(str(result.output))
        except Exception:
            logger.exception("daily_digest scheduled task failed")

    news_agent.register_scheduled_task(daily_digest)
    return news_agent.app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=False)
