"""Config agent tools: read/write agent config.yaml files and restart containers via Docker SDK.

Requires /var/run/docker.sock to be mounted into the container.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import docker
import yaml

WORKSPACE = Path("/workspace")  # mounted from project root in docker-compose.yml


def _config_path(agent_name: str) -> Path:
    if agent_name == "config":
        agent_name = "config_agent"
    return WORKSPACE / "agents" / agent_name / "config.yaml"


def read_agent_config(agent_name: str) -> dict[str, Any]:
    """Read an agent's config.yaml and return it as a dict.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    """
    path = _config_path(agent_name)
    if not path.exists():
        return {"error": f"Config not found: {path}"}
    return yaml.safe_load(path.read_text())


def write_agent_config(agent_name: str, config: dict[str, Any]) -> dict[str, str]:
    """Overwrite an agent's config.yaml with new values.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    :param config: Full config dict (must match the AgentConfig schema).
    """
    path = _config_path(agent_name)
    path.write_text(yaml.dump(config, default_flow_style=False))
    return {"written": str(path)}


def restart_agent_container(agent_name: str) -> dict[str, str]:
    """Restart an agent's Docker container so config changes take effect.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    """
    container_name = f"personal-agents-{agent_name}-agent-1"
    client = docker.from_env()
    try:
        container = client.containers.get(container_name)
        container.restart()
        return {"restarted": container_name}
    except docker.errors.NotFound:
        return {"error": f"Container not found: {container_name}"}


def list_agent_configs() -> dict[str, Any]:
    """Return all agents' current config.yaml contents as a single dict."""
    agents = ["news", "calendar", "todo", "briefing", "tutor", "config"]
    return {agent: read_agent_config(agent) for agent in agents}
