"""News agent: fetches and summarises news for the user."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import (
    discover_rss_feeds,
    fetch_article_text,
    fetch_rss_feed,
    fetch_top_headlines,
    web_search,
)


class NewsAgent(BaseAgent):
    def __init__(self) -> None:
        super().__init__(Path(__file__).parent / "config.yaml")
        self._register_tools()

    def _static_system_prompt(self) -> str:
        rss_feeds = self.config.tools.get("rss_feeds", [])
        pinned_hint = ""
        if rss_feeds:
            feed_list = ", ".join(rss_feeds)
            pinned_hint = (
                f" Pinned RSS feeds configured for this user: {feed_list}."
                " Always fetch these when the user asks for local or regional news."
            )
        return (
            "You are a personal news assistant. "
            "Fetch relevant articles, summarise them concisely, and highlight the most important points. "
            "Respect the user's topic preferences stored in memory. "
            "When asked for news, always fetch headlines first, then optionally fetch full article text "
            "for deeper summaries. Use web search for topics not covered by NewsAPI."
            f"{pinned_hint}"
            " You also have access to a global RSS feed catalog covering ~200 countries."
            " Use find_rss_feeds to discover feed URLs by country and/or category"
            " (e.g. country='Slovenia', category='Local News'), then call get_rss_feed"
            " on the returned URLs to fetch actual articles."
            " Available categories: 'Local News', 'Politics & Society',"
            " 'Business & Economy', 'Science & Technology', 'Sports',"
            " 'Lifestyle & Culture', 'World / International', 'Opinion'."
        )

    def _register_tools(self) -> None:
        @self.agent.tool_plain
        async def get_headlines(query: str = "", category: str = None, page_size: int=10) -> list[dict]:
            """Fetch the latest news headlines from NewsAPI.

            :param query: Optional search keywords. Searches all articles when provided.
            :param category: News category when no query is given (technology, business,
                health, science, sports, entertainment).
            :param page_size: Maximum number of articles to return.
            """
            return await fetch_top_headlines(query=query, category=category, page_size=page_size)

        @self.agent.tool_plain
        async def search_web(query: str, max_results: int = 5) -> list[dict]:
            """Search the web for news and information using DuckDuckGo.

            Use this for topics not covered by NewsAPI, for recent events, or to
            find additional context on a story.

            :param query: Search query string.
            :param max_results: Maximum number of results to return (1–10).
            """
            max_results = min(max(1, max_results), 10)
            return await web_search(query=query, max_results=max_results)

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

        @self.agent.tool_plain
        def find_rss_feeds(
            country: str = "",
            category: str = "",
            max_results: int = 10,
        ) -> list[dict]:
            """Discover RSS feed URLs from the global catalog by country and/or category.

            Use this BEFORE calling get_rss_feed when the user asks for regional or
            country-specific news. Returns a list of matching feeds; then call
            get_rss_feed on the most relevant URL(s).

            The catalog covers ~200 countries. Category names to use:
            'Local News', 'Politics & Society', 'Business & Economy',
            'Science & Technology', 'Sports', 'Lifestyle & Culture',
            'World / International', 'Opinion'.

            :param country: Country name or partial name (e.g. 'Slovenia', 'Germany').
                            Leave empty to search all countries.
            :param category: Category filter. Leave empty to return all categories.
            :param max_results: Maximum number of feed entries to return (1–50).
            :returns: List of dicts with 'country', 'category', 'url' keys.
            """
            return discover_rss_feeds(
                country=country,
                category=category,
                max_results=max_results,
            )

    def _register_mcp_tools(self) -> None:
        """Expose targeted MCP tools for peer agents (e.g. briefing agent)."""

        super()._register_mcp_tools()

        @self.mcp.tool(
            name="get_news_summary",
            description=(
                "Return a short summary of the latest news. "
                "Optionally filter by topic/query and category."
            ),
        )
        async def mcp_get_news_summary(
            query: str = "",
            category: str = "technology",
            max_articles: int = 3,
        ) -> str:
            """Fetch headlines and return a formatted summary string.

            :param query: Optional keyword filter.
            :param category: News category (technology, business, health, science,
                sports, entertainment).
            :param max_articles: Number of articles to include (1–10).
            """
            max_articles = min(max(1, max_articles), 10)
            articles = await fetch_top_headlines(
                query=query, category=category, page_size=max_articles
            )
            if not articles or "error" in articles[0]:
                err = articles[0].get("error", "Unknown error") if articles else "No articles returned"
                return f"News unavailable: {err}"

            lines = []
            for a in articles:
                title = a.get("title") or "No title"
                desc = a.get("description") or ""
                source = a.get("source") or ""
                published = a.get("publishedAt", "")[:10] if a.get("publishedAt") else ""
                meta = " | ".join(filter(None, [source, published]))
                lines.append(f"**{title}**{f' ({meta})' if meta else ''}")
                if desc:
                    lines.append(f"  {desc}")
            return "\n".join(lines)
