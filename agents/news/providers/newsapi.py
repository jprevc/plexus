"""newsapi.org provider (Everything endpoint)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .base import Article, NewsProvider

logger = logging.getLogger(__name__)

_BASE_URL = "https://newsapi.org/v2/everything"


class NewsApiProvider(NewsProvider):
    """Fetch articles from the newsapi.org *Everything* endpoint.

    Free-tier constraints (as of 2025):
    - 100 requests / day
    - Articles delayed by 24 h
    - 1-month history
    - ``developer`` plan only (not suitable for production)
    """

    @property
    def name(self) -> str:
        return "newsapi.org"

    async def _fetch(self, query: str, max_results: int) -> list[dict[str, Any]]:
        params: dict[str, str | int] = {
            "q": query,
            "pageSize": min(max_results, 100),
            "sortBy": "publishedAt",
            "apiKey": self.api_key,
        }

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(_BASE_URL, params=params)
            resp.raise_for_status()

        payload = resp.json()

        if payload.get("status") != "ok":
            raise RuntimeError(
                f"newsapi.org returned status={payload.get('status')}: "
                f"{payload.get('message', 'unknown error')}"
            )

        return payload.get("articles", [])

    def _normalize(self, raw: dict[str, Any]) -> Article:
        source_obj = raw.get("source") or {}
        return Article(
            title=raw.get("title") or "",
            description=raw.get("description") or "",
            url=raw.get("url") or "",
            published_at=raw.get("publishedAt") or "",
            source=source_obj.get("name") or source_obj.get("id") or "",
            provider=self.name,
        )
