# Personal AI Agent Framework

> **Status:** an experiment from 2026: agents as FastAPI + PydanticAI services talking over MCP, with shared memory. Stopped once Claude Code's agents covered the same needs.

A self-hosted, modular AI agent system accessible via Telegram. Each agent is an independent service (FastAPI + PydanticAI + APScheduler) with shared mem0 memory.

## Agents

| Agent | Port | Description |
|---|---|---|
| News | 8001 | Fetches and summarises news; sends daily digest |
| Calendar | 8002 | Manages Google Calendar via service account |
| Tasks | 8003 | Todoist-backed task management (add, complete, delete, quick add) |
| Briefing | 8004 | Morning briefing via MCP calls to News/Calendar/Tasks |
| Tutor | 8005 | Learning roadmaps and resource discovery |
| Config | 8006 | Read/write agent configs and restart containers |

## Quick Start

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you haven't already.
2. Copy `.env.example` to `.env` and fill in your API keys.
3. For the Calendar agent, place your Google service account JSON at `agents/calendar/service_account.json` and share your calendar with the service account email.
4. Generate the lockfile (required before first Docker build):

```bash
uv lock
```

5. Start all services:

```bash
docker compose up -d
```

### Local development

```bash
# Install all workspace dependencies into a local .venv
uv sync

# Run a specific agent locally (example)
cd agents/news && uv run python main.py
```

4. Open Telegram and send `/home` to your bot to see the agent menu.

## Telegram Commands

| Command | Action |
|---|---|
| `/home` | Show agent selection menu (dynamically built from the registry) |
| `/<agent-name>` | Switch to any registered agent (e.g. `/news`, `/calendar`, `/tasks`) |

## Writing a custom agent

Plexus is designed to be extensible. Any service that subclasses `BaseAgent` from `plexus-core` and connects to the shared Redis instance will self-register and appear in the Telegram menu automatically.

See **[docs/writing-agents.md](docs/writing-agents.md)** for the full guide, including:

- Minimal agent example (subclass `BaseAgent`, register tools, run with uvicorn)
- Required `config.yaml` fields (`name`, `description`, `port`)
- How to depend on `plexus-core`
- Standalone Dockerfile template
- How to join a running stack via `docker-compose.override.yml`
- Exposing and consuming MCP tools for inter-agent communication

## Architecture

See the architecture plan for full details. Key design points:

- **Gateway**: single Telegram bot with Redis-backed session routing. Agents are discovered dynamically via the Redis registry.
- **Registry**: agents self-register in Redis on startup with a heartbeat-based TTL. The gateway queries the registry to build the Telegram command menu.
- **MCP**: the Briefing agent queries News/Calendar/Tasks agents as MCP tool servers.
- **Memory**: mem0 OSS (Qdrant-backed) with per-agent namespace `{agent}:{user_id}`.
- **Scheduling**: APScheduler embedded in each agent; sends Telegram messages directly via Bot API.
- **Google Calendar**: service account authentication — no OAuth expiry.
