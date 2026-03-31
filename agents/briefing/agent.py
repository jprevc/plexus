"""Briefing agent: compiles a morning briefing from news, calendar, and TODO agents via MCP."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai.mcp import MCPServerStreamableHTTP

from shared.base_agent import BaseAgent


class BriefingAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")

    def _build_agent(self) -> Agent:
        news_mcp = MCPServerStreamableHTTP(os.environ.get("NEWS_AGENT_MCP_URL", "http://news-agent:8001/mcp"))
        calendar_mcp = MCPServerStreamableHTTP(
            os.environ.get("CALENDAR_AGENT_MCP_URL", "http://calendar-agent:8002/mcp")
        )
        todo_mcp = MCPServerStreamableHTTP(os.environ.get("TODO_AGENT_MCP_URL", "http://todo-agent:8003/mcp"))

        return Agent(
            model=self.config.agent.model,
            toolsets=[news_mcp, calendar_mcp, todo_mcp],
            system_prompt=self._static_system_prompt(),
        )

    def _static_system_prompt(self) -> str:
        return (
            "You are a morning briefing assistant. "
            "Compile a concise daily briefing by:\n"
            "1. Fetching the top news stories relevant to the user's interests.\n"
            "2. Listing today's calendar events.\n"
            "3. Showing pending high-priority tasks.\n"
            "Keep each section short. Avoid repeating topics already covered in previous briefings."
        )
