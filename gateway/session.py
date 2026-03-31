"""Redis-backed per-user session tracking the active agent."""

from __future__ import annotations

import os

import redis.asyncio as aioredis

AGENT_COMMANDS = {
    "news": "news-agent",
    "calendar": "calendar-agent",
    "todo": "todo-agent",
    "briefing": "briefing-agent",
    "tutor": "tutor-agent",
    "config": "config-agent",
}
DEFAULT_AGENT = "news-agent"
SESSION_TTL = 60 * 60 * 24 * 7  # 1 week


class SessionManager:
    def __init__(self, redis_url: str | None = None) -> None:
        url = redis_url or os.environ.get("REDIS_URL", "redis://redis:6379")
        self._redis = aioredis.from_url(url, decode_responses=True)

    async def get_active_agent(self, user_id: int | str) -> str:
        key = f"session:{user_id}:agent"
        agent = await self._redis.get(key)
        return agent or DEFAULT_AGENT

    async def set_active_agent(self, user_id: int | str, agent_name: str) -> None:
        key = f"session:{user_id}:agent"
        await self._redis.set(key, agent_name, ex=SESSION_TTL)

    async def close(self) -> None:
        await self._redis.aclose()
