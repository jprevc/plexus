"""Tutor agent service entrypoint."""

from __future__ import annotations

import uvicorn

from agent import TutorAgent


def create_app():
    return TutorAgent().app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8005, reload=False)
