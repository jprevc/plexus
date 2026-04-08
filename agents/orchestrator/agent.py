"""Orchestrator agent: routes user messages to specialist agents via MCP tools."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, Form, UploadFile
from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_ai.mcp import MCPServerStreamableHTTP

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

logger = logging.getLogger(__name__)


class OrchestratorAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _build_agent(self) -> Agent:
        news_mcp = MCPServerStreamableHTTP(
            os.environ.get("NEWS_AGENT_MCP_URL", "http://news-agent:8001/mcp/"),
            tool_prefix="news",
        )
        calendar_mcp = MCPServerStreamableHTTP(
            os.environ.get("CALENDAR_AGENT_MCP_URL", "http://calendar-agent:8002/mcp/"),
            tool_prefix="calendar",
        )
        tasks_mcp = MCPServerStreamableHTTP(
            os.environ.get("TASKS_AGENT_MCP_URL", "http://tasks-agent:8003/mcp/"),
            tool_prefix="tasks",
        )
        tutor_mcp = MCPServerStreamableHTTP(
            os.environ.get("TUTOR_AGENT_MCP_URL", "http://tutor-agent:8005/mcp/"),
            tool_prefix="tutor",
        )
        documents_mcp = MCPServerStreamableHTTP(
            os.environ.get("DOCUMENTS_AGENT_MCP_URL", "http://documents-agent:8007/mcp/"),
            tool_prefix="documents",
        )
        finance_mcp = MCPServerStreamableHTTP(
            os.environ.get("FINANCE_AGENT_MCP_URL", "http://finance-agent:8008/mcp/"),
            tool_prefix="finance",
        )
        return Agent(
            model=self.config.agent.model,
            toolsets=[news_mcp, calendar_mcp, tasks_mcp, tutor_mcp, documents_mcp, finance_mcp],
            system_prompt=f"{self._static_system_prompt()}\n\n{self._config_system_prompt()}",
        )

    def _static_system_prompt(self) -> str:
        return (
            "You are a general-purpose assistant that routes requests to specialist agents. "
            "Use the available tools to fulfil the user's request:\n"
            "- 'news_*' tools for questions about current events, news, or topic summaries.\n"
            "- 'calendar_*' tools for managing or querying calendar events and schedules.\n"
            "- 'tasks_*' tools for managing to-do items, tasks, and priorities.\n"
            "- 'tutor_*' tools for learning, explanations, tutorials, or educational content.\n"
            "- 'documents_*' tools for searching or retrieving stored personal documents "
            "(receipts, invoices, letters, tax documents, etc.). Always pass the user_id "
            "field (from the [user_id: ...] prefix in the message) when calling documents_* tools.\n"
            "- 'finance_*' tools for logging expenses, spending queries, financial summaries, and savings advice. "
            "Use finance_create_expense when the user describes a purchase or payment.\n"
            "Pick the most appropriate tool(s) based on the user's intent. "
            "You may call multiple tools in a single turn if the request spans several domains. "
            "If a request is ambiguous, make a reasonable assumption and proceed."
        )

    def _register_routes(self, app: FastAPI) -> None:
        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": self.config.agent.name}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await self._dynamic_system_prompt(req.user_id, req.message)

            message_history: list[ModelMessage] | None = None
            if req.history:
                try:
                    message_history = ModelMessagesTypeAdapter.validate_python(req.history)
                except Exception:
                    logger.warning("Failed to deserialise message history; ignoring.")

            prompt = req.message
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{req.message}"

            user_id_ctx = f"[user_id: {req.user_id}]"
            prompt = f"{user_id_ctx}\n{prompt}"

            try:
                async with self.agent.run_mcp_servers():
                    result = await self.agent.run(prompt, message_history=message_history)
            except Exception as exc:
                logger.exception("Orchestrator agent MCP run failed: %s", exc)
                return ChatResponse(
                    reply="Sorry, I could not process your request right now. One or more services are unavailable. Please try again later.",
                    message_history=[],
                )
            reply = str(result.output)
            serialized_history = ModelMessagesTypeAdapter.dump_python(result.new_messages(), mode="json")

            try:
                await self.memory.add(
                    messages=[
                        {"role": "user", "content": req.message},
                        {"role": "assistant", "content": reply},
                    ],
                    user_id=req.user_id,
                )
            except Exception:
                logger.debug("mem0 unavailable; skipping memory write.")
            return ChatResponse(reply=reply, message_history=serialized_history)

        @app.post("/ingest")
        async def ingest(
            file: UploadFile,
            user_id: str = Form(...),
            caption: str = Form(default=""),
        ) -> dict:
            """Classify an incoming file and forward it to the appropriate agent for ingestion."""
            file_bytes = await file.read()
            filename = file.filename or "upload"
            mime = file.content_type or "application/octet-stream"

            destination = await _classify_file(filename, mime, caption)
            logger.info(
                "Ingest classification: filename=%s mime=%s caption=%r → %s",
                filename, mime, caption, destination,
            )

            finance_url = os.environ.get("FINANCE_AGENT_URL", "http://finance-agent:8008")
            docs_url = os.environ.get("DOCUMENTS_AGENT_URL", "http://documents-agent:8007")

            try:
                async with httpx.AsyncClient() as client:
                    if destination == "receipt":
                        resp = await client.post(
                            f"{finance_url}/ingest/receipt",
                            data={"user_id": user_id, "caption": caption},
                            files={"file": (filename, file_bytes, mime)},
                            timeout=120.0,
                        )
                    elif destination == "statement":
                        resp = await client.post(
                            f"{finance_url}/ingest/statement",
                            data={"user_id": user_id},
                            files={"file": (filename, file_bytes, mime)},
                            timeout=180.0,
                        )
                    else:
                        resp = await client.post(
                            f"{docs_url}/ingest",
                            data={"user_id": user_id},
                            files={"file": (filename, file_bytes, mime)},
                            timeout=120.0,
                        )
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                logger.exception("File forwarding failed (destination=%s): %s", destination, exc)
                return {"error": str(exc)}


async def _classify_file(filename: str, mime: str, caption: str) -> str:
    """Ask the LLM to classify a file as 'receipt', 'statement', or 'document'.

    Returns one of: 'receipt', 'statement', 'document'.
    """
    client = AsyncOpenAI()
    response = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "system",
                "content": (
                    "Classify a file sent by a user into exactly one of these categories:\n"
                    "- 'receipt': a photo or image of a purchase receipt or expense\n"
                    "- 'statement': a bank statement or financial statement PDF\n"
                    "- 'document': anything else (letter, invoice, contract, ID, etc.)\n\n"
                    "Reply with only the single word: receipt, statement, or document."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Filename: {filename}\n"
                    f"MIME type: {mime}\n"
                    f"User caption: {caption or '(none)'}"
                ),
            },
        ],
        max_tokens=10,
    )
    classification = (response.choices[0].message.content or "document").strip().lower()
    if classification not in ("receipt", "statement", "document"):
        classification = "document"
    return classification
