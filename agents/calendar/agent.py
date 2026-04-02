"""Calendar agent: manages Google Calendar via OAuth2 user credentials."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.base_agent import BaseAgent
from tools import create_event, delete_event, list_events, update_event


class CalendarAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal calendar assistant. "
            "Help the user view, create, update, and manage their calendar events. "
            "Always confirm times and dates before creating or modifying events. "
            "When creating events, use ISO-8601 datetime format including timezone offset. "
            "Respect stored preferences such as always adding travel time warnings. "
            "IMPORTANT: When a tool returns an error or a dict containing an 'error' key, "
            "you MUST relay the exact error message verbatim to the user. "
            "Do not summarise, paraphrase, or hide the error — show it word-for-word so the "
            "user can diagnose configuration problems immediately."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        def get_upcoming_events(
            max_results: int = 10,
            time_min: str = "",
            time_max: str = "",
            query: str = "",
        ) -> list[dict]:
            """List the user's calendar events.

            :param max_results: Maximum number of events to return.
            :param time_min: ISO-8601 start datetime filter; defaults to now.
            :param time_max: ISO-8601 end datetime filter; no upper bound if empty.
            :param query: Optional free-text search within event titles/descriptions.
            """
            return list_events(
                max_results=max_results,
                time_min=time_min or None,
                time_max=time_max or None,
                query=query or None,
            )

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
            :param start: ISO-8601 start datetime (e.g. "2025-06-01T10:00:00+02:00").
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
        def edit_event(
            event_id: str,
            summary: str = "",
            start: str = "",
            end: str = "",
            description: str = "",
            location: str = "",
        ) -> dict:
            """Update an existing calendar event. Only the fields you provide will change.

            :param event_id: The Google Calendar event ID (obtain from get_upcoming_events).
            :param summary: New event title (leave empty to keep existing).
            :param start: New ISO-8601 start datetime (leave empty to keep existing).
            :param end: New ISO-8601 end datetime (leave empty to keep existing).
            :param description: New description (leave empty to keep existing).
            :param location: New location (leave empty to keep existing).
            """
            return update_event(
                event_id=event_id,
                summary=summary or None,
                start=start or None,
                end=end or None,
                description=description or None,
                location=location or None,
            )

        @self.agent.tool_plain
        def remove_event(event_id: str) -> dict:
            """Delete a calendar event by its ID.

            :param event_id: The Google Calendar event ID.
            """
            return delete_event(event_id)

    def _register_mcp_tools(self) -> None:
        """Expose targeted MCP tools for peer agents (e.g. the briefing agent)."""

        super()._register_mcp_tools()

        @self.mcp.tool(
            name="get_todays_events",
            description=(
                "Return a formatted summary of today's calendar events. "
                "Useful for the morning briefing agent to include in daily digests."
            ),
        )
        def mcp_get_todays_events() -> str:
            """Fetch today's events and return them as a human-readable string."""
            now = datetime.now(timezone.utc)
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end_of_day = start_of_day + timedelta(days=1)
            events = list_events(
                max_results=20,
                time_min=start_of_day.isoformat(),
                time_max=end_of_day.isoformat(),
            )
            if not events:
                return "No events scheduled for today."
            if "error" in events[0]:
                return f"Calendar unavailable: {events[0]['error']}"

            lines = []
            for e in events:
                summary = e.get("summary") or "Untitled event"
                start = e.get("start") or ""
                # Show only the time portion for readability
                if "T" in start:
                    start = start.split("T")[1][:5]
                location = e.get("location")
                line = f"- {start}  {summary}"
                if location:
                    line += f" @ {location}"
                lines.append(line)
            return "\n".join(lines)

        @self.mcp.tool(
            name="get_upcoming_events_summary",
            description=(
                "Return a formatted summary of upcoming calendar events over the next N days. "
                "Use this when the briefing agent needs a forward-looking schedule."
            ),
        )
        def mcp_get_upcoming_events_summary(days: int = 7, max_results: int = 10) -> str:
            """Fetch upcoming events and return them as a human-readable string.

            :param days: How many days ahead to look (1–30).
            :param max_results: Maximum number of events to include.
            """
            days = min(max(1, days), 30)
            now = datetime.now(timezone.utc)
            end = now + timedelta(days=days)
            events = list_events(
                max_results=max_results,
                time_min=now.isoformat(),
                time_max=end.isoformat(),
            )
            if not events:
                return f"No events in the next {days} day(s)."
            if "error" in events[0]:
                return f"Calendar unavailable: {events[0]['error']}"

            lines = []
            for e in events:
                summary = e.get("summary") or "Untitled event"
                start = e.get("start") or ""
                date_part = start.split("T")[0] if "T" in start else start
                time_part = start.split("T")[1][:5] if "T" in start else "all-day"
                location = e.get("location")
                line = f"- {date_part} {time_part}  {summary}"
                if location:
                    line += f" @ {location}"
                lines.append(line)
            return "\n".join(lines)
