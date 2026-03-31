"""Google Calendar tools using a service account (no OAuth expiry)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def _get_service():
    key_file = os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]
    credentials = service_account.Credentials.from_service_account_file(key_file, scopes=SCOPES)
    return build("calendar", "v3", credentials=credentials, cache_discovery=False)


def _calendar_id() -> str:
    return os.environ.get("GOOGLE_CALENDAR_ID", "primary")


def list_events(max_results: int = 10, time_min: str | None = None) -> list[dict[str, Any]]:
    """List upcoming calendar events.

    :param max_results: Maximum number of events to return.
    :param time_min: ISO-8601 start time filter; defaults to now.
    """
    service = _get_service()
    now = time_min or datetime.now(timezone.utc).isoformat()
    events_result = (
        service.events()
        .list(
            calendarId=_calendar_id(),
            timeMin=now,
            maxResults=max_results,
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    items = events_result.get("items", [])
    return [
        {
            "id": e.get("id"),
            "summary": e.get("summary"),
            "start": e.get("start", {}).get("dateTime") or e.get("start", {}).get("date"),
            "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
            "location": e.get("location"),
            "description": e.get("description"),
        }
        for e in items
    ]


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
    service = _get_service()
    body = {
        "summary": summary,
        "start": {"dateTime": start},
        "end": {"dateTime": end},
        "description": description,
        "location": location,
    }
    event = service.events().insert(calendarId=_calendar_id(), body=body).execute()
    return {"id": event.get("id"), "htmlLink": event.get("htmlLink")}


def delete_event(event_id: str) -> dict[str, str]:
    """Delete a calendar event by ID.

    :param event_id: The Google Calendar event ID.
    """
    service = _get_service()
    service.events().delete(calendarId=_calendar_id(), eventId=event_id).execute()
    return {"deleted": event_id}
