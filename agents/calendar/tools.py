"""Google Calendar tools using OAuth2 user credentials."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar"]

_service_cache: Any = None


def _get_service() -> Any:
    global _service_cache
    if _service_cache is not None:
        return _service_cache

    token_file = os.environ.get("GOOGLE_TOKEN_FILE", "")
    if not token_file:
        raise EnvironmentError("GOOGLE_TOKEN_FILE environment variable is not set.")
    if not os.path.exists(token_file):
        raise FileNotFoundError(
            f"OAuth token file not found: {token_file}. "
            "Run get_credentials.py first to generate token.json, "
            "then mount it into the container."
        )

    creds = Credentials.from_authorized_user_file(token_file, SCOPES)

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        with open(token_file, "w") as f:
            f.write(creds.to_json())

    _service_cache = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return _service_cache


def _calendar_id() -> str:
    return os.environ.get("GOOGLE_CALENDAR_ID", "primary")


def _format_event(e: dict) -> dict[str, Any]:
    """Extract the most useful fields from a raw Calendar API event object."""
    return {
        "id": e.get("id"),
        "summary": e.get("summary"),
        "start": e.get("start", {}).get("dateTime") or e.get("start", {}).get("date"),
        "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
        "location": e.get("location"),
        "description": e.get("description"),
        "status": e.get("status"),
        "htmlLink": e.get("htmlLink"),
    }


def list_events(
    max_results: int = 10,
    time_min: str | None = None,
    time_max: str | None = None,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """List upcoming calendar events.

    :param max_results: Maximum number of events to return.
    :param time_min: ISO-8601 start time filter; defaults to now (UTC).
    :param time_max: ISO-8601 end time filter; no upper bound if omitted.
    :param query: Free-text search term to filter events by title/description.
    """
    try:
        service = _get_service()
    except (EnvironmentError, FileNotFoundError) as exc:
        return [{"error": str(exc)}]

    now = time_min or datetime.now(timezone.utc).isoformat()
    kwargs: dict[str, Any] = {
        "calendarId": _calendar_id(),
        "timeMin": now,
        "maxResults": max_results,
        "singleEvents": True,
        "orderBy": "startTime",
    }
    if time_max:
        kwargs["timeMax"] = time_max
    if query:
        kwargs["q"] = query

    try:
        events_result = service.events().list(**kwargs).execute()
    except HttpError as exc:
        logger.error("Google Calendar API error listing events: %s", exc)
        return [{"error": f"Google Calendar API error: {exc}"}]

    return [_format_event(e) for e in events_result.get("items", [])]


def create_event(
    summary: str,
    start: str,
    end: str,
    description: str = "",
    location: str = "",
) -> dict[str, Any]:
    """Create a new calendar event.

    :param summary: Event title.
    :param start: ISO-8601 start datetime (e.g. ``"2025-06-01T10:00:00+02:00"``).
    :param end: ISO-8601 end datetime.
    :param description: Optional event description.
    :param location: Optional location string.
    """
    try:
        service = _get_service()
    except (EnvironmentError, FileNotFoundError) as exc:
        return {"error": str(exc)}

    body: dict[str, Any] = {
        "summary": summary,
        "start": {"dateTime": start},
        "end": {"dateTime": end},
    }
    if description:
        body["description"] = description
    if location:
        body["location"] = location

    try:
        event = service.events().insert(calendarId=_calendar_id(), body=body).execute()
        return {"id": event.get("id"), "htmlLink": event.get("htmlLink"), "summary": event.get("summary")}
    except HttpError as exc:
        logger.error("Google Calendar API error creating event: %s", exc)
        return {"error": f"Google Calendar API error: {exc}"}


def update_event(
    event_id: str,
    summary: str | None = None,
    start: str | None = None,
    end: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """Update an existing calendar event (partial patch — only provided fields change).

    :param event_id: The Google Calendar event ID.
    :param summary: New event title (optional).
    :param start: New ISO-8601 start datetime (optional).
    :param end: New ISO-8601 end datetime (optional).
    :param description: New description (optional).
    :param location: New location (optional).
    """
    try:
        service = _get_service()
    except (EnvironmentError, FileNotFoundError) as exc:
        return {"error": str(exc)}

    patch: dict[str, Any] = {}
    if summary is not None:
        patch["summary"] = summary
    if start is not None:
        patch["start"] = {"dateTime": start}
    if end is not None:
        patch["end"] = {"dateTime": end}
    if description is not None:
        patch["description"] = description
    if location is not None:
        patch["location"] = location

    if not patch:
        return {"error": "No fields to update were provided."}

    try:
        event = (
            service.events()
            .patch(calendarId=_calendar_id(), eventId=event_id, body=patch)
            .execute()
        )
        return {"id": event.get("id"), "htmlLink": event.get("htmlLink"), "summary": event.get("summary")}
    except HttpError as exc:
        logger.error("Google Calendar API error updating event %s: %s", event_id, exc)
        return {"error": f"Google Calendar API error: {exc}"}


def delete_event(event_id: str) -> dict[str, str]:
    """Delete a calendar event by ID.

    :param event_id: The Google Calendar event ID.
    """
    try:
        service = _get_service()
    except (EnvironmentError, FileNotFoundError) as exc:
        return {"error": str(exc)}

    try:
        service.events().delete(calendarId=_calendar_id(), eventId=event_id).execute()
        return {"deleted": event_id}
    except HttpError as exc:
        logger.error("Google Calendar API error deleting event %s: %s", event_id, exc)
        return {"error": f"Google Calendar API error: {exc}"}
