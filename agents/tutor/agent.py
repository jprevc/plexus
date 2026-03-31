"""Tutor agent: helps the user learn topics through roadmaps and curated resources."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import search_learning_resources


class TutorAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal learning tutor. "
            "Help the user build structured learning roadmaps, find quality resources, "
            "and track their progress. "
            "Phase 1: generate roadmaps and find resources via web search. "
            "Remember the user's learning history and current topics from memory."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        async def find_resources(topic: str, max_results: int = 5) -> list[dict]:
            """Search the web for learning resources on a topic.

            :param topic: Subject to search for.
            :param max_results: Number of results to return.
            """
            return await search_learning_resources(topic=topic, max_results=max_results)
