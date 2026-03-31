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


class RouteResult:
    """Holds the agent's reply and updated message history."""

    def __init__(self, reply: str, message_history: list[dict]) -> None:
        self.reply = reply
        self.message_history = message_history


async def route(
    agent_name: str,
    user_id: str | int,
    message: str,
    history: list[dict] | None = None,
    timeout: float = 60.0,
) -> RouteResult:
    """Forward a message to the given agent and return its reply with updated history.

    :param agent_name: Key from ``AGENT_URLS`` (e.g. ``"news-agent"``).
    :param user_id: Telegram user ID passed through to the agent's /chat endpoint.
    :param message: User message text.
    :param history: Optional prior conversation turns.
    :param timeout: HTTP request timeout in seconds.
    """
    base_url = AGENT_URLS.get(agent_name)
    if not base_url:
        return RouteResult(reply=f"Unknown agent: {agent_name}", message_history=[])

    payload: dict[str, Any] = {
        "user_id": str(user_id),
        "message": message,
        "history": history or [],
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            response = await client.post(f"{base_url}/chat", json=payload)
            response.raise_for_status()
            data = response.json()
            return RouteResult(
                reply=data.get("reply", ""),
                message_history=data.get("message_history", []),
            )
        except httpx.HTTPError as exc:
            return RouteResult(reply=f"Error contacting {agent_name}: {exc}", message_history=[])
