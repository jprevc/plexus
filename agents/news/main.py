"""News agent service entrypoint.

Starts FastAPI (with /chat, /health, /mcp routes) and registers the daily
digest scheduled task.
"""

from __future__ import annotations

import uvicorn

from agent import NewsAgent
from shared.telegram import send_message


def create_app():
    news_agent = NewsAgent()

    async def daily_digest() -> None:
        """Scheduled task: send a morning news digest via Telegram."""
        result = await news_agent.agent.run(
            "Give me a brief morning news digest covering technology and science."
        )
        await send_message(str(result.output))

    news_agent.register_scheduled_task(daily_digest)
    return news_agent.app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=False)
