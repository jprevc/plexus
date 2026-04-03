"""TODO agent service entrypoint."""

from __future__ import annotations

import uvicorn

from agent import TodoAgent
from plexus_core.observability import configure_logfire

configure_logfire("todo")


def create_app():
    return TodoAgent().app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8003, reload=False)
