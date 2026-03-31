"""Tutor agent tools — Phase 1: web search for learning resources and roadmap generation.

Phase 2 (GitHub API integration) is deferred.
"""

from __future__ import annotations

from typing import Any

import httpx


async def search_learning_resources(topic: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Search for learning resources (tutorials, docs, courses) on a topic.

    Uses the DuckDuckGo Instant Answer API (no key required) as a lightweight search.

    :param topic: Subject to search for (e.g. ``"Rust async programming"``).
    :param max_results: Maximum number of results to return.
    """
    url = "https://api.duckduckgo.com/"
    params = {
        "q": f"{topic} tutorial OR course OR documentation",
        "format": "json",
        "no_redirect": "1",
        "no_html": "1",
    }
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        data = response.json()

    results: list[dict[str, Any]] = []
    for item in data.get("RelatedTopics", [])[:max_results]:
        if "Text" in item and "FirstURL" in item:
            results.append({"title": item["Text"], "url": item["FirstURL"]})
    return results
