"""Orchestrator agent: routes user messages and files to specialist agents via MCP tools."""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import os
from pathlib import Path

import httpx
import pdfplumber
from fastapi import FastAPI, Form, UploadFile
from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_ai.mcp import MCPServerStreamableHTTP

# Shared HTTP client with a long timeout for MCP tool calls that trigger LLM inference
_MCP_HTTP_CLIENT = httpx.AsyncClient(timeout=180.0)

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

logger = logging.getLogger(__name__)


class OrchestratorAgent(BaseAgent):
    def __init__(self) -> None:
        self._openai: AsyncOpenAI | None = None
        self._mcp_exit_stack: contextlib.AsyncExitStack | None = None
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    def _build_agent(self) -> Agent:
        news_mcp = MCPServerStreamableHTTP(
            os.environ.get("NEWS_AGENT_MCP_URL", "http://news-agent:8001/mcp/"),
            tool_prefix="news",
            http_client=_MCP_HTTP_CLIENT,
        )
        calendar_mcp = MCPServerStreamableHTTP(
            os.environ.get("CALENDAR_AGENT_MCP_URL", "http://calendar-agent:8002/mcp/"),
            tool_prefix="calendar",
            http_client=_MCP_HTTP_CLIENT,
        )
        tasks_mcp = MCPServerStreamableHTTP(
            os.environ.get("TASKS_AGENT_MCP_URL", "http://tasks-agent:8003/mcp/"),
            tool_prefix="tasks",
            http_client=_MCP_HTTP_CLIENT,
        )
        tutor_mcp = MCPServerStreamableHTTP(
            os.environ.get("TUTOR_AGENT_MCP_URL", "http://tutor-agent:8005/mcp/"),
            tool_prefix="tutor",
            http_client=_MCP_HTTP_CLIENT,
        )
        documents_mcp = MCPServerStreamableHTTP(
            os.environ.get("DOCUMENTS_AGENT_MCP_URL", "http://documents-agent:8007/mcp/"),
            tool_prefix="documents",
            http_client=_MCP_HTTP_CLIENT,
        )
        finance_mcp = MCPServerStreamableHTTP(
            os.environ.get("FINANCE_SHEETS_AGENT_MCP_URL", "http://finance-sheets-agent:8009/mcp/"),
            tool_prefix="finance",
            http_client=_MCP_HTTP_CLIENT,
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
            "- 'documents_*' tools for searching or storing personal documents (contracts, letters, etc.).\n"
            "- 'finance_*' tools for tracking expenses, querying spending, and managing finances.\n"
            "Pick the most appropriate tool(s) based on the user's intent. "
            "You may call multiple tools in a single turn if the request spans several domains. "
            "If a request is ambiguous, make a reasonable assumption and proceed.\n\n"
            "When given transcribed content from a file the user uploaded:\n"
            "- Receipt or invoice → call finance_preview_receipt_text with the full transcribed text, "
            "then show the user a clear breakdown (merchant, date, total, items per category) and ask "
            "'Does this look correct? Reply to confirm or correct any categories.' "
            "Only call finance_ingest_receipt_text after the user explicitly confirms.\n"
            "- Bank statement → call finance_ingest_statement_text with the full transcribed text "
            "and report how many transactions were imported.\n"
            "- Document (letter, contract, report, etc.) → call documents_store_document to archive it.\n"
            "- Unclear → describe what you see and ask the user what to do with it."
        )

    async def _on_startup(self) -> None:
        self._openai = AsyncOpenAI()
        self._mcp_exit_stack = contextlib.AsyncExitStack()
        await self._mcp_exit_stack.enter_async_context(self.agent.run_mcp_servers())
        await super()._on_startup()

    async def _on_shutdown(self) -> None:
        if self._mcp_exit_stack:
            await self._mcp_exit_stack.aclose()
        await super()._on_shutdown()

    def _register_routes(self, app: FastAPI) -> None:
        agent_self = self

        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": agent_self.config.agent.name}

        @app.post("/ingest")
        async def ingest(
            file: UploadFile,
            user_id: str = Form(...),
            caption: str = Form(default=""),
        ) -> dict:
            """Transcribe an uploaded file and process it through the normal agent loop."""
            if agent_self._openai is None:
                return {"error": "OpenAI client not initialised."}

            file_bytes = await file.read()
            filename = file.filename or "upload"
            mime_type = file.content_type or "application/octet-stream"

            try:
                transcription = await _transcribe_file(file_bytes, mime_type, filename, agent_self._openai)
            except Exception as exc:
                logger.exception("File transcription failed: %s", exc)
                return {"error": f"Could not read file: {exc}"}

            caption_hint = f"\nUser note: {caption}" if caption else ""
            prompt = (
                f"The user uploaded a file named '{filename}'.{caption_hint}\n\n"
                f"Here is its content:\n\n{transcription}\n\n"
                "Use your tools to process it appropriately."
            )

            try:
                result = await agent_self.agent.run(prompt)
                serialized_history = ModelMessagesTypeAdapter.dump_python(
                    result.new_messages(), mode="json"
                )
                return {"reply": str(result.output), "message_history": serialized_history}
            except Exception as exc:
                logger.exception("Agent run after file ingestion failed: %s", exc)
                return {"error": str(exc)}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await agent_self._dynamic_system_prompt(req.user_id, req.message)

            message_history: list[ModelMessage] | None = None
            if req.history:
                try:
                    message_history = ModelMessagesTypeAdapter.validate_python(req.history)
                except Exception:
                    logger.warning("Failed to deserialise message history; ignoring.")

            prompt = req.message
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{req.message}"

            try:
                result = await agent_self.agent.run(prompt, message_history=message_history)
            except Exception as exc:
                logger.exception("Orchestrator agent MCP run failed: %s", exc)
                return ChatResponse(
                    reply="Sorry, I could not process your request right now. One or more services are unavailable. Please try again later.",
                    message_history=[],
                )
            reply = str(result.output)
            serialized_history = ModelMessagesTypeAdapter.dump_python(result.new_messages(), mode="json")

            try:
                await agent_self.memory.add(
                    messages=[
                        {"role": "user", "content": req.message},
                        {"role": "assistant", "content": reply},
                    ],
                    user_id=req.user_id,
                )
            except Exception:
                logger.debug("mem0 unavailable; skipping memory write.")
            return ChatResponse(reply=reply, message_history=serialized_history)


