"""Finance Sheets agent service entrypoint."""

from __future__ import annotations

import logging

import uvicorn

from agent import FinanceSheetsAgent
from plexus_core.observability import configure_logfire

configure_logfire("finance_sheets")
logger = logging.getLogger(__name__)


def create_app():
    return FinanceSheetsAgent().app


app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8009, reload=False)
