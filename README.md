# Personal AI Agent Framework

A self-hosted, modular AI agent system accessible via Telegram. Each agent is an independent service (FastAPI + PydanticAI + APScheduler) with shared mem0 memory.

## Agents

| Agent | Port | Description |
|---|---|---|
| News | 8001 | Fetches and summarises news; sends daily digest |
| Calendar | 8002 | Manages Google Calendar via service account |
| TODO | 8003 | SQLite-backed task list (add, complete, delete) |
| Briefing | 8004 | Morning briefing via MCP calls to News/Calendar/TODO |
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
| `/home` | Show agent selection menu |
| `/news` | Switch to News agent |
| `/calendar` | Switch to Calendar agent |
| `/todo` | Switch to TODO agent |
| `/briefing` | Switch to Briefing agent |
| `/tutor` | Switch to Tutor agent |
| `/config` | Switch to Config agent |

## Architecture

See the architecture plan for full details. Key design points:

- **Gateway**: single Telegram bot with Redis-backed session routing.
- **MCP**: the Briefing agent queries News/Calendar/TODO agents as MCP tool servers.
- **Memory**: mem0 OSS (Qdrant-backed) with per-agent namespace `{agent}:{user_id}`.
- **Scheduling**: APScheduler embedded in each agent; sends Telegram messages directly via Bot API.
- **Google Calendar**: service account authentication — no OAuth expiry.
