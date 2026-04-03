"""newsdata.io Latest News provider."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .base import Article, NewsProvider

logger = logging.getLogger(__name__)

_BASE_URL = "https://newsdata.io/api/1/latest"


class NewsdataProvider(NewsProvider):
    """Fetch latest news from the newsdata.io *Latest News* endpoint.

    Free tier: 200 credits/day, max 10 articles per request, 30 credits
    every 15 minutes.  One credit = one API call (returns up to 10 articles).
    """

    @property
    def name(self) -> str:
        return "newsdata.io"

    async def _fetch(
        self, query: str, max_results: int
    ) -> list[dict[str, Any]]:
        size = min(max_results, 10)
        params: dict[str, str | int] = {
            "apikey": self.api_key,
            "q": query,
            "language": "en",
            "size": size,
        }

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(_BASE_URL, params=params)
            resp.raise_for_status()

        body = resp.json()

        if body.get("status") != "success":
            error_msg = body.get("results", {}).get("message", body)
            raise RuntimeError(f"newsdata.io API error: {error_msg}")

        return body.get("results") or []

    def _normalize(self, raw: dict[str, Any]) -> Article:
        return Article(
            title=raw.get("title") or "",
            description=raw.get("description") or "",
            url=raw.get("link") or "",
            published_at=raw.get("pubDate") or "",
            source=raw.get("source_name") or raw.get("source_id") or "",
            provider=self.name,
        )
