"""Routes chat messages to the appropriate agent's /chat endpoint."""

from __future__ import annotations

import os
from typing import Any

import httpx

AGENT_URLS: dict[str, str] = {
    "news-agent": os.environ.get("NEWS_AGENT_URL", "http://news-agent:8001"),
    "calendar-agent": os.environ.get("CALENDAR_AGENT_URL", "http://calendar-agent:8002"),
    "todo-agent": os.environ.get("TODO_AGENT_URL", "http://todo-agent:8003"),
    "briefing-agent": os.environ.get("BRIEFING_AGENT_URL", "http://briefing-agent:8004"),
    "tutor-agent": os.environ.get("TUTOR_AGENT_URL", "http://tutor-agent:8005"),
    "config-agent": os.environ.get("CONFIG_AGENT_URL", "http://config-agent:8006"),
}


async def route(
    agent_name: str,
    user_id: str | int,
    message: str,
    history: list[dict] | None = None,
    timeout: float = 60.0,
) -> str:
    """Forward a message to the given agent and return its text reply.

    :param agent_name: Key from ``AGENT_URLS`` (e.g. ``"news-agent"``).
    :param user_id: Telegram user ID passed through to the agent's /chat endpoint.
    :param message: User message text.
    :param history: Optional prior conversation turns.
    :param timeout: HTTP request timeout in seconds.
    """
    base_url = AGENT_URLS.get(agent_name)
    if not base_url:
        return f"Unknown agent: {agent_name}"

    payload: dict[str, Any] = {
        "user_id": str(user_id),
        "message": message,
        "history": history or [],
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            response = await client.post(f"{base_url}/chat", json=payload)
            response.raise_for_status()
            return response.json().get("reply", "")
        except httpx.HTTPError as exc:
            return f"Error contacting {agent_name}: {exc}"
