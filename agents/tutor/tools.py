"""Tutor agent tools — Phase 1: web search and YouTube resource discovery.

Phase 2 (GitHub API integration) is deferred.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from ddgs import DDGS


async def web_search_learning(
    topic: str,
    skill_level: str = "beginner",
    max_results: int = 6,
) -> list[dict[str, Any]]:
    """Search the web for learning resources on a topic.

    Uses DuckDuckGo full-text search to find tutorials, courses, documentation,
    and guides. Results are filtered for learning-oriented content by appending
    contextual search terms.

    :param topic: Subject to search for (e.g. ``"Rust async programming"``).
    :param skill_level: Learner level: ``"beginner"``, ``"intermediate"``, or
        ``"advanced"``. Adjusts the search query to surface appropriate content.
    :param max_results: Maximum number of results to return (1–10).
    """
    max_results = min(max(1, max_results), 10)

    level_hints = {
        "beginner": "tutorial introduction getting started guide",
        "intermediate": "tutorial guide best practices examples",
        "advanced": "deep dive advanced internals performance",
    }
    hint = level_hints.get(skill_level, level_hints["beginner"])
    query = f"{topic} {hint}"

    try:
        with DDGS() as ddgs:
            raw = list(ddgs.text(query, max_results=max_results))
        return [
            {
                "title": r.get("title"),
                "url": r.get("href"),
                "description": r.get("body"),
                "source": "web",
            }
            for r in raw
        ]
    except Exception as exc:
        return [{"error": f"Web search failed: {exc}", "source": "web"}]


async def search_youtube_videos(
    topic: str,
    max_results: int = 5,
) -> list[dict[str, Any]]:
    """Search YouTube for tutorial/course videos on a topic.

    Requires the ``YOUTUBE_API_KEY`` environment variable (YouTube Data API v3).
    Falls back to an informative error dict when the key is absent.

    :param topic: Subject to search for (e.g. ``"Python asyncio tutorial"``).
    :param max_results: Maximum number of videos to return (1–10).
    """
    api_key = os.environ.get("YOUTUBE_API_KEY", "")
    if not api_key:
        return [{"error": "YOUTUBE_API_KEY not configured", "source": "youtube"}]

    max_results = min(max(1, max_results), 10)
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "key": api_key,
        "q": f"{topic} tutorial",
        "part": "snippet",
        "type": "video",
        "videoEmbeddable": "true",
        "relevanceLanguage": "en",
        "maxResults": max_results,
    }

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        return [
            {
                "error": f"YouTube API returned HTTP {exc.response.status_code}: {exc.response.text[:200]}",
                "source": "youtube",
            }
        ]
    except Exception as exc:
        return [{"error": f"YouTube search failed: {exc}", "source": "youtube"}]

    results: list[dict[str, Any]] = []
    for item in data.get("items", []):
        snippet = item.get("snippet", {})
        video_id = item.get("id", {}).get("videoId", "")
        results.append(
            {
                "title": snippet.get("title"),
                "channel": snippet.get("channelTitle"),
                "description": snippet.get("description", "")[:200],
                "url": f"https://www.youtube.com/watch?v={video_id}" if video_id else None,
                "published": snippet.get("publishedAt", "")[:10],
                "source": "youtube",
            }
        )
    return results


async def search_learning_resources(
    topic: str,
    skill_level: str = "beginner",
    max_web: int = 5,
    max_youtube: int = 3,
) -> list[dict[str, Any]]:
    """Combined search: web + YouTube resources for a learning topic.

    Convenience wrapper that runs both searches and merges results.

    :param topic: Subject to search for.
    :param skill_level: ``"beginner"``, ``"intermediate"``, or ``"advanced"``.
    :param max_web: Maximum web results to include.
    :param max_youtube: Maximum YouTube results to include.
    """
    web_results = await web_search_learning(topic, skill_level=skill_level, max_results=max_web)
    yt_results = await search_youtube_videos(topic, max_results=max_youtube)
    return web_results + yt_results
