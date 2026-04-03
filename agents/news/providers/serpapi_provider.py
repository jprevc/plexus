"""SerpApi Google News provider."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from .base import Article, NewsProvider

logger = logging.getLogger(__name__)

_BASE_URL = "https://serpapi.com/search"


class SerpApiProvider(NewsProvider):
    """Fetch news articles via SerpApi's Google News engine.

    Uses the ``engine=google_news`` endpoint which scrapes Google News.
    Since SerpApi's free tier is the most limited (100 searches/month),
    this provider is intended as a last-resort fallback in the chain.

    Parameters
    ----------
    api_key:
        SerpApi API key.  Falls back to the ``SERPAPI_API_KEY`` env-var.
    monthly_limit:
        Monthly search cap (default ``100`` matching the free tier).
    gl:
        Two-letter country code for Google News region (default ``"us"``).
    hl:
        Two-letter language code (default ``"en"``).
    """

    def __init__(
        self,
        api_key: str | None = None,
        monthly_limit: int = 100,
        gl: str = "us",
        hl: str = "en",
    ) -> None:
        resolved_key = api_key or os.getenv("SERPAPI_API_KEY", "")
        super().__init__(resolved_key, monthly_limit=monthly_limit)
        self.gl = gl
        self.hl = hl

    @property
    def name(self) -> str:
        return "serpapi.com"

    async def _fetch(
        self, query: str, max_results: int
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "engine": "google_news",
            "q": query,
            "gl": self.gl,
            "hl": self.hl,
            "api_key": self.api_key,
            "output": "json",
        }

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(_BASE_URL, params=params)
            resp.raise_for_status()

        data = resp.json()

        if "error" in data:
            raise RuntimeError(f"SerpApi error: {data['error']}")

        raw_results: list[dict[str, Any]] = []
        for item in data.get("news_results", []):
            if len(raw_results) >= max_results:
                break
            self._collect_articles(item, raw_results, max_results)

        return raw_results

    def _collect_articles(
        self,
        item: dict[str, Any],
        out: list[dict[str, Any]],
        limit: int,
    ) -> None:
        """Recursively extract flat articles from a news result item.

        Google News results may be flat (with ``title`` / ``link``) or
        grouped (with a ``highlight`` and nested ``stories``).  This
        helper handles both shapes.
        """
        if len(out) >= limit:
            return

        if "highlight" in item:
            out.append(item["highlight"])
            for story in item.get("stories", []):
                if len(out) >= limit:
                    return
                out.append(story)
        elif "stories" in item and "link" not in item:
            for story in item["stories"]:
                if len(out) >= limit:
                    return
                out.append(story)
        elif "link" in item:
            out.append(item)

    def _normalize(self, raw: dict[str, Any]) -> Article:
        source_info = raw.get("source") or {}
        source_name = (
            source_info.get("name", "") if isinstance(source_info, dict) else str(source_info)
        )

        return Article(
            title=raw.get("title", ""),
            description=raw.get("snippet", ""),
            url=raw.get("link", ""),
            published_at=raw.get("iso_date") or raw.get("date", ""),
            source=source_name,
            provider=self.name,
        )
