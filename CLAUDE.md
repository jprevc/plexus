# Plexus — CLAUDE.md

Plexus is a self-hosted personal AI agent framework accessible via Telegram. It is a modular multi-agent system where each agent is an independent service specialising in a domain (news, calendar, tasks, learning, documents, etc.). All agents share infrastructure (Redis, mem0 memory, Qdrant vectors) and communicate via MCP (Model Context Protocol).

## Architecture Overview

```
Telegram  →  Gateway  →  Redis (session + registry)
                    ↓
              Agent Router  →  /chat HTTP endpoint
                                      ↓
                               Agent (PydanticAI)
                               ├── PydanticAI tools (LLM-callable)
                               ├── MCP server (agent-to-agent)
                               ├── mem0 memory
                               └── APScheduler (cron tasks)
```

- **Gateway** (`gateway/`) — Telegram bot; routes messages to the user's active agent via Redis session lookup.
- **Core library** (`core/`) — Shared `BaseAgent`, `AgentRegistry`, `Memory`, `SessionManager`, config parsing.
- **Agents** (`agents/`) — Individual FastAPI/PydanticAI services. Each auto-registers in Redis on startup.
- **Infra** (`infra/`) — mem0 + Qdrant + Neo4j (graph DB for entity relationships).

### Agents

| Agent | Port | Purpose |
|-------|------|---------|
| news | 8001 | News aggregation & summarisation |
| calendar | 8002 | Google Calendar management |
| tasks | 8003 | Todoist task management |
| briefing | 8004 | Compiled morning briefing (scheduled) |
| tutor | 8005 | Learning assistant (web search + YouTube) |
| orchestrator | 8006 | Default agent — routes to specialist agents via MCP |
| documents | 8007 | Document upload, OCR, semantic search (Qdrant RAG) |

## Project Structure

```
plexus/
├── core/src/plexus_core/   # Shared library
│   ├── base_agent.py       # BaseAgent (all agents subclass this)
│   ├── registry.py         # Redis-backed agent discovery (TTL + heartbeat)
│   ├── memory.py           # mem0 client wrapper
│   ├── config.py           # YAML config with env-var substitution
│   ├── telegram.py         # Telegram utilities
│   └── observability.py    # Logfire tracing setup
├── gateway/
│   ├── main.py             # Telegram bot handler
│   ├── router.py           # Dynamic HTTP router to agents
│   └── session.py          # Redis session manager
├── agents/<name>/
│   ├── agent.py            # Agent logic (subclass of BaseAgent)
│   ├── main.py             # FastAPI app entrypoint
│   ├── config.yaml         # Agent metadata + tool config
│   └── Dockerfile
├── infra/                  # mem0 / qdrant / neo4j configs
├── docs/writing-agents.md  # Full guide for writing new agents
├── docker-compose.yml
├── pyproject.toml          # uv workspace definition
└── .env.example
```

## Development Setup

This project uses [uv](https://docs.astral.sh/uv/) for package management in a monorepo workspace.

```bash
# Install all workspace dependencies
uv sync

# Run a specific agent locally
cd agents/news && uv run python main.py

# Start the full stack (Docker)
docker compose up -d
```

Before the first Docker build, generate the lockfile:

```bash
uv lock
```

## Environment

Copy `.env.example` to `.env` and fill in:

| Variable | Purpose |
|----------|---------|
| `OPENAI_API_KEY` | LLM inference (required) |
| `TELEGRAM_BOT_TOKEN` | Telegram bot |
| `TELEGRAM_ALLOWED_USER_IDS` | Comma-separated allowed Telegram user IDs |
| `USER_TIMEZONE`, `USER_NAME`, `USER_LOCALE` | User context injected into prompts |
| `GOOGLE_TOKEN_FILE`, `GOOGLE_CALENDAR_ID` | Google Calendar OAuth2 credentials |
| `TODOIST_API_TOKEN` | Todoist tasks |
| `NEWSDATA_API_KEY`, `NEWSAPI_API_KEY`, `WORLDNEWS_API_KEY`, `SERPAPI_API_KEY` | News APIs |
| `YOUTUBE_API_KEY` | Tutor agent video search |
| `MEM0_API_URL`, `QDRANT_URL`, `NEO4J_PASSWORD` | Infrastructure |
| `LOGFIRE_TOKEN` | Observability (optional) |

## Writing a New Agent

See `docs/writing-agents.md` for the full guide. The minimal structure is:

```
agents/<name>/
├── pyproject.toml   # depends on plexus-core
├── config.yaml      # agent metadata + tool config
├── agent.py         # subclass BaseAgent
├── main.py          # app = AgentClass().app
└── Dockerfile
```

**config.yaml** fields:
```yaml
agent:
  name: my-agent
  description: "What this agent does"
  port: 8008
  model: openai:gpt-4o-mini
  schedule: "0 7 * * *"    # optional cron
  telegram_notify: false   # send scheduled output to Telegram
tools:
  some_key: ${SOME_ENV_VAR}
```

**agent.py** pattern:
```python
class MyAgent(BaseAgent):
    def __init__(self):
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _static_system_prompt(self) -> str:
        return "You are ..."

    def _register_tools(self):
        @self._register_shared_tool
        def my_tool(arg: str) -> dict:
            """Tool description visible to the LLM."""
            ...
```

`@self._register_shared_tool` registers the tool on both the PydanticAI agent (LLM-callable) and the MCP server (agent-to-agent callable). Use `@self.agent.tool_plain` or `@self.mcp.tool` for single-side registration.

Add the new agent to `docker-compose.yml` and it will auto-register in Redis and appear in the Telegram `/home` menu.

## Key Patterns

- **Agent discovery**: Agents register in Redis with a 60s TTL; heartbeat every 30s. Gateway reads registry to build the Telegram menu dynamically.
- **Inter-agent communication**: Orchestrator connects to specialist agents via `MCPServerStreamableHTTP` (FastMCP). Tool names are prefixed by agent (e.g. `news_get_headlines`).
- **Memory**: Each agent has a namespaced mem0 store at `{agent_name}:{user_id}`. Use `self.memory.add()` / `self.memory.search()`.
- **Session**: Gateway stores the user's active agent and per-agent message history (capped at 20 messages, 7-day TTL) in Redis.
- **Config hot-reload**: Every agent exposes an `update_config` tool; calling it rewrites `config.yaml` and rebuilds the PydanticAI agent without restart.
- **Scheduling**: Set `schedule` in `config.yaml` (cron expression); implement the scheduled logic in `_register_scheduled_tasks()`. Set `telegram_notify: true` to push the result to Telegram.

## Tech Stack

- **PydanticAI** — LLM agent framework
- **FastAPI + uvicorn** — HTTP server for each agent
- **FastMCP** — MCP server/client (inter-agent tool calls)
- **python-telegram-bot** — Telegram interface
- **Redis** — Session, registry, message history
- **mem0** — Semantic long-term memory
- **Qdrant** — Vector database
- **Neo4j** — Graph database (entity relationships)
- **APScheduler** — Cron scheduling inside agents
- **uv** — Workspace package manager
- **Logfire** — Observability / tracing (optional)
