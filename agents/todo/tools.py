"""TODO agent tools: SQLite-backed task CRUD."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path("/app/data/tasks.db")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            priority TEXT DEFAULT 'medium',
            done INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            due_date TEXT
        )
        """
    )
    conn.commit()
    return conn


def list_tasks(include_done: bool = False) -> list[dict[str, Any]]:
    """List tasks ordered by creation date descending.

    :param include_done: When ``True``, completed tasks are included in the results.
    """
    conn = _connect()
    query = "SELECT * FROM tasks" + ("" if include_done else " WHERE done = 0") + " ORDER BY created_at DESC"
    rows = conn.execute(query).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    due_date: str = "",
) -> dict[str, Any]:
    """Create a new task and return its record.

    :param title: Task title (required).
    :param description: Optional details about the task.
    :param priority: Importance level — one of ``low``, ``medium``, or ``high``.
    :param due_date: Optional ISO-8601 date string (e.g. ``"2025-07-01"``).
    """
    conn = _connect()
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        "INSERT INTO tasks (title, description, priority, created_at, due_date) VALUES (?, ?, ?, ?, ?)",
        (title, description, priority, now, due_date or None),
    )
    conn.commit()
    task_id = cursor.lastrowid
    conn.close()
    return {"id": task_id, "title": title, "priority": priority, "due_date": due_date}


def complete_task(task_id: int) -> dict[str, Any]:
    """Mark a task as done.

    :param task_id: Integer ID of the task to complete.
    """
    conn = _connect()
    conn.execute("UPDATE tasks SET done = 1 WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()
    return {"completed": task_id}


def update_task(
    task_id: int,
    title: str | None = None,
    description: str | None = None,
    priority: str | None = None,
    due_date: str | None = None,
) -> dict[str, Any]:
    """Update fields of an existing task (partial update — only provided fields change).

    :param task_id: Integer ID of the task to update.
    :param title: New task title (optional).
    :param description: New description (optional).
    :param priority: New priority — one of ``low``, ``medium``, or ``high`` (optional).
    :param due_date: New ISO-8601 due date string, or ``""`` to clear it (optional).
    """
    fields: list[str] = []
    values: list[Any] = []
    if title is not None:
        fields.append("title = ?")
        values.append(title)
    if description is not None:
        fields.append("description = ?")
        values.append(description)
    if priority is not None:
        fields.append("priority = ?")
        values.append(priority)
    if due_date is not None:
        fields.append("due_date = ?")
        values.append(due_date or None)

    if not fields:
        return {"error": "No fields to update were provided."}

    values.append(task_id)
    conn = _connect()
    conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", values)
    conn.commit()
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    if row is None:
        return {"error": f"Task {task_id} not found."}
    return dict(row)


def delete_task(task_id: int) -> dict[str, Any]:
    """Permanently delete a task.

    :param task_id: Integer ID of the task to delete.
    """
    conn = _connect()
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()
    return {"deleted": task_id}
