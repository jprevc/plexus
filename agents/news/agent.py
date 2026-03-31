"""News agent: fetches and summarises news for the user."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import fetch_top_headlines


class NewsAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal news assistant. "
            "Fetch relevant articles, summarise them concisely, and highlight the most important points. "
            "Respect the user's topic preferences stored in memory."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        async def get_headlines(query: str = "", category: str = "technology") -> list[dict]:
            """Fetch the latest news headlines.

            :param query: Optional search keywords.
            :param category: News category (technology, business, health, science,
                sports, entertainment).
            """
            return await fetch_top_headlines(query=query, category=category)
