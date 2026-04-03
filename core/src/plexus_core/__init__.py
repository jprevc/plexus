"""Plexus core library.

Public API re-exported for convenient ``from plexus_core import ...`` imports.
"""

from plexus_core.base_agent import BaseAgent
from plexus_core.config import AgentConfig, AgentSection, deep_merge
from plexus_core.memory import Memory
from plexus_core.registry import AgentRegistry
from plexus_core.telegram import send_message

__all__ = [
    "BaseAgent",
    "AgentConfig",
    "AgentSection",
    "AgentRegistry",
    "deep_merge",
    "Memory",
    "send_message",
]
