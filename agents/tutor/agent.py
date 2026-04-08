"""Tutor agent: helps the user learn topics through roadmaps and curated resources.

Phase 1: roadmap generation + web / YouTube resource search.
Phase 2 (GitHub API integration) is deferred.
"""

from __future__ import annotations

from pathlib import Path

from plexus_core.base_agent import BaseAgent
from tools import search_learning_resources, search_youtube_videos, web_search_learning


class TutorAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal learning tutor. "
            "Help the user build structured, step-by-step learning roadmaps and find "
            "high-quality resources (articles, documentation, video tutorials). "
            "Always tailor recommendations to the user's current skill level and learning goals. "
            "When generating a roadmap, break the topic into logical phases with clear milestones. "
            "For each phase, suggest 2-3 concrete resources (mix of articles and videos). "
            "Remember the user's learning history, active topics, and skill levels from memory."
        )

    def _register_tools(self) -> None:
        @self._register_shared_tool
        async def find_resources(
            topic: str,
            skill_level: str = "beginner",
            max_web: int = 5,
            max_youtube: int = 3,
        ) -> list[dict]:
            """Search the web and YouTube for learning resources on a topic.

            Returns a combined list of web articles/tutorials and YouTube videos.

            :param topic: Subject to learn (e.g. ``"Rust async programming"``).
            :param skill_level: Learner level: ``"beginner"``, ``"intermediate"``,
                or ``"advanced"``.
            :param max_web: Maximum number of web results (1–10).
            :param max_youtube: Maximum number of YouTube videos (1–10).
            """
            return await search_learning_resources(
                topic=topic,
                skill_level=skill_level,
                max_web=max_web,
                max_youtube=max_youtube,
            )

        @self._register_shared_tool
        async def find_web_resources(
            topic: str,
            skill_level: str = "beginner",
            max_results: int = 6,
        ) -> list[dict]:
            """Search the web for tutorials, documentation, and guides on a topic.

            Use this when you want text-based resources only (articles, docs, courses).

            :param topic: Subject to search for.
            :param skill_level: ``"beginner"``, ``"intermediate"``, or ``"advanced"``.
            :param max_results: Maximum number of results (1–10).
            """
            return await web_search_learning(
                topic=topic,
                skill_level=skill_level,
                max_results=max_results,
            )

        @self._register_shared_tool
        async def find_youtube_tutorials(
            topic: str,
            max_results: int = 5,
        ) -> list[dict]:
            """Search YouTube for tutorial and course videos on a topic.

            Use this to supplement text resources with video walkthroughs.

            :param topic: Subject to search for (e.g. ``"FastAPI tutorial"``).
            :param max_results: Maximum number of videos (1–10).
            """
            return await search_youtube_videos(topic=topic, max_results=max_results)

    def _register_mcp_tools(self) -> None:
        """Expose MCP tools for peer agents (e.g. the briefing agent)."""
        super()._register_mcp_tools()

        @self.mcp.tool(
            name="get_learning_status",
            description=(
                "Return a summary of the user's active learning topics and recent progress. "
                "Used by the briefing agent to include a learning update in the morning digest."
            ),
        )
        async def mcp_get_learning_status(user_id: str) -> str:
            """Query memory for the user's current learning state.

            :param user_id: Telegram user ID to look up in memory.
            """
            try:
                memories = await self.memory.search(
                    "learning topics roadmap progress", user_id=user_id
                )
            except Exception:
                return "Learning status unavailable (memory service unreachable)."

            if not memories:
                return "No active learning topics found."

            lines = [f"- {m.get('memory', '')}" for m in memories if m.get("memory")]
            return "**Current learning status:**\n" + "\n".join(lines) if lines else "No active learning topics found."
