"""Redis-backed agent registry with heartbeat-based expiry.

Each agent registers itself on startup and sends periodic heartbeats.
The gateway discovers available agents by scanning the registry.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

REGISTRY_PREFIX = "plexus:agent:"
DEFAULT_TTL = 60  # seconds
HEARTBEAT_INTERVAL = 30  # seconds


class AgentRegistry:
    """Redis-backed agent registry with heartbeat-based expiry."""

    def __init__(self, redis_url: str, ttl: int = DEFAULT_TTL) -> None:
        self._redis = aioredis.from_url(redis_url, decode_responses=True)
        self._ttl = ttl

    async def register(self, name: str, url: str, description: str, port: int) -> None:
        """Register an agent in the registry with a TTL for automatic expiry."""
        key = f"{REGISTRY_PREFIX}{name}"
        await self._redis.hset(
            key,
            mapping={
                "url": url,
                "description": description,
                "port": str(port),
                "registered_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        await self._redis.expire(key, self._ttl)
        logger.info("Registered agent '%s' at %s (TTL=%ds)", name, url, self._ttl)

    async def deregister(self, name: str) -> None:
        """Remove an agent from the registry."""
        key = f"{REGISTRY_PREFIX}{name}"
        await self._redis.delete(key)
        logger.info("Deregistered agent '%s'", name)

    async def heartbeat(self, name: str) -> None:
        """Refresh the TTL for a registered agent."""
        key = f"{REGISTRY_PREFIX}{name}"
        await self._redis.expire(key, self._ttl)
        logger.debug("Heartbeat for agent '%s'", name)

    async def list_agents(self) -> list[dict]:
        """Return metadata for all registered agents (uses SCAN, not KEYS)."""
        agents: list[dict] = []
        async for key in self._redis.scan_iter(match=f"{REGISTRY_PREFIX}*"):
            data = await self._redis.hgetall(key)
            if data:
                name = key.removeprefix(REGISTRY_PREFIX)
                agents.append({"name": name, **data})
        return agents

    async def get_agent(self, name: str) -> dict | None:
        """Return metadata for a single agent, or None if not registered."""
        key = f"{REGISTRY_PREFIX}{name}"
        data = await self._redis.hgetall(key)
        if not data:
            return None
        return {"name": name, **data}

    async def close(self) -> None:
        """Close the Redis connection."""
        await self._redis.aclose()
