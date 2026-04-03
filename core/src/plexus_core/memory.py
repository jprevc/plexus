"""mem0ai client wrapper with per-agent namespace support.

Each agent uses a namespace of the form ``{agent_name}:{user_id}`` so that
preferences are kept isolated yet can be read by the briefing agent via MCP
tool calls.
"""

from __future__ import annotations

import os
from typing import Any

import httpx


class Memory:
    """Thin wrapper around the mem0 REST API."""

    def __init__(self, agent_name: str, base_url: str | None = None) -> None:
        self.agent_name = agent_name
        self.base_url = base_url or os.environ.get("MEM0_API_URL", "http://mem0:8000")
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=10)

    def _user_id(self, telegram_user_id: str | int) -> str:
        return f"{self.agent_name}:{telegram_user_id}"

    async def add(self, messages: list[dict], user_id: str | int) -> dict:
        """Extract and store semantic memories from a conversation turn.

        :param messages: List of ``{"role": ..., "content": ...}`` dicts for the turn.
        :param user_id: Telegram user ID; namespaced automatically.
        """
        payload = {"messages": messages, "user_id": self._user_id(user_id)}
        response = await self._client.post("/memories", json=payload)
        response.raise_for_status()
        return response.json()

    async def search(self, query: str, user_id: str | int, limit: int = 10) -> list[dict]:
        """Retrieve relevant memories for the given query.

        :param query: Natural-language search query.
        :param user_id: Telegram user ID; namespaced automatically.
        :param limit: Maximum number of results to return.
        """
        payload = {"query": query, "user_id": self._user_id(user_id), "limit": limit}
        response = await self._client.post("/search", json=payload)
        response.raise_for_status()
        data = response.json()
        # mem0 ≥ v0.1 wraps results in {"results": [...], "relations": [...]}
        if isinstance(data, dict):
            return data.get("results", [])
        return data

    async def get_all(self, user_id: str | int) -> list[dict]:
        """Return all stored memories for a user.

        :param user_id: Telegram user ID; namespaced automatically.
        """
        uid = self._user_id(user_id)
        response = await self._client.get(f"/memories?user_id={uid}")
        response.raise_for_status()
        return response.json()

    async def delete_all(self, user_id: str | int) -> None:
        """Delete all memories for a user.

        :param user_id: Telegram user ID; namespaced automatically.
        """
        uid = self._user_id(user_id)
        response = await self._client.delete(f"/memories?user_id={uid}")
        response.raise_for_status()

    async def close(self) -> None:
        await self._client.aclose()
