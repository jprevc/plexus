"""News agent tools: NewsAPI fetch and web search."""

from __future__ import annotations

import os
from typing import Any

import httpx


async def fetch_top_headlines(
    query: str = "",
    category: str = "technology",
    country: str = "us",
    page_size: int = 5,
) -> list[dict[str, Any]]:
    """Fetch top headlines from NewsAPI.

    Returns a list of article dicts with keys: title, description, url, publishedAt.

    :param query: Optional search keywords. When provided, searches all articles
        instead of top headlines by category.
    :param category: News category when no query is given (technology, business,
        health, science, sports, entertainment).
    :param country: Two-letter country code for top-headlines endpoint.
    :param page_size: Maximum number of articles to return.
    """
    api_key = os.environ.get("NEWS_API_KEY", "")
    if not api_key:
        return [{"error": "NEWS_API_KEY not configured"}]

    params: dict[str, Any] = {
        "apiKey": api_key,
        "pageSize": page_size,
    }
    if query:
        params["q"] = query
    else:
        params["category"] = category
        params["country"] = country

    url = "https://newsapi.org/v2/top-headlines" if not query else "https://newsapi.org/v2/everything"
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        data = response.json()

    articles = data.get("articles", [])
    return [
        {
            "title": a.get("title"),
            "description": a.get("description"),
            "url": a.get("url"),
            "publishedAt": a.get("publishedAt"),
            "source": a.get("source", {}).get("name"),
        }
        for a in articles
    ]
