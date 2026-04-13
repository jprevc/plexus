FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libheif1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml .python-version ./
COPY core/pyproject.toml core/pyproject.toml
COPY gateway/pyproject.toml gateway/pyproject.toml
COPY agents/news/pyproject.toml agents/news/pyproject.toml
COPY agents/calendar/pyproject.toml agents/calendar/pyproject.toml
COPY agents/tasks/pyproject.toml agents/tasks/pyproject.toml
COPY agents/briefing/pyproject.toml agents/briefing/pyproject.toml
COPY agents/tutor/pyproject.toml agents/tutor/pyproject.toml
COPY agents/orchestrator/pyproject.toml agents/orchestrator/pyproject.toml
COPY agents/documents/pyproject.toml agents/documents/pyproject.toml
COPY uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace

COPY core/ core/
COPY agents/orchestrator/ agents/orchestrator/

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

WORKDIR /app/agents/orchestrator
CMD ["python", "main.py"]
