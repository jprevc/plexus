"""Config agent: lets the user view and modify agent configurations."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import (
    get_container_status,
    list_agent_configs,
    patch_agent_config,
    read_agent_config,
    restart_agent_container,
    write_agent_config,
)


class ConfigAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        return (
            "You are a configuration management assistant for the personal agents system. "
            "You can read and update each agent's config.yaml and restart containers. "
            "Prefer patch_config over update_config unless the user explicitly asks to replace the whole file. "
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
            """Overwrite the entire configuration for a specific agent.

            Use ``patch_config`` instead when only changing specific fields,
            to avoid accidentally resetting values not mentioned by the user.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            :param config: The full config dict to write.
            """
            return write_agent_config(agent_name, config)

        @self.agent.tool_plain
        def patch_config(agent_name: str, updates: dict) -> dict:
            """Merge partial changes into an agent's config without touching other keys.

            Deep-merges *updates* into the existing config so that unmentioned
            fields are preserved. For example, passing
            ``{"agent": {"schedule": "0 9 * * *"}}`` changes only the schedule.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            :param updates: Partial config dict containing only the fields to change.
            """
            return patch_agent_config(agent_name, updates)

        @self.agent.tool_plain
        def restart_agent(agent_name: str) -> dict:
            """Restart an agent container to apply config changes.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``.
            """
            return restart_agent_container(agent_name)

        @self.agent.tool_plain
        def container_status(agent_name: str) -> dict:
            """Return the current Docker status of one or all agent containers.

            :param agent_name: One of: ``news``, ``calendar``, ``todo``,
                ``briefing``, ``tutor``, ``config``, or ``"all"``.
            """
            return get_container_status(agent_name)
