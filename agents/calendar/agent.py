"""Calendar agent: manages Google Calendar via a service account."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import create_event, delete_event, list_events


class CalendarAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal calendar assistant. "
            "Help the user view, create, and manage their calendar events. "
            "Always confirm times and dates before creating events. "
            "Respect stored preferences such as always adding travel time warnings."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        def get_upcoming_events(max_results: int = 10) -> list[dict]:
            """List the user's upcoming calendar events.

            :param max_results: Maximum number of events to return.
            """
            return list_events(max_results=max_results)

        @self.agent.tool_plain
        def add_event(
            summary: str,
            start: str,
            end: str,
            description: str = "",
            location: str = "",
        ) -> dict:
            """Create a new calendar event.

            :param summary: Event title.
            :param start: ISO-8601 start datetime.
            :param end: ISO-8601 end datetime.
            :param description: Optional description.
            :param location: Optional location.
            """
            return create_event(
                summary=summary,
                start=start,
                end=end,
                description=description,
                location=location,
            )

        @self.agent.tool_plain
        def remove_event(event_id: str) -> dict:
            """Delete a calendar event by its ID.

            :param event_id: The Google Calendar event ID.
            """
            return delete_event(event_id)
