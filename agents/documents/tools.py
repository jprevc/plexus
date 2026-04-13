"""Documents agent tools: image transcription, chunking, and ingestion pipeline."""

from __future__ import annotations

import base64
import io
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from openai import AsyncOpenAI

from db import DocumentStore

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 600
_CHUNK_OVERLAP = 80


_REFUSAL_PHRASES = (
    "i'm unable to assist",
    "i cannot assist",
    "i can't assist",
    "i am unable to assist",
    "i'm not able to",
    "i cannot help",
    "i can't help",
    "i'm unable to help",
)


def _to_jpeg(image_bytes: bytes) -> bytes:
    """Convert any image format (including HEIC) to JPEG for OpenAI vision compatibility."""
    from PIL import Image
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        img = Image.open(io.BytesIO(image_bytes))
    except Exception as exc:
        raise ValueError(
            "Could not read this image. Please send it as JPEG, PNG, or WebP. "
            f"(Error: {exc})"
        ) from exc
    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


async def transcribe_image(client: AsyncOpenAI, image_bytes: bytes) -> tuple[str, str]:
    """Transcribe a document image and return (transcription, summary).

    Uses GPT-4o vision to extract all text from the image and produce a brief summary.
    Raises ValueError if the model refuses to process the image.
    """
    image_bytes = _to_jpeg(image_bytes)
    b64 = base64.standard_b64encode(image_bytes).decode()
    response = await client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a document transcription assistant. Your sole purpose is to read "
                    "and faithfully transcribe text from document images. You handle all types "
                    "of personal documents including financial records, tax documents, invoices, "
                    "receipts, letters, and contracts. Always transcribe completely and accurately."
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Please transcribe this document image.\n\n"
                            "1. Copy ALL visible text exactly as written, preserving "
                            "structure such as headings, tables, lists, and line breaks.\n"
                            "2. After the transcription, write a concise 1-2 sentence summary "
                            "describing what this document is.\n\n"
                            "Use this exact format:\n"
                            "TRANSCRIPTION:\n"
                            "[full document text]\n\n"
                            "SUMMARY:\n"
                            "[1-2 sentence description]"
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"},
                    },
                ],
            },
        ],
        max_tokens=4096,
    )

    content = (response.choices[0].message.content or "").strip()

    if any(phrase in content.lower() for phrase in _REFUSAL_PHRASES):
        raise ValueError(
            "The vision model declined to transcribe this image. "
            "Try a clearer photo with better lighting and contrast."
        )

    transcription = ""
    summary = ""
    if "TRANSCRIPTION:" in content and "SUMMARY:" in content:
        parts = content.split("SUMMARY:", 1)
        transcription = parts[0].replace("TRANSCRIPTION:", "").strip()
        summary = parts[1].strip()
    else:
        transcription = content
        summary = content[:200].strip() + ("..." if len(content) > 200 else "")

    return transcription, summary


def chunk_text(text: str, chunk_size: int = _CHUNK_SIZE, overlap: int = _CHUNK_OVERLAP) -> list[str]:
    """Split text into overlapping chunks, preferring sentence boundaries."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    sentences = re.split(r"(?<=[.!?])\s+", text)

    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current)
                tail = current[-overlap:] if len(current) > overlap else current
                current = f"{tail} {sentence}".strip()
            else:
                # Single sentence exceeds chunk_size — hard-split it
                while len(sentence) > chunk_size:
                    chunks.append(sentence[:chunk_size])
                    sentence = sentence[chunk_size - overlap:]
                current = sentence

    if current.strip():
        chunks.append(current.strip())

    return chunks


async def ingest_document(
    image_bytes: bytes,
    filename: str,
    user_id: str,
    store: DocumentStore,
    openai_client: AsyncOpenAI,
) -> dict:
    """Full ingestion pipeline: transcribe → save image → write SQLite row → embed chunks.

    Returns a dict with document metadata suitable for sending back to the user.
    """
    doc_id = uuid4().hex

    logger.info("Transcribing document '%s' for user %s", filename, user_id)
    transcription, summary = await transcribe_image(openai_client, image_bytes)

    image_filename = f"{doc_id}_{Path(filename).stem}.jpg"
    image_path = store.images_dir / image_filename
    image_path.write_bytes(image_bytes)
    logger.info("Saved image to %s", image_path)

    chunks = chunk_text(transcription)
    upload_date = datetime.now(timezone.utc).isoformat()

    await store.save_document(
        doc_id=doc_id,
        user_id=user_id,
        filename=filename,
        image_path=str(image_path),
        transcription=transcription,
        summary=summary,
        chunk_count=len(chunks),
    )

    await store.upsert_chunks(
        doc_id=doc_id,
        user_id=user_id,
        doc_name=filename,
        upload_date=upload_date,
        chunks=chunks,
    )

    logger.info("Ingested document %s (%d chunks)", doc_id, len(chunks))
    return {
        "document_id": doc_id,
        "filename": filename,
        "summary": summary,
        "chunk_count": len(chunks),
        "upload_date": upload_date,
    }
