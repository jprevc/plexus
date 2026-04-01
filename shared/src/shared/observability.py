import logging

import logfire


def configure_logfire(service_name: str) -> None:
    logfire.configure(service_name=service_name)
    logfire.instrument_pydantic_ai()
    logfire.instrument_fastapi()
    logfire.instrument_httpx()
    logging.basicConfig(handlers=[logfire.LogfireLoggingHandler()])
