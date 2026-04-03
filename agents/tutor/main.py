"""Tutor agent service entrypoint.

Starts FastAPI (with /chat, /health, /mcp routes) via the BaseAgent scaffold.
No scheduled task is configured in Phase 1 — the tutor is purely on-demand.
"""

from __future__ import annotations

import uvicorn

from agent import TutorAgent
from plexus_core.observability import configure_logfire

configure_logfire("tutor")


def create_app():
    return TutorAgent().app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8005, reload=False)
