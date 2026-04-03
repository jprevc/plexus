"""Pydantic Settings loader.

Reads a config.yaml file alongside env vars. Each agent instantiates
AgentConfig with the path to its own config.yaml.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings


class AgentSection(BaseModel):
    name: str
    description: str = ""
    port: int = 8000
    model: str = "openai:gpt-4o-mini"
    schedule: Optional[str] = None  # cron expression, e.g. "0 7 * * *"
    telegram_notify: bool = False


class AgentConfig(BaseSettings):
    """Loaded from config.yaml (required) and environment variables."""

    agent: AgentSection
    tools: dict = {}

    # Injected from env
    openai_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: str = ""
    mem0_api_url: str = "http://mem0:8000"
    qdrant_url: str = "http://qdrant:6333"
    redis_url: str = "redis://redis:6379"

    @classmethod
    def from_yaml(cls, path: str | Path) -> "AgentConfig":
        raw = yaml.safe_load(Path(path).read_text())
        # Interpolate ${ENV_VAR} references inside the YAML values
        raw = _interpolate_env(raw)
        return cls(**raw)


def deep_merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge *overrides* into *base*, returning *base*.

    Nested dicts are merged recursively; all other values in *overrides*
    replace the corresponding key in *base*.
    """
    for key, value in overrides.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _interpolate_env(obj: object) -> object:
    if isinstance(obj, str):
        if obj.startswith("${") and obj.endswith("}"):
            var = obj[2:-1]
            return os.environ.get(var, obj)
        return obj
    if isinstance(obj, dict):
        return {k: _interpolate_env(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_interpolate_env(v) for v in obj]
    return obj
