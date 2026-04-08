"""BaseAgent: shared scaffolding for every personal agent service.

Provides:
- A PydanticAI Agent with mem0 memory injected as a dynamic system prompt.
- A FastAPI app with /chat, /health, and /mcp routes.
  - /mcp exposes a FastMCP Streamable-HTTP server so other agents can call
    this agent's tools via MCP (e.g. the briefing agent calling news/calendar).
- APScheduler with cron-based scheduling loaded from config.yaml.

Each concrete agent subclasses BaseAgent, calls super().__init__(), and
registers its own tools on self.agent (PydanticAI) and/or self.mcp (FastMCP).
"""

from __future__ import annotations

import copy
import logging
import os
import zoneinfo
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import yaml
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from fastmcp import FastMCP
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter

import logfire

from plexus_core.config import AgentConfig, deep_merge
from plexus_core.memory import Memory
from plexus_core.registry import AgentRegistry, HEARTBEAT_INTERVAL

logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    user_id: str
    message: str
    history: list[dict] = []


class ChatResponse(BaseModel):
    reply: str
    message_history: list[dict] = []


class BaseAgent:
    """Base class for all personal agent services."""

    def __init__(self, config_path: str | Path) -> None:
        self._config_path = Path(config_path)
        self._scheduled_fn: Callable | None = None
        self.config = AgentConfig.from_yaml(self._config_path)
        self.memory = Memory(agent_name=self.config.agent.name)
        self.scheduler = AsyncIOScheduler()
        self.mcp = FastMCP(name=self.config.agent.name)
        self.agent = self._build_agent()
        self._register_mcp_tools()
        self.app = self._build_app()

    # ------------------------------------------------------------------
    # Agent construction
    # ------------------------------------------------------------------

    def _build_agent(self) -> Agent:
        return Agent(
            model=self.config.agent.model,
            system_prompt=f"{self._static_system_prompt()}\n\n{self._config_system_prompt()}",
        )

    def _static_system_prompt(self) -> str:
        """Override in subclasses to provide a static system prompt prefix."""
        return f"You are the {self.config.agent.name} agent."

    def _config_system_prompt(self) -> str:
        return (
            "You can view and update your own configuration using the get_config "
            "and update_config tools. Always show the user what will change and "
            "wait for their explicit confirmation before calling update_config."
        )

    async def _dynamic_system_prompt(self, user_id: str | int, query: str) -> str:
        """Return runtime context (date, user info, memory) to prepend to the system prompt."""
        tz_name = os.environ.get("USER_TIMEZONE", "UTC")
        try:
            tz = zoneinfo.ZoneInfo(tz_name)
        except (KeyError, zoneinfo.ZoneInfoNotFoundError):
            tz = timezone.utc
            tz_name = "UTC"

        now = datetime.now(tz)
        parts = [f"Current date and time: {now.strftime('%A, %B %d, %Y, %H:%M')} ({tz_name})."]

        user_name = os.environ.get("USER_NAME", "")
        if user_name:
            parts.append(f"User's name: {user_name}.")

        locale = os.environ.get("USER_LOCALE", "")
        if locale:
            parts.append(f"User's locale: {locale}.")

        try:
            memories = await self.memory.search(query, user_id=user_id)
        except Exception:
            logger.debug("mem0 unavailable; skipping memory context.")
            memories = []

        if memories:
            facts = "\n".join(f"- {m.get('memory', '')}" for m in memories)
            parts.append(f"\n## Remembered user preferences\n{facts}")

        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Tool registration
    # ------------------------------------------------------------------

    def _register_tools(self) -> None:
        """Override in subclasses to register agent-specific LLM tools."""

    def _register_shared_tool(self, fn: Callable) -> Callable:
        """Register a callable as a tool on both the PydanticAI agent and the MCP server.

        Use as a decorator in _register_tools() for any tool that should be
        reachable both by the agent's own LLM and by peer agents via MCP.
        """
        self.agent.tool_plain(fn)
        self.mcp.tool(fn)
        return fn

    def _register_config_tools(self) -> None:
        """Register ``get_config`` and ``update_config`` tools on the LLM agent."""
        config_path = self._config_path
        owner = self

        @self.agent.tool_plain
        def get_config() -> dict[str, Any]:
            """Return this agent's current configuration from config.yaml.

            Use this to show the user their current settings.
            """
            return yaml.safe_load(config_path.read_text())

        @self.agent.tool_plain
        def update_config(updates: dict[str, Any]) -> dict[str, Any]:
            """Deep-merge *updates* into this agent's config.yaml and hot-reload.

            Always preview the intended changes and get explicit user confirmation
            before calling this tool.

            :param updates: Partial config dict to merge. For example,
                ``{"agent": {"schedule": "0 9 * * *"}}`` updates only the schedule.
            :returns: The full merged config after applying the changes.
            """
            raw = yaml.safe_load(config_path.read_text())
            merged = deep_merge(copy.deepcopy(raw), updates)
            config_path.write_text(
                yaml.dump(merged, default_flow_style=False, allow_unicode=True)
            )
            owner._reload_config()
            return merged

    def _register_all_tools(self) -> None:
        """Register all LLM tools (config + agent-specific) on ``self.agent``.

        Called from subclass ``__init__`` after construction and again by
        ``_reload_config`` after an agent rebuild.
        """
        self._register_config_tools()
        self._register_tools()

    # ------------------------------------------------------------------
    # Config hot-reload
    # ------------------------------------------------------------------

    def _reload_config(self) -> None:
        """Re-read config.yaml, rebuild the agent, and re-register all tools."""
        self.config = AgentConfig.from_yaml(self._config_path)
        self._on_config_reloaded()
        self.agent = self._build_agent()
        self._register_all_tools()
        if self._scheduled_fn:
            self.scheduler.remove_all_jobs()
            self.register_scheduled_task(self._scheduled_fn)

    def _on_config_reloaded(self) -> None:
        """Hook for subclasses to refresh internal state derived from config.

        Called after the config is re-read but before the agent is rebuilt,
        so subclasses can update state that affects the system prompt.
        """

    # ------------------------------------------------------------------
    # MCP server
    # ------------------------------------------------------------------

    def _register_mcp_tools(self) -> None:
        """Register a default `chat` tool on the MCP server.

        Concrete agents can override this method to expose additional
        fine-grained tools. The default tool lets peer agents (e.g. the
        briefing agent) query this agent via a natural-language prompt.
        """
        agent_name = self.config.agent.name

        @self.mcp.tool(name="chat", description=f"Query the {agent_name} agent with a natural-language prompt.")
        async def mcp_chat(prompt: str) -> str:
            result = await self.agent.run(prompt)
            return str(result.output)

    # ------------------------------------------------------------------
    # FastAPI app
    # ------------------------------------------------------------------

    def _build_app(self) -> FastAPI:
        mcp_asgi = self.mcp.http_app(path="/", transport="streamable-http")

        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            # Manually run the MCP sub-app lifespan (FastAPI does not propagate
            # lifespan events to mounted sub-applications automatically).
            async with mcp_asgi.router.lifespan_context(mcp_asgi):
                await self._on_startup()
                yield
                await self._on_shutdown()

        app = FastAPI(title=f"{self.config.agent.name}-agent", lifespan=lifespan)
        self._register_routes(app)
        app.mount("/mcp", mcp_asgi)
        logfire.instrument_fastapi(app)
        return app

    def _register_routes(self, app: FastAPI) -> None:

        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": self.config.agent.name}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await self._dynamic_system_prompt(req.user_id, req.message)

            message_history: list[ModelMessage] | None = None
            if req.history:
                try:
                    message_history = ModelMessagesTypeAdapter.validate_python(req.history)
                except Exception:
                    logger.warning("Failed to deserialise message history; ignoring.")

            prompt = req.message
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{req.message}"

            result = await self.agent.run(prompt, message_history=message_history)
            reply = str(result.output)
            serialized_history = ModelMessagesTypeAdapter.dump_python(result.new_messages(), mode="json")

            try:
                await self.memory.add(
                    messages=[
                        {"role": "user", "content": req.message},
                        {"role": "assistant", "content": reply},
                    ],
                    user_id=req.user_id,
                )
            except Exception:
                logger.debug("mem0 unavailable; skipping memory write.")
            return ChatResponse(reply=reply, message_history=serialized_history)

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------

    def register_scheduled_task(self, coro_fn: Callable, cron: str | None = None) -> None:
        """Register an async coroutine to run on a cron schedule.

        Falls back to ``agent.schedule`` in config.yaml if *cron* is omitted.

        :param coro_fn: Async callable to invoke on each trigger.
        :param cron: Cron expression (e.g. ``"0 7 * * *"``). Uses config value if not given.
        """
        cron = cron or self.config.agent.schedule
        if not cron:
            return
        self._scheduled_fn = coro_fn
        trigger = CronTrigger.from_crontab(cron)
        self.scheduler.add_job(coro_fn, trigger)
        logger.info("Scheduled %s with cron '%s'", coro_fn.__name__, cron)

    # ------------------------------------------------------------------
    # Lifecycle hooks
    # ------------------------------------------------------------------

    async def _on_startup(self) -> None:
        name = self.config.agent.name
        port = self.config.agent.port
        description = self.config.agent.description
        agent_url = os.environ.get("AGENT_URL", f"http://{name}-agent:{port}")

        self._registry = AgentRegistry(self.config.redis_url)
        await self._registry.register(name, agent_url, description, port)

        trigger = CronTrigger(second=f"*/{HEARTBEAT_INTERVAL}")
        self.scheduler.add_job(
            self._registry.heartbeat,
            trigger,
            args=[name],
            id=f"{name}-heartbeat",
        )

        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("%s scheduler started", name)

    async def _on_shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        await self._registry.deregister(self.config.agent.name)
        await self._registry.close()
        await self.memory.close()
