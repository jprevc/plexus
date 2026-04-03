"""News agent: fetches and summarises news for the user."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from shared.base_agent import BaseAgent
from tools import fetch_article_text, fetch_rss_feed

from providers import (
    NewsdataProvider,
    NewsApiProvider,
    NewsProvider,
    WorldNewsProvider,
    SerpApiProvider,
)

logger = logging.getLogger(__name__)

_PROVIDER_FACTORIES: dict[str, tuple[str, type]] = {
    "newsdata": ("NEWSDATA_API_KEY", NewsdataProvider),
    "newsapi": ("NEWSAPI_API_KEY", NewsApiProvider),
    "worldnews": ("WORLDNEWS_API_KEY", WorldNewsProvider),
    "serpapi": ("SERPAPI_API_KEY", SerpApiProvider),
}


class NewsAgent(BaseAgent):
    def __init__(self) -> None:
        self._providers: dict[str, tuple[NewsProvider, str]] = {}
        super().__init__(Path(__file__).parent / "config.yaml")
        self._providers = self._build_providers()
        self._rebuild_system_prompt()
        self._register_tools()

    def _rebuild_system_prompt(self) -> None:
        """Re-apply the system prompt now that providers are available."""
        if self._providers:
            self.agent = self._build_agent()

    def _build_providers(self) -> dict[str, tuple[NewsProvider, str]]:
        """Build a mapping of provider name -> (instance, description)."""
        provider_configs: list[dict[str, Any]] = self.config.tools.get(
            "news_providers", []
        )
        if not provider_configs:
            return {}

        providers: dict[str, tuple[NewsProvider, str]] = {}
        for entry in provider_configs:
            name = entry.get("name", "")
            if name not in _PROVIDER_FACTORIES:
                logger.warning("Unknown news provider %r in config, skipping", name)
                continue

            env_var, cls = _PROVIDER_FACTORIES[name]
            api_key = os.environ.get(env_var, "")
            if not api_key:
                logger.info(
                    "No API key (%s) for provider %r, skipping", env_var, name
                )
                continue

            limits: dict[str, int] = {}
            if "daily_limit" in entry:
                limits["daily_limit"] = entry["daily_limit"]
            if "monthly_limit" in entry:
                limits["monthly_limit"] = entry["monthly_limit"]

            description = entry.get("description", "")
            providers[name] = (cls(api_key=api_key, **limits), description)

        if not providers:
            logger.warning("No news API providers configured with valid keys")

        return providers

    def _static_system_prompt(self) -> str:
        rss_feeds: list[dict[str, str]] = self.config.tools.get("rss_feeds", [])
        pinned_hint = ""
        if rss_feeds:
            lines = ["\nPinned RSS feeds (always fetch these for local or regional news):"]
            for feed in rss_feeds:
                url = feed.get("url", "")
                description = feed.get("description", "")
                if description:
                    lines.append(f"  - {url}: {description}")
                else:
                    lines.append(f"  - {url}")
            pinned_hint = "\n".join(lines)
        provider_hint = ""
        if self._providers:
            lines = [
                "\nAvailable news providers (pass the provider name to search_news):"
            ]
            for name, (instance, description) in self._providers.items():
                tracker = instance.rate_tracker
                daily = tracker.daily_remaining
                monthly = tracker.monthly_remaining
                if daily is not None:
                    budget = f"{daily} daily requests remaining"
                elif monthly is not None:
                    budget = f"{monthly} monthly requests remaining"
                else:
                    budget = "unlimited"
                lines.append(f"  - {name}: {description} [{budget}]")
            lines.append(
                "Choose the most appropriate provider based on the user's query."
            )
            provider_hint = "\n".join(lines)
        return (
            "You are a personal news assistant. "
            "Fetch relevant articles, summarise them concisely, and highlight the most important points. "
            "Respect the user's topic preferences stored in memory. "
            "Call get_rss_feed on RSS/Atom feed URLs to fetch articles. "
            "Use get_article_text to retrieve the full body of an article when a deeper summary is needed."
            f"{pinned_hint}"
            f"{provider_hint}"
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        async def get_article_text(url: str) -> dict:
            """Fetch and extract the full text of a web article.

            Use this to get more detail from a headline URL before summarising.

            :param url: URL of the article to fetch.
            """
            return await fetch_article_text(url=url)

        @self.agent.tool_plain
        async def get_rss_feed(url: str, max_items: int = 10) -> list[dict]:
            """Fetch and parse an RSS feed by URL.

            Use this to retrieve news from configured RSS sources or any RSS/Atom feed.
            Returns a list of articles with title, description, url, publishedAt, and source.

            :param url: URL of the RSS or Atom feed.
            :param max_items: Maximum number of items to return (1–20).
            """
            max_items = min(max(1, max_items), 20)
            return await fetch_rss_feed(url=url, max_items=max_items)

        if self._providers:
            providers = self._providers

            @self.agent.tool_plain
            async def search_news(
                query: str, provider: str, max_results: int = 10
            ) -> list[dict]:
                """Search for news articles using a specific provider.

                :param query: Topic or keywords to search for.
                :param provider: Name of the provider to use (e.g. "newsdata", "newsapi", "worldnews", "serpapi").
                :param max_results: Maximum number of articles to return (1–20).
                """
                if provider not in providers:
                    available = ", ".join(providers)
                    return [{"error": f"Unknown provider {provider!r}. Available: {available}"}]

                instance, _desc = providers[provider]

                if not instance.has_budget():
                    return [{"error": f"Provider {provider!r} has no remaining budget. Try another provider."}]

                max_results = min(max(1, max_results), 20)
                articles = await instance.search(query, max_results)
                if not articles:
                    return [{"error": f"Provider {provider!r} returned no results. Try another provider or different keywords."}]
                return [dict(a) for a in articles]

    def _register_mcp_tools(self) -> None:
        """Expose targeted MCP tools for peer agents (e.g. briefing agent)."""

        super()._register_mcp_tools()

        @self.mcp.tool(
            name="get_news_summary",
            description=(
                "Return a short summary of the latest news from the user's "
                "pinned RSS feeds."
            ),
        )
        async def mcp_get_news_summary(
            max_articles: int = 3,
        ) -> str:
            """Fetch pinned RSS feeds and return a formatted summary.

            :param max_articles: Number of articles to include per feed (1–10).
            """
            max_articles = min(max(1, max_articles), 10)
            feed_entries: list[dict[str, str]] = self.config.tools.get("rss_feeds", [])
            if not feed_entries:
                return "No RSS feeds configured."

            lines: list[str] = []
            for entry in feed_entries:
                url = entry.get("url", "")
                articles = await fetch_rss_feed(url=url, max_items=max_articles)
                for a in articles:
                    if "error" in a:
                        continue
                    title = a.get("title") or "No title"
                    desc = a.get("description") or ""
                    source = a.get("source") or url
                    lines.append(f"**{title}** ({source})")
                    if desc:
                        lines.append(f"  {desc[:200]}")

            return "\n".join(lines) if lines else "No articles retrieved."
