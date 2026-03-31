"""Personal-agents shared library.

Public API re-exported for convenient ``from shared import ...`` imports.
"""

from shared.base_agent import BaseAgent
from shared.config import AgentConfig, AgentSection
from shared.memory import Memory
from shared.telegram import send_message

__all__ = [
    "BaseAgent",
    "AgentConfig",
    "AgentSection",
    "Memory",
    "send_message",
]
