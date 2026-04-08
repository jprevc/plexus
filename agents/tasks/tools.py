"""Tasks agent tools: Todoist-backed task management."""

from __future__ import annotations

import os
from typing import Any

from todoist_api_python.api import TodoistAPI
from todoist_api_python.models import Task

_PRIORITY_TO_TODOIST: dict[str, int] = {
    "low": 1,
    "medium": 2,
    "high": 3,
    "urgent": 4,
}
_PRIORITY_FROM_TODOIST: dict[int, str] = {v: k for k, v in _PRIORITY_TO_TODOIST.items()}

_api = TodoistAPI(os.environ["TODOIST_API_TOKEN"])


def _task_to_dict(task: Task) -> dict[str, Any]:
    """Convert a Todoist Task object to a plain dict for the LLM."""
    return {
        "id": task.id,
        "title": task.content,
        "description": task.description,
        "priority": _PRIORITY_FROM_TODOIST.get(task.priority, "medium"),
        "due_date": task.due.date if task.due else None,
        "labels": task.labels or [],
        "project_id": task.project_id,
        "is_completed": task.is_completed,
        "url": task.url,
    }


def list_tasks(include_done: bool = False) -> list[dict[str, Any]]:
    """List tasks from Todoist.

    :param include_done: When ``True``, completed tasks are included in the results.
    """
    results: list[dict[str, Any]] = []
    for page in _api.get_tasks():
        results.extend(_task_to_dict(t) for t in page)

    if include_done:
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        since = now - timedelta(weeks=6)
        for page in _api.get_completed_tasks_by_completion_date(since=since, until=now):
            results.extend(_task_to_dict(t) for t in page)

    return results


def add_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    due_date: str = "",
) -> dict[str, Any]:
    """Create a new task in Todoist and return its record.

    :param title: Task title (required).
    :param description: Optional details about the task.
    :param priority: Importance level — one of ``low``, ``medium``, ``high``, or ``urgent``.
    :param due_date: Optional due date as a natural-language string (e.g. ``"tomorrow"``, ``"next Monday"``).
    """
    todoist_priority = _PRIORITY_TO_TODOIST.get(priority, 2)

    kwargs: dict[str, Any] = {"description": description, "priority": todoist_priority}
    if due_date:
        kwargs["due_string"] = due_date

    task = _api.add_task(title, **kwargs)
    return _task_to_dict(task)


def quick_add_task(text: str) -> dict[str, Any]:
    """Create a task using Todoist's Quick Add syntax.

    Natural-language parsing extracts dates, labels, projects, and priorities
    from the text (e.g. ``"Buy milk #Shopping @groceries tomorrow p1"``).

    :param text: The task text using Quick Add syntax.
    """
    task = _api.add_task_quick(text)
    return _task_to_dict(task)


def update_task(
    task_id: str,
    title: str | None = None,
    description: str | None = None,
    priority: str | None = None,
    due_date: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Update fields of an existing task (partial update — only provided fields change).

    :param task_id: String ID of the task to update.
    :param title: New task title (optional).
    :param description: New description (optional).
    :param priority: New priority — one of ``low``, ``medium``, ``high``, or ``urgent`` (optional).
    :param due_date: New due date as a natural-language string, or ``""`` to clear it (optional).
    :param project_id: ID of the project to move the task to (optional).
    """
    kwargs: dict[str, Any] = {}

    if title is not None:
        kwargs["content"] = title
    if description is not None:
        kwargs["description"] = description
    if priority is not None:
        kwargs["priority"] = _PRIORITY_TO_TODOIST.get(priority, 2)
    if due_date is not None:
        kwargs["due_string"] = due_date if due_date else "no date"

    if project_id is not None:
        _api.move_task(task_id, project_id=project_id)

    if not kwargs:
        if project_id is not None:
            task = _api.get_task(task_id)
            return _task_to_dict(task)
        return {"error": "No fields to update were provided."}

    task = _api.update_task(task_id, **kwargs)
    return _task_to_dict(task)


def complete_task(task_id: str) -> dict[str, Any]:
    """Mark a task as done.

    :param task_id: String ID of the task to complete.
    """
    success = _api.complete_task(task_id)
    return {"completed": task_id, "success": success}


def delete_task(task_id: str) -> dict[str, Any]:
    """Permanently delete a task.

    :param task_id: String ID of the task to delete.
    """
    success = _api.delete_task(task_id)
    return {"deleted": task_id, "success": success}