# ---------------------------------------------------------------------------
# File transcription
# ---------------------------------------------------------------------------

def _image_to_jpeg(image_bytes: bytes) -> bytes:
    """Convert any image format (including HEIC) to JPEG."""
    from PIL import Image
    import pillow_heif
    pillow_heif.register_heif_opener()
    img = Image.open(io.BytesIO(image_bytes))
    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


async def _transcribe_file(
    file_bytes: bytes,
    mime_type: str,
    filename: str,
    openai_client: AsyncOpenAI,
) -> str:
    """Extract text content from an image or PDF for the agent to reason about."""
    is_pdf = mime_type == "application/pdf" or filename.lower().endswith(".pdf")
    is_image = mime_type.startswith("image/") or any(
        filename.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif")
    )

    if is_image:
        jpeg_bytes = _image_to_jpeg(file_bytes)
        b64 = base64.b64encode(jpeg_bytes).decode()
        response = await openai_client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "Transcribe all visible text from this image exactly as it appears. "
                                "Preserve structure: headings, tables, lists, line items with prices. "
                                "Do not summarise — output the raw text content."
                            ),
                        },
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
        )
        return response.choices[0].message.content or ""

    elif is_pdf:
        text_pages: list[str] = []
        try:
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                for page in pdf.pages:
                    text_pages.append(page.extract_text() or "")
        except Exception:
            pass
        text = "\n".join(text_pages).strip()
        if text:
            return text
        # Scanned PDF fallback: send as image
        b64 = base64.b64encode(file_bytes).decode()
        response = await openai_client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Transcribe all text from this PDF page."},
                        {"type": "image_url", "image_url": {"url": f"data:application/pdf;base64,{b64}"}},
                    ],
                }
            ],
        )
        return response.choices[0].message.content or ""

    else:
        raise ValueError(f"Unsupported file type: {mime_type}. Please send an image or PDF.")
