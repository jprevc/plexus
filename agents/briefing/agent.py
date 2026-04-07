"""Briefing agent: compiles a morning briefing from news, calendar, and tasks agents via MCP."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_ai.mcp import MCPServerStreamableHTTP

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

logger = logging.getLogger(__name__)


class BriefingAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _build_agent(self) -> Agent:
        news_mcp = MCPServerStreamableHTTP(
            os.environ.get("NEWS_AGENT_MCP_URL", "http://news-agent:8001/mcp/"),
            tool_prefix="news",
        )
        calendar_mcp = MCPServerStreamableHTTP(
            os.environ.get("CALENDAR_AGENT_MCP_URL", "http://calendar-agent:8002/mcp/"),
            tool_prefix="calendar",
        )
        tasks_mcp = MCPServerStreamableHTTP(
            os.environ.get("TASKS_AGENT_MCP_URL", "http://tasks-agent:8003/mcp/"),
            tool_prefix="tasks",
        )
        return Agent(
            model=self.config.agent.model,
            toolsets=[news_mcp, calendar_mcp, tasks_mcp],
            system_prompt=f"{self._static_system_prompt()}\n\n{self._config_system_prompt()}",
        )

    def _static_system_prompt(self) -> str:
        return (
            "You are a morning briefing assistant. "
            "Compile a concise daily briefing by:\n"
            "1. Fetching the top news stories relevant to the user's interests "
            "using the 'news_chat' or 'news_*' tools.\n"
            "2. Listing today's calendar events using the 'calendar_get_todays_events' "
            "or 'calendar_*' tools.\n"
            "3. Showing pending high-priority tasks using the 'tasks_get_high_priority_tasks' or 'tasks_*' tools.\n"
            "Keep each section short. Avoid repeating topics already covered in previous briefings."
        )

    def _register_routes(self, app: FastAPI) -> None:
        # Override to wrap agent.run() with run_mcp_servers() so MCP toolsets
        # (news/calendar/tasks) are active for every chat request.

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

            try:
                async with self.agent.run_mcp_servers():
                    result = await self.agent.run(prompt, message_history=message_history)
            except Exception as exc:
                logger.exception("Briefing agent MCP run failed: %s", exc)
                return ChatResponse(
                    reply="Sorry, the briefing could not be compiled right now. One or more data sources are unavailable. Please try again later.",
                    message_history=[],
                )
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
