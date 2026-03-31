"""Config agent: lets the user view and modify agent configurations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from shared.base_agent import BaseAgent
from tools import list_agent_configs, read_agent_config, restart_agent_container, write_agent_config


class ConfigAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a configuration management assistant for the personal agents system. "
            "You can read and update each agent's config.yaml and restart containers. "
            "Always confirm destructive changes (writes + restarts) with the user before proceeding. "
            "Warn the user that /var/run/docker.sock access gives container-level control."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        def get_all_configs() -> dict:
            """Return all agents' current configuration."""
            return list_agent_configs()

        @self.agent.tool_plain
        def get_config(agent_name: str) -> dict:
            """Read the configuration for a specific agent.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            """
            return read_agent_config(agent_name)

        @self.agent.tool_plain
        def update_config(agent_name: str, config: dict) -> dict:
            """Write a new configuration for a specific agent.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            :param config: The full config dict to write.
            """
            return write_agent_config(agent_name, config)

        @self.agent.tool_plain
        def restart_agent(agent_name: str) -> dict:
            """Restart an agent container to apply config changes.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            """
            return restart_agent_container(agent_name)
