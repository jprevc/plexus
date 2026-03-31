"""BaseAgent: shared scaffolding for every personal agent service.

Provides:
- A PydanticAI Agent with mem0 memory injected as a dynamic system prompt.
- A FastAPI app with /chat, /health, and /mcp routes.
- APScheduler with cron-based scheduling loaded from config.yaml.

Each concrete agent subclasses BaseAgent, calls super().__init__(), and
registers its own tools on self.agent.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI
from pydantic_ai import Agent

from shared.config import AgentConfig
from shared.memory import Memory

logger = logging.getLogger(__name__)


class BaseAgent:
    """Base class for all personal agent services."""

    def __init__(self, config_path: str | Path) -> None:
        self.config = AgentConfig.from_yaml(config_path)
        self.memory = Memory(agent_name=self.config.agent.name)
        self.scheduler = AsyncIOScheduler()
        self.agent = self._build_agent()
        self.app = self._build_app()

    # ------------------------------------------------------------------
    # Agent construction
    # ------------------------------------------------------------------

    def _build_agent(self) -> Agent:
        agent = Agent(
            model=self.config.agent.model,
            system_prompt=self._static_system_prompt(),
        )
        return agent

    def _static_system_prompt(self) -> str:
        """Override in subclasses to provide a static system prompt prefix."""
        return f"You are the {self.config.agent.name} agent."

    async def _dynamic_system_prompt(self, user_id: str | int, query: str) -> str:
        """Return memory context to prepend to the system prompt at runtime."""
        memories = await self.memory.search(query, user_id=user_id)
        if not memories:
            return ""
        facts = "\n".join(f"- {m.get('memory', '')}" for m in memories)
        return f"\n\n## Remembered user preferences\n{facts}"

    # ------------------------------------------------------------------
    # FastAPI app
    # ------------------------------------------------------------------

    def _build_app(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            await self._on_startup()
            yield
            await self._on_shutdown()

        app = FastAPI(title=f"{self.config.agent.name}-agent", lifespan=lifespan)
        self._register_routes(app)
        return app

    def _register_routes(self, app: FastAPI) -> None:
        from pydantic import BaseModel

        class ChatRequest(BaseModel):
            user_id: str
            message: str
            history: list[dict] = []

        class ChatResponse(BaseModel):
            reply: str

        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": self.config.agent.name}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await self._dynamic_system_prompt(req.user_id, req.message)
            full_prompt = req.message
            if memory_ctx:
                full_prompt = f"{memory_ctx}\n\n{req.message}"

            result = await self.agent.run(full_prompt)
            reply = str(result.output)

            # Persist this turn to memory
            await self.memory.add(
                messages=[
                    {"role": "user", "content": req.message},
                    {"role": "assistant", "content": reply},
                ],
                user_id=req.user_id,
            )
            return ChatResponse(reply=reply)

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
        trigger = CronTrigger.from_crontab(cron)
        self.scheduler.add_job(coro_fn, trigger)
        logger.info("Scheduled %s with cron '%s'", coro_fn.__name__, cron)

    # ------------------------------------------------------------------
    # Lifecycle hooks
    # ------------------------------------------------------------------

    async def _on_startup(self) -> None:
        if self.scheduler.get_jobs():
            self.scheduler.start()
            logger.info("%s scheduler started", self.config.agent.name)

    async def _on_shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        await self.memory.close()
