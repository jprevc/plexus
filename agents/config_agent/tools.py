"""Config agent tools: read/write agent config.yaml files and restart containers via Docker SDK.

Requires /var/run/docker.sock to be mounted into the container.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import docker
import yaml

WORKSPACE = Path("/workspace")  # mounted from project root in docker-compose.yml

# All known agent names (short form used in tool parameters)
_KNOWN_AGENTS = ["news", "calendar", "todo", "briefing", "tutor", "config"]

# Map short agent name → docker-compose service name
_SERVICE_NAME: dict[str, str] = {
    "news": "news-agent",
    "calendar": "calendar-agent",
    "todo": "todo-agent",
    "briefing": "briefing-agent",
    "tutor": "tutor-agent",
    "config": "config-agent",
}


def _config_path(agent_name: str) -> Path:
    dir_name = "config_agent" if agent_name == "config" else agent_name
    return WORKSPACE / "agents" / dir_name / "config.yaml"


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
    """Overwrite an agent's config.yaml with the provided config dict.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    :param config: Full config dict to write (must match the AgentConfig schema).
    """
    path = _config_path(agent_name)
    path.write_text(yaml.dump(config, default_flow_style=False, allow_unicode=True))
    return {"written": str(path)}


def patch_agent_config(agent_name: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Merge *updates* into an agent's existing config.yaml (deep merge).

    Only the keys present in *updates* are changed; all other keys are preserved.
    Nested dicts are merged recursively, not replaced wholesale.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    :param updates: Partial config dict. For example,
        ``{"agent": {"schedule": "0 9 * * *"}}`` updates only the schedule.
    :returns: The resulting config after the merge.
    """
    existing = read_agent_config(agent_name)
    if "error" in existing:
        return existing
    merged = _deep_merge(copy.deepcopy(existing), updates)
    write_agent_config(agent_name, merged)
    return merged


def _deep_merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge *overrides* into *base*, returning *base*."""
    for key, value in overrides.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def restart_agent_container(agent_name: str) -> dict[str, str]:
    """Restart an agent's Docker container so config changes take effect.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.
    """
    service = _SERVICE_NAME.get(agent_name)
    if service is None:
        return {"error": f"Unknown agent: {agent_name}. Choose from {_KNOWN_AGENTS}"}
    container_name = f"personal-agents-{service}-1"
    client = docker.from_env()
    try:
        container = client.containers.get(container_name)
        container.restart()
        return {"restarted": container_name, "status": "ok"}
    except docker.errors.NotFound:
        return {"error": f"Container not found: {container_name}"}
    except docker.errors.DockerException as exc:
        return {"error": f"Docker error: {exc}"}


def get_container_status(agent_name: str) -> dict[str, str]:
    """Return the current Docker status of an agent container.

    :param agent_name: One of: ``news``, ``calendar``, ``todo``, ``briefing``,
        ``tutor``, ``config``.  Pass ``"all"`` to get status for every agent.
    """
    if agent_name == "all":
        return {name: _single_container_status(name) for name in _KNOWN_AGENTS}
    return {agent_name: _single_container_status(agent_name)}


def _single_container_status(agent_name: str) -> str:
    service = _SERVICE_NAME.get(agent_name)
    if service is None:
        return f"unknown agent: {agent_name}"
    container_name = f"personal-agents-{service}-1"
    client = docker.from_env()
    try:
        container = client.containers.get(container_name)
        return container.status  # e.g. "running", "exited", "restarting"
    except docker.errors.NotFound:
        return "not found"
    except docker.errors.DockerException as exc:
        return f"error: {exc}"


def list_agent_configs() -> dict[str, Any]:
    """Return all agents' current config.yaml contents as a single dict."""
    return {agent: read_agent_config(agent) for agent in _KNOWN_AGENTS}
