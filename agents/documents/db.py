"""DocumentStore: SQLite metadata + Qdrant vector search for document chunks."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import aiosqlite
from openai import AsyncOpenAI
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

logger = logging.getLogger(__name__)

_COLLECTION = "plexus_documents"
_VECTOR_SIZE = 1536  # text-embedding-3-small


class DocumentStore:
    def __init__(self, data_dir: str | Path, qdrant_url: str, openai_client: AsyncOpenAI) -> None:
        self._data_dir = Path(data_dir)
        self._db_path = self._data_dir / "documents.db"
        self._images_dir = self._data_dir / "images"
        self._qdrant = AsyncQdrantClient(url=qdrant_url)
        self._openai = openai_client

    @property
    def images_dir(self) -> Path:
        return self._images_dir

    async def init(self) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._images_dir.mkdir(parents=True, exist_ok=True)

        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    image_path TEXT NOT NULL,
                    transcription TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    upload_date TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            await db.commit()

        collections = await self._qdrant.get_collections()
        existing = {c.name for c in collections.collections}
        if _COLLECTION not in existing:
            await self._qdrant.create_collection(
                collection_name=_COLLECTION,
                vectors_config=VectorParams(size=_VECTOR_SIZE, distance=Distance.COSINE),
            )
            logger.info("Created Qdrant collection '%s'", _COLLECTION)

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        resp = await self._openai.embeddings.create(
            model="text-embedding-3-small",
            input=texts,
        )
        return [e.embedding for e in resp.data]

    async def save_document(
        self,
        doc_id: str,
        user_id: str,
        filename: str,
        image_path: str,
        transcription: str,
        summary: str,
        chunk_count: int,
    ) -> None:
        upload_date = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO documents
                    (id, user_id, filename, image_path, transcription, summary, upload_date, chunk_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_id, user_id, filename, image_path, transcription, summary, upload_date, chunk_count),
            )
            await db.commit()

    async def get_document(self, doc_id: str) -> dict | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM documents WHERE id = ?", (doc_id,)
            ) as cursor:
                row = await cursor.fetchone()
        return dict(row) if row else None

    async def list_documents(self, user_id: str, limit: int = 20) -> list[dict]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT id, user_id, filename, summary, upload_date, chunk_count
                FROM documents
                WHERE user_id = ?
                ORDER BY upload_date DESC
                LIMIT ?
                """,
                (user_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    async def upsert_chunks(
        self,
        doc_id: str,
        user_id: str,
        doc_name: str,
        upload_date: str,
        chunks: list[str],
    ) -> None:
        if not chunks:
            return
        embeddings = await self._embed(chunks)
        points = [
            PointStruct(
                id=str(uuid4()),
                vector=embedding,
                payload={
                    "document_id": doc_id,
                    "chunk_index": i,
                    "text": chunk,
                    "document_name": doc_name,
                    "upload_date": upload_date,
                    "user_id": user_id,
                },
            )
            for i, (chunk, embedding) in enumerate(zip(chunks, embeddings))
        ]
        await self._qdrant.upsert(collection_name=_COLLECTION, points=points)
        logger.info("Upserted %d chunks for document %s", len(points), doc_id)

    async def search_chunks(self, query: str, user_id: str, limit: int = 5) -> list[dict]:
        (embedding,) = await self._embed([query])
        results = await self._qdrant.query_points(
            collection_name=_COLLECTION,
            query=embedding,
            query_filter=Filter(
                must=[FieldCondition(key="user_id", match=MatchValue(value=user_id))]
            ),
            limit=limit,
        )
        return [
            {
                "document_id": hit.payload["document_id"],
                "document_name": hit.payload["document_name"],
                "chunk": hit.payload["text"],
                "relevance_score": round(hit.score, 3),
                "upload_date": hit.payload["upload_date"],
            }
            for hit in results.points
        ]

    async def close(self) -> None:
        await self._qdrant.close()
