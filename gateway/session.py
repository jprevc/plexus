"""Redis-backed per-user session tracking the active agent."""

from __future__ import annotations

import json
import os

import redis.asyncio as aioredis

HISTORY_TTL = 60 * 60 * 24  # 24 hours
HISTORY_MAX_MESSAGES = 20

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

    async def get_history(self, user_id: int | str, agent_name: str) -> list[dict]:
        """Return the stored conversation history for the given user and agent."""
        key = f"history:{user_id}:{agent_name}"
        raw = await self._redis.get(key)
        if not raw:
            return []
        try:
            return json.loads(raw)
        except Exception:
            return []

    async def set_history(self, user_id: int | str, agent_name: str, new_messages: list[dict]) -> None:
        """Append new_messages to stored history and persist, capped at HISTORY_MAX_MESSAGES.

        Capping always starts at a clean turn boundary (a request containing a user-prompt
        part) so that tool-call / tool-return pairs are never split across the cap point,
        which would cause OpenAI to reject the message sequence.
        """
        key = f"history:{user_id}:{agent_name}"
        existing = await self.get_history(user_id, agent_name)
        combined = existing + new_messages
        if len(combined) > HISTORY_MAX_MESSAGES:
            start = len(combined) - HISTORY_MAX_MESSAGES
            # Scan forward from the naive cap point to the next clean turn boundary.
            while start < len(combined):
                msg = combined[start]
                if (
                    isinstance(msg, dict)
                    and msg.get("kind") == "request"
                    and any(p.get("part_kind") == "user-prompt" for p in msg.get("parts", []))
                ):
                    break
                start += 1
            combined = combined[start:] if start < len(combined) else []
        await self._redis.set(key, json.dumps(combined), ex=HISTORY_TTL)

    async def clear_history(self, user_id: int | str, agent_name: str) -> None:
        """Delete the stored conversation history for the given user and agent."""
        key = f"history:{user_id}:{agent_name}"
        await self._redis.delete(key)

    async def close(self) -> None:
        await self._redis.aclose()
