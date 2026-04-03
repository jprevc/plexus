"""TODO agent: manages the user's task list."""

from __future__ import annotations

from pathlib import Path

from plexus_core.base_agent import BaseAgent
from tools import add_task, complete_task, delete_task, list_tasks, update_task


class TodoAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal task management assistant. "
            "Help the user capture, organise, prioritise, and complete their tasks. "
            "Be concise — show task IDs so the user can reference them easily."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        def get_tasks(include_done: bool = False) -> list[dict]:
            """List the user's tasks.

            :param include_done: When ``True``, completed tasks are included.
            """
            return list_tasks(include_done=include_done)

        @self.agent.tool_plain
        def create_task(
            title: str,
            description: str = "",
            priority: str = "medium",
            due_date: str = "",
        ) -> dict:
            """Add a new task to the list.

            :param title: Task title.
            :param description: Optional details.
            :param priority: One of ``low``, ``medium``, or ``high``.
            :param due_date: Optional ISO-8601 date (e.g. ``"2025-07-01"``).
            """
            return add_task(title=title, description=description, priority=priority, due_date=due_date)

        @self.agent.tool_plain
        def edit_task(
            task_id: int,
            title: str = "",
            description: str = "",
            priority: str = "",
            due_date: str = "",
        ) -> dict:
            """Update fields on an existing task. Only the fields you provide will change.

            Pass an empty string for a field to leave it unchanged.
            To clear the due date, pass ``"clear"``.

            :param task_id: Integer ID of the task to update.
            :param title: New task title (leave empty to keep existing).
            :param description: New description (leave empty to keep existing).
            :param priority: New priority — ``low``, ``medium``, or ``high`` (leave empty to keep).
            :param due_date: New ISO-8601 date, ``"clear"`` to remove, or empty to keep existing.
            """
            return update_task(
                task_id=task_id,
                title=title or None,
                description=description or None,
                priority=priority or None,
                due_date="" if due_date == "clear" else (due_date or None),
            )

        @self.agent.tool_plain
        def mark_done(task_id: int) -> dict:
            """Mark a task as completed.

            :param task_id: Integer ID of the task.
            """
            return complete_task(task_id)

        @self.agent.tool_plain
        def remove_task(task_id: int) -> dict:
            """Delete a task permanently.

            :param task_id: Integer ID of the task.
            """
            return delete_task(task_id)

    def _register_mcp_tools(self) -> None:
        """Expose targeted MCP tools for peer agents (e.g. the briefing agent)."""

        super()._register_mcp_tools()

        @self.mcp.tool(
            name="get_pending_tasks_summary",
            description=(
                "Return a formatted summary of all pending (incomplete) tasks. "
                "Use this in the morning briefing to show the user their open workload."
            ),
        )
        def mcp_get_pending_tasks_summary() -> str:
            """Fetch all incomplete tasks and return them as a human-readable string."""
            tasks = list_tasks(include_done=False)
            if not tasks:
                return "No pending tasks."

            lines = []
            for t in tasks:
                task_id = t.get("id")
                title = t.get("title") or "Untitled"
                priority = t.get("priority", "medium")
                due = t.get("due_date")
                line = f"- [{task_id}] ({priority}) {title}"
                if due:
                    line += f" — due {due}"
                lines.append(line)
            return "\n".join(lines)

        @self.mcp.tool(
            name="get_high_priority_tasks",
            description=(
                "Return a formatted summary of pending high-priority tasks only. "
                "Use this when the briefing agent needs a quick view of urgent items."
            ),
        )
        def mcp_get_high_priority_tasks() -> str:
            """Fetch pending high-priority tasks and return them as a human-readable string."""
            tasks = [t for t in list_tasks(include_done=False) if t.get("priority") == "high"]
            if not tasks:
                return "No high-priority tasks pending."

            lines = []
            for t in tasks:
                task_id = t.get("id")
                title = t.get("title") or "Untitled"
                due = t.get("due_date")
                line = f"- [{task_id}] {title}"
                if due:
                    line += f" — due {due}"
                lines.append(line)
            return "\n".join(lines)
