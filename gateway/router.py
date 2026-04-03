"""Routes chat messages to the appropriate agent's /chat endpoint.

Agent URLs are resolved dynamically from the Redis-backed AgentRegistry
instead of a hardcoded mapping.
"""

from __future__ import annotations

from typing import Any

import httpx

from plexus_core.registry import AgentRegistry


class RouteResult:
    """Holds the agent's reply and updated message history."""

    def __init__(self, reply: str, message_history: list[dict]) -> None:
        self.reply = reply
        self.message_history = message_history


async def route(
    agent_name: str,
    registry: AgentRegistry,
    user_id: str | int,
    message: str,
    history: list[dict] | None = None,
    timeout: float = 60.0,
) -> RouteResult:
    """Forward a message to the given agent and return its reply with updated history.

    :param agent_name: Agent name as registered in the registry (e.g. ``"news"``).
    :param registry: An :class:`AgentRegistry` instance for URL lookups.
    :param user_id: Telegram user ID passed through to the agent's /chat endpoint.
    :param message: User message text.
    :param history: Optional prior conversation turns.
    :param timeout: HTTP request timeout in seconds.
    """
    agent_info = await registry.get_agent(agent_name)
    if not agent_info:
        return RouteResult(reply=f"Unknown agent: {agent_name}", message_history=[])

    base_url = agent_info["url"]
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
