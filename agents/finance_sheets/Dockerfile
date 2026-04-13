FROM python:3.12-slim AS manifests
WORKDIR /app
COPY . .
RUN find . -type f \
    ! -name 'pyproject.toml' \
    ! -name 'uv.lock' \
    ! -name '.python-version' \
    -delete && \
    find . -mindepth 1 -empty -type d -delete

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
COPY --from=manifests /app .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace
COPY core/ core/
COPY agents/finance_sheets/ agents/finance_sheets/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
WORKDIR /app/agents/finance_sheets
CMD ["python", "main.py"]
