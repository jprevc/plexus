"""Documents agent: stores document images, transcribes them, and answers questions about their content."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Form, UploadFile
from openai import AsyncOpenAI
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessagesTypeAdapter

from plexus_core.base_agent import BaseAgent, ChatRequest, ChatResponse

from db import DocumentStore
from tools import chunk_text, ingest_document

logger = logging.getLogger(__name__)


@dataclass
class DocumentsDeps:
    user_id: str


class DocumentsAgent(BaseAgent):
    def __init__(self) -> None:
        self.store: DocumentStore | None = None
        self._openai_client: AsyncOpenAI | None = None
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_all_tools()

    # ------------------------------------------------------------------
    # Agent construction
    # ------------------------------------------------------------------

    def _build_agent(self) -> Agent:
        return Agent(
            model=self.config.agent.model,
            deps_type=DocumentsDeps,
            system_prompt=f"{self._static_system_prompt()}\n\n{self._config_system_prompt()}",
        )

    def _static_system_prompt(self) -> str:
        return (
            "You are a personal document assistant. You help the user store, search, "
            "and retrieve information from their uploaded documents.\n\n"
            "When the user asks about any topic, receipts, invoices, letters, tax documents, "
            "or any stored content — always call search_documents first to find relevant "
            "excerpts before answering. If you find matching content, cite the document name "
            "and relevant text in your response.\n\n"
            "Use list_documents to show what documents are available, and get_document to "
            "retrieve the full transcription of a specific document."
        )

    # ------------------------------------------------------------------
    # Tool registration
    # ------------------------------------------------------------------

    def _register_tools(self) -> None:
        agent = self

        @self.agent.tool
        async def search_documents(
            ctx: RunContext[DocumentsDeps],
            query: str,
            limit: int = 5,
        ) -> list[dict]:
            """Search stored documents by semantic similarity to the query.

            Always use this when the user asks about any topic that might be in a document.
            Returns relevant text chunks with document names, dates, and relevance scores.

            :param query: Natural-language search query (e.g. 'tax return 2024', 'insurance policy').
            :param limit: Maximum number of results to return (default 5, max 10).
            """
            if agent.store is None:
                return []
            return await agent.store.search_chunks(
                query, ctx.deps.user_id, min(limit, 10)
            )

        @self.agent.tool
        async def list_documents(
            ctx: RunContext[DocumentsDeps],
            limit: int = 10,
        ) -> list[dict]:
            """List the user's recently stored documents with metadata.

            :param limit: Maximum number of documents to return (default 10).
            """
            if agent.store is None:
                return []
            return await agent.store.list_documents(ctx.deps.user_id, limit)

        @self.agent.tool
        async def get_document(
            ctx: RunContext[DocumentsDeps],
            document_id: str,
        ) -> dict | None:
            """Retrieve the full transcription of a specific document by its ID.

            :param document_id: The document ID from list_documents or search_documents.
            """
            if agent.store is None:
                return None
            doc = await agent.store.get_document(document_id)
            if doc and doc.get("user_id") != ctx.deps.user_id:
                return None
            return doc

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def _register_mcp_tools(self) -> None:
        agent = self
        default_user = os.environ.get("USER_ID", "default")

        @self.mcp.tool(
            name="search_documents",
            description="Search the user's stored documents by topic or content.",
        )
        async def mcp_search_documents(query: str, limit: int = 5) -> list[dict]:
            if agent.store is None:
                return []
            return await agent.store.search_chunks(query, default_user, min(limit, 10))

        @self.mcp.tool(
            name="chat",
            description="Query the documents agent with a natural-language prompt.",
        )
        async def mcp_chat(prompt: str) -> str:
            deps = DocumentsDeps(user_id=default_user)
            result = await agent.agent.run(prompt, deps=deps)
            return str(result.output)

        @self.mcp.tool(
            name="store_document",
            description=(
                "Store a document's text content in the personal document archive for future search. "
                "Use this when the user uploads a letter, contract, invoice, report, or any document "
                "worth keeping. The content will be chunked and indexed for semantic search."
            ),
        )
        async def mcp_store_document(title: str, content: str) -> dict:
            if agent.store is None:
                return {"error": "Document store not initialised."}
            from datetime import datetime, timezone
            doc_id = uuid4().hex
            chunks = chunk_text(content)
            upload_date = datetime.now(timezone.utc).isoformat()
            summary = content[:200] + ("..." if len(content) > 200 else "")
            await agent.store.save_document(
                doc_id=doc_id,
                user_id=default_user,
                filename=title,
                image_path="",
                transcription=content,
                summary=summary,
                chunk_count=len(chunks),
            )
            await agent.store.upsert_chunks(
                doc_id=doc_id,
                user_id=default_user,
                doc_name=title,
                upload_date=upload_date,
                chunks=chunks,
            )
            return {"doc_id": doc_id, "title": title, "chunk_count": len(chunks)}

    # ------------------------------------------------------------------
    # FastAPI routes
    # ------------------------------------------------------------------

    def _register_routes(self, app: FastAPI) -> None:
        agent = self

        @app.get("/health")
        async def health() -> dict:
            return {"status": "ok", "agent": agent.config.agent.name}

        @app.post("/chat", response_model=ChatResponse)
        async def chat(req: ChatRequest) -> ChatResponse:
            memory_ctx = await agent._dynamic_system_prompt(req.user_id, req.message)

            message_history = None
            if req.history:
                try:
                    message_history = ModelMessagesTypeAdapter.validate_python(req.history)
                except Exception:
                    logger.warning("Failed to deserialise message history; ignoring.")

            prompt = req.message
            if memory_ctx:
                prompt = f"{memory_ctx}\n\n{req.message}"

            deps = DocumentsDeps(user_id=str(req.user_id))
            result = await agent.agent.run(prompt, message_history=message_history, deps=deps)
            reply = str(result.output)
            serialized_history = ModelMessagesTypeAdapter.dump_python(
                result.new_messages(), mode="json"
            )

            try:
                await agent.memory.add(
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
        ) -> dict:
            """Ingest a document image: transcribe, store metadata, and embed chunks."""
            if agent.store is None or agent._openai_client is None:
                return {"error": "Document store not initialised yet."}

            image_bytes = await file.read()
            filename = file.filename or f"document_{uuid4().hex[:8]}.jpg"

            try:
                result = await ingest_document(
                    image_bytes=image_bytes,
                    filename=filename,
                    user_id=user_id,
                    store=agent.store,
                    openai_client=agent._openai_client,
                )
            except Exception as exc:
                logger.exception("Document ingestion failed: %s", exc)
                return {"error": f"Ingestion failed: {exc}"}

            return result

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _on_startup(self) -> None:
        data_dir = os.environ.get("DATA_DIR", "/app/data")
        qdrant_url = os.environ.get("QDRANT_URL", "http://qdrant:6333")
        self._openai_client = AsyncOpenAI()
        self.store = DocumentStore(data_dir, qdrant_url, self._openai_client)
        await self.store.init()
        logger.info("DocumentStore initialised (data_dir=%s, qdrant=%s)", data_dir, qdrant_url)
        await super()._on_startup()

    async def _on_shutdown(self) -> None:
        await super()._on_shutdown()
        if self.store is not None:
            await self.store.close()
