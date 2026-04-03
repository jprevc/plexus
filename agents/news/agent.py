"""News agent: fetches and summarises news for the user."""

from __future__ import annotations

from pathlib import Path

from shared.base_agent import BaseAgent
from tools import fetch_article_text, fetch_rss_feed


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
                f" Pinned RSS feeds for this user: {feed_list}."
                " Always fetch these when the user asks for local or regional news."
            )
        return (
            "You are a personal news assistant. "
            "Fetch relevant articles, summarise them concisely, and highlight the most important points. "
            "Respect the user's topic preferences stored in memory. "
            "Call get_rss_feed on RSS/Atom feed URLs to fetch articles. "
            "Use get_article_text to retrieve the full body of an article when a deeper summary is needed."
            f"{pinned_hint}"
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
            feed_urls: list[str] = self.config.tools.get("rss_feeds", [])
            if not feed_urls:
                return "No RSS feeds configured."

            lines: list[str] = []
            for url in feed_urls:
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
