"""Helper for agents to proactively push messages to Telegram.

Used by APScheduler callbacks (e.g. morning briefing, news digests) to send
messages without going through the gateway's request/response cycle.
"""

from __future__ import annotations

import os

import httpx


async def send_message(
    text: str,
    chat_id: str | int | None = None,
    token: str | None = None,
    parse_mode: str = "Markdown",
) -> dict:
    """Send a message to a Telegram chat via the Bot API.

    :param text: Message text (supports Markdown by default).
    :param chat_id: Telegram chat / user ID. Falls back to the first ID in
        ``TELEGRAM_ALLOWED_USER_IDS`` if not provided.
    :param token: Bot token. Reads ``TELEGRAM_BOT_TOKEN`` env var if omitted.
    :param parse_mode: Telegram parse mode (``Markdown`` or ``HTML``).
    """
    token = token or os.environ["TELEGRAM_BOT_TOKEN"]
    if chat_id is None:
        allowed = os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "")
        chat_id = int(allowed.split(",")[0].strip())

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode}

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(url, json=payload)
        if response.status_code == 400 and parse_mode:
            payload.pop("parse_mode")
            response = await client.post(url, json=payload)
        response.raise_for_status()
        return response.json()
