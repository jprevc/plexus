import logging
import os
from collections.abc import Sequence

import logfire


def configure_logfire(service_name: str, *, httpx_excluded_urls: Sequence[str] | None = None) -> None:
    if httpx_excluded_urls:
        env_key = "OTEL_PYTHON_HTTPX_EXCLUDED_URLS"
        existing = [value.strip() for value in os.environ.get(env_key, "").split(",") if value.strip()]
        merged = existing.copy()
        for pattern in httpx_excluded_urls:
            cleaned = pattern.strip()
            if cleaned and cleaned not in merged:
                merged.append(cleaned)
        os.environ[env_key] = ",".join(merged)

    logfire.configure(service_name=service_name, send_to_logfire="if-token-present")
    logfire.instrument_pydantic_ai()
    logfire.instrument_httpx()
    logging.basicConfig(handlers=[logfire.LogfireLoggingHandler()])
