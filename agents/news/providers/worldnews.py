"""worldnewsapi.com provider (Search News endpoint)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import httpx

from .base import Article, NewsProvider

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.worldnewsapi.com/search-news"


class WorldNewsProvider(NewsProvider):
    """Fetch articles from the World News API *Search News* endpoint.

    Free-tier constraints:
    - 50 points / day
    - 1 request / second
    - 1-month article history
    """

    @property
    def name(self) -> str:
        return "worldnewsapi.com"

    async def _fetch(
        self, query: str, max_results: int
    ) -> list[dict[str, Any]]:
        params: dict[str, str | int] = {
            "text": query,
            "number": min(max_results, 100),
            "language": "en",
        }

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                _BASE_URL,
                params=params,
                headers={"x-api-key": self.api_key},
            )
            resp.raise_for_status()

        return resp.json().get("news", [])

    def _normalize(self, raw: dict[str, Any]) -> Article:
        url: str = raw.get("url") or ""
        source = ""
        if url:
            hostname = urlparse(url).hostname or ""
            source = hostname.removeprefix("www.")

        return Article(
            title=raw.get("title") or "",
            description=raw.get("summary") or (raw.get("text") or "")[:300],
            url=url,
            published_at=raw.get("publish_date") or "",
            source=source,
            provider=self.name,
        )
