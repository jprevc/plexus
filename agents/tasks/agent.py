"""Tasks agent: manages the user's task list via Todoist."""

from __future__ import annotations

from pathlib import Path

from plexus_core.base_agent import BaseAgent
from tools import add_task, complete_task, delete_task, list_tasks, quick_add_task, update_task


class TasksAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal task management assistant backed by Todoist. "
            "Help the user capture, organise, prioritise, and complete their tasks. "
            "Use quick_add for natural-language input (supports dates, labels, projects, priorities). "
            "Be concise — show task IDs so the user can reference them easily."
        )

    def _register_tools(self) -> None:
        @self._register_shared_tool
        def get_tasks(include_done: bool = False) -> list[dict]:
            """List the user's tasks from Todoist.

            :param include_done: When ``True``, completed tasks are included.
            """
            return list_tasks(include_done=include_done)

        @self._register_shared_tool
        def quick_add(text: str) -> dict:
            """Add a task using Todoist's Quick Add syntax with natural-language parsing.

            Todoist will automatically extract dates, labels, projects, and priorities
            from the text (e.g. ``"Buy milk #Shopping @groceries tomorrow p1"``).

            :param text: The task text using Quick Add syntax.
            """
            return quick_add_task(text)

        @self._register_shared_tool
        def create_task(
            title: str,
            description: str = "",
            priority: str = "medium",
            due_date: str = "",
        ) -> dict:
            """Add a new task to Todoist.

            :param title: Task title.
            :param description: Optional details.
            :param priority: One of ``low``, ``medium``, ``high``, or ``urgent``.
            :param due_date: Optional due date as a natural-language string (e.g. ``"tomorrow"``).
            """
            return add_task(title=title, description=description, priority=priority, due_date=due_date)

        @self._register_shared_tool
        def edit_task(
            task_id: str,
            title: str = "",
            description: str = "",
            priority: str = "",
            due_date: str = "",
            project_id: str = "",
        ) -> dict:
            """Update fields on an existing task. Only the fields you provide will change.

            Pass an empty string for a field to leave it unchanged.
            To clear the due date, pass ``"clear"``.

            :param task_id: String ID of the task to update.
            :param title: New task title (leave empty to keep existing).
            :param description: New description (leave empty to keep existing).
            :param priority: New priority — ``low``, ``medium``, ``high``, or ``urgent`` (leave empty to keep).
            :param due_date: New due date, ``"clear"`` to remove, or empty to keep existing.
            :param project_id: ID of the project to move the task to (leave empty to keep existing).
            """
            return update_task(
                task_id=task_id,
                title=title or None,
                description=description or None,
                priority=priority or None,
                due_date="" if due_date == "clear" else (due_date or None),
                project_id=project_id or None,
            )

        @self._register_shared_tool
        def mark_done(task_id: str) -> dict:
            """Mark a task as completed.

            :param task_id: String ID of the task.
            """
            return complete_task(task_id)

        @self._register_shared_tool
        def remove_task(task_id: str) -> dict:
            """Delete a task permanently.

            :param task_id: String ID of the task.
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
            tasks = [t for t in list_tasks(include_done=False) if t.get("priority") in ("high", "urgent")]
            if not tasks:
                return "No high-priority tasks pending."

            lines = []
            for t in tasks:
                task_id = t.get("id")
                title = t.get("title") or "Untitled"
                priority = t.get("priority", "high")
                due = t.get("due_date")
                line = f"- [{task_id}] ({priority}) {title}"
                if due:
                    line += f" — due {due}"
                lines.append(line)
            return "\n".join(lines)

