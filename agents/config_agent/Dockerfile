FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml .python-version ./
COPY shared/pyproject.toml shared/pyproject.toml
COPY gateway/pyproject.toml gateway/pyproject.toml
COPY agents/news/pyproject.toml agents/news/pyproject.toml
COPY agents/calendar/pyproject.toml agents/calendar/pyproject.toml
COPY agents/todo/pyproject.toml agents/todo/pyproject.toml
COPY agents/briefing/pyproject.toml agents/briefing/pyproject.toml
COPY agents/tutor/pyproject.toml agents/tutor/pyproject.toml
COPY agents/config_agent/pyproject.toml agents/config_agent/pyproject.toml

COPY uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace

COPY shared/ shared/
COPY agents/config_agent/ agents/config_agent/

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

WORKDIR /app/agents/config_agent
CMD ["python", "main.py"]
