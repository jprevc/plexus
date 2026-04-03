# Writing a Plexus Agent

This guide explains how to build a third-party agent that plugs into a running Plexus stack. An external agent is a standalone Python service that registers itself in the shared Redis registry on startup; the gateway discovers it automatically and exposes it to users via Telegram.

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended) or pip
- Access to the Plexus Redis instance

## Project layout

A minimal agent needs four files:

```
my-agent/
├── pyproject.toml
├── config.yaml
├── agent.py
├── main.py
└── Dockerfile        # optional, for containerised deployment
```

## 1. Define dependencies (`pyproject.toml`)

Your agent depends on `plexus-core`, which provides the `BaseAgent` class, the registry client, memory integration, and the FastAPI/MCP scaffolding.

```toml
[project]
name = "plexus-my-agent"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "plexus-core @ git+https://github.com/<owner>/plexus.git#subdirectory=core",
    "uvicorn[standard]>=0.42",
]

[tool.uv]
package = false
```

> **Note:** Replace the git URL with the actual repository URL, or use a PyPI package name if `plexus-core` is published there.

## 2. Configure the agent (`config.yaml`)

Every agent needs at minimum a `name`, `description`, and `port`:

```yaml
agent:
  name: my-agent
  description: "A short sentence describing what this agent does"
  port: 9000
  model: openai:gpt-4o-mini
  # schedule: "0 7 * * *"      # optional cron expression for periodic tasks
  # telegram_notify: false      # set true if the agent sends proactive Telegram messages
```

The `tools` section is free-form YAML that your agent can read via `self.config.tools`:

```yaml
tools:
  some_api_key_env: SOME_API_KEY
  max_results: 10
```

### Config fields reference

| Field | Required | Default | Description |
|---|---|---|---|
| `agent.name` | yes | — | Unique identifier. Used as the Telegram command (`/my-agent`) and the Redis registry key. |
| `agent.description` | no | `""` | Shown in the Telegram agent-selection menu. |
| `agent.port` | no | `8000` | Port the HTTP server listens on. |
| `agent.model` | no | `openai:gpt-4o-mini` | PydanticAI model string. |
| `agent.schedule` | no | `None` | Cron expression for a recurring scheduled task. |
| `agent.telegram_notify` | no | `false` | Whether the scheduled task sends messages via Telegram. |

## 3. Implement the agent (`agent.py`)

Subclass `BaseAgent` and override hooks to add tools and customise the system prompt.

```python
from pathlib import Path
from plexus_core.base_agent import BaseAgent


class MyAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        """Return a static system prompt for the LLM."""
        return (
            "You are a helpful assistant that ..."
        )

    def _register_tools(self) -> None:
        """Register agent-specific tools on self.agent (PydanticAI)."""

        @self.agent.tool_plain
        async def greet(name: str) -> str:
            """Say hello to someone.

            :param name: The person's name.
            """
            return f"Hello, {name}!"
```

### Key extension points

| Method | Purpose |
|---|---|
| `_static_system_prompt()` | Return the static portion of the LLM system prompt. |
| `_register_tools()` | Register PydanticAI tools on `self.agent` (called by `_register_all_tools()`). |
| `_register_mcp_tools()` | Register MCP tools on `self.mcp` so other agents can call them. Call `super()._register_mcp_tools()` to keep the default `chat` tool. |
| `_on_config_reloaded()` | Hook called after `config.yaml` is re-read but before the agent is rebuilt. |

### Exposing MCP tools

Other agents (e.g. the briefing agent) can call your agent's tools via MCP. Override `_register_mcp_tools` to expose fine-grained tools:

```python
def _register_mcp_tools(self) -> None:
    super()._register_mcp_tools()

    @self.mcp.tool(
        name="do_something",
        description="A tool that peer agents can invoke via MCP.",
    )
    async def mcp_do_something(param: str) -> str:
        return f"Result for {param}"
```

## 4. Create the entrypoint (`main.py`)

```python
import uvicorn
from agent import MyAgent
from plexus_core.observability import configure_logfire

configure_logfire("my-agent")

def create_app():
    my_agent = MyAgent()
    # Optionally register a scheduled task:
    # my_agent.register_scheduled_task(some_async_fn)
    return my_agent.app

app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=9000, reload=False)
```

## 5. HTTP contract

`BaseAgent` provides these routes automatically:

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Returns `{"status": "ok", "agent": "<name>"}` |
| `POST` | `/chat` | Accepts `ChatRequest`, returns `ChatResponse` |
| `*` | `/mcp/*` | Streamable-HTTP MCP server for inter-agent tool calls |

