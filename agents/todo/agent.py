"""TODO agent: manages the user's task list."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import add_task, complete_task, delete_task, list_tasks


class TodoAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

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