### `POST /chat` request body

```json
{
  "user_id": "12345",
  "message": "What's the weather like?",
  "history": []
}
```

### `POST /chat` response body

```json
{
  "reply": "Here's the current weather...",
  "message_history": []
}
```

## 6. Containerise with Docker

Copy `Dockerfile.standalone` from the repository root, or use this template:

```dockerfile
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

COPY . .

CMD ["python", "main.py"]
```

Generate the lockfile before building:

```bash
uv lock
docker build -t my-agent .
```

## 7. Join a running Plexus stack

### Option A: Add to `docker-compose.override.yml`

Create a `docker-compose.override.yml` in the Plexus repository root:

```yaml
services:
  my-agent:
    build:
      context: /path/to/my-agent
    restart: unless-stopped
    env_file: .env
    environment:
      REDIS_URL: redis://redis:6379
      MEM0_API_URL: http://mem0:8000
    ports:
      - "9000:9000"
    depends_on:
      redis:
        condition: service_healthy
      mem0:
        condition: service_healthy
```

Then start everything:

```bash
docker compose up -d
```

### Option B: Run standalone on the same Docker network

```bash
docker run -d \
  --name my-agent \
  --network plexus_default \
  -e REDIS_URL=redis://redis:6379 \
  -e MEM0_API_URL=http://mem0:8000 \
  -e OPENAI_API_KEY=sk-... \
  my-agent
```

### What happens on startup

1. The agent registers itself in Redis under the key `plexus:agent:my-agent` with its URL, description, and port.
2. A background heartbeat refreshes the TTL (60 s) every 30 s.
3. The gateway discovers the new agent on the next `/home` command or `/<agent-name>` lookup.
4. On shutdown, the agent deregisters and the key expires.

### Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `REDIS_URL` | yes | `redis://redis:6379` | Redis connection URL for agent registration |
| `MEM0_API_URL` | no | `http://mem0:8000` | mem0 memory service URL |
| `OPENAI_API_KEY` | yes | — | OpenAI API key (or key for whichever model provider you use) |
| `AGENT_URL` | no | `http://{name}-agent:{port}` | Override the URL the agent registers in the registry |
| `LOGFIRE_TOKEN` | no | — | Logfire observability token |
| `USER_TIMEZONE` | no | `UTC` | Timezone for date/time in system prompts |
| `USER_NAME` | no | — | User's display name injected into system prompts |
| `USER_LOCALE` | no | — | User's locale injected into system prompts |
| `TELEGRAM_BOT_TOKEN` | conditional | — | Required if `telegram_notify: true` for scheduled tasks |
| `TELEGRAM_ALLOWED_USER_IDS` | conditional | — | Comma-separated Telegram user IDs |

## Full minimal example

```
weather-agent/
├── pyproject.toml
├── config.yaml
├── agent.py
├── main.py
└── Dockerfile
```

**`config.yaml`**:

```yaml
agent:
  name: weather
  description: "Current weather and forecasts"
  port: 9000
  model: openai:gpt-4o-mini
```

**`agent.py`**:

```python
from pathlib import Path
import httpx
from plexus_core.base_agent import BaseAgent


class WeatherAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        return "You are a weather assistant. Use the get_weather tool to fetch current conditions."

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        async def get_weather(city: str) -> dict:
            """Fetch current weather for a city.

            :param city: City name (e.g. "London").
            """
            async with httpx.AsyncClient() as client:
                resp = await client.get(
                    "https://wttr.in",
                    params={"q": city, "format": "j1"},
                )
                resp.raise_for_status()
                return resp.json()
```

**`main.py`**:

```python
import uvicorn
from agent import WeatherAgent
from plexus_core.observability import configure_logfire

configure_logfire("weather")

def create_app():
    return WeatherAgent().app

app = create_app()

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=9000, reload=False)
```

**`pyproject.toml`**:

```toml
[project]
name = "plexus-weather"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "plexus-core @ git+https://github.com/<owner>/plexus.git#subdirectory=core",
    "uvicorn[standard]>=0.42",
    "httpx>=0.28",
]

[tool.uv]
package = false
```

**`Dockerfile`**: Use the standalone template above.

Start it alongside the stack:

```bash
uv lock
docker compose -f docker-compose.yml -f docker-compose.override.yml up -d
```

The `/home` command in Telegram will now list **weather** alongside the built-in agents.
