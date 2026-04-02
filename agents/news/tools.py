"""News agent tools: NewsAPI fetch, DuckDuckGo web search, article text extraction, and RSS feeds."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx
import yaml
from ddgs import DDGS

# ---------------------------------------------------------------------------
# Feed catalog – loaded once and cached in memory
# ---------------------------------------------------------------------------

_CATALOG_PATH = Path(__file__).parent / "feed_catalog.yaml"

# { "Country Name": { "Category Name": ["url1", "url2", ...] } }
_feed_catalog: dict[str, dict[str, list[str]]] | None = None


def _load_feed_catalog() -> dict[str, dict[str, list[str]]]:
    """Load the RSS feed catalog from the local YAML file (cached after first load)."""
    global _feed_catalog
    if _feed_catalog is None:
        with _CATALOG_PATH.open(encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
        # Normalise: keys are already "Country" → "Category" → [urls]
        # Some values may be None if a section is empty in the YAML.
        catalog: dict[str, dict[str, list[str]]] = {}
        for country, categories in (raw or {}).items():
            if not isinstance(categories, dict):
                continue
            catalog[str(country)] = {
                str(cat): list(urls)
                for cat, urls in categories.items()
                if isinstance(urls, list)
            }
        _feed_catalog = catalog
    return _feed_catalog


def discover_rss_feeds(
    country: str = "",
    category: str = "",
    max_results: int = 10,
) -> list[dict[str, str]]:
    """Query the local RSS feed catalog and return matching feed entries.

    The catalog contains feeds for ~200 countries organised by category
    (e.g. 'Local News', 'Politics & Society', 'Science & Technology',
    'Business & Economy', 'Sports', 'Lifestyle & Culture',
    'World / International', 'Opinion').

    Matching is case-insensitive and uses substring matching so partial
    names work (e.g. country='sloven' matches 'Slovenia').

    :param country: Country name filter (empty = all countries).
    :param category: Category filter (empty = all categories).
    :param max_results: Maximum number of feed entries to return (1–50).
    :returns: List of dicts with keys 'country', 'category', 'url'.
    """
    catalog = _load_feed_catalog()
    max_results = min(max(1, max_results), 50)

    country_lower = country.strip().lower()
    category_lower = category.strip().lower()

    results: list[dict[str, str]] = []
    for ctry, categories in catalog.items():
        if country_lower and country_lower not in ctry.lower():
            continue
        for cat, urls in categories.items():
            if category_lower and category_lower not in cat.lower():
                continue
            for url in urls:
                results.append({"country": ctry, "category": cat, "url": url})
                if len(results) >= max_results:
                    return results

    return results


async def fetch_top_headlines(
    query: str = "",
    category: str = None,
    country: str = "us",
    page_size: int = 10,
) -> list[dict[str, Any]]:
    """Fetch top headlines from NewsAPI.

    Returns a list of article dicts with keys: title, description, url, publishedAt, source.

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
        if category:
            params["category"] = category
        params["country"] = country

    url = "https://newsapi.org/v2/top-headlines" if not query else "https://newsapi.org/v2/everything"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        return [{"error": f"NewsAPI returned HTTP {exc.response.status_code}: {exc.response.text[:200]}"}]
    except Exception as exc:
        return [{"error": f"NewsAPI request failed: {exc}"}]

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


async def web_search(query: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Search the web using DuckDuckGo.

    Returns a list of result dicts with keys: title, url, body.

    :param query: Search query string.
    :param max_results: Maximum number of results to return.
    """
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
        return [
            {
                "title": r.get("title"),
                "url": r.get("href"),
                "body": r.get("body"),
            }
            for r in results
        ]
    except Exception as exc:
        return [{"error": f"Web search failed: {exc}"}]


async def fetch_article_text(url: str, max_chars: int = 3000) -> dict[str, Any]:
    """Fetch and extract the main text content from a web article.

    Returns a dict with keys: url, title, text (truncated to max_chars).

    :param url: URL of the article to fetch.
    :param max_chars: Maximum number of characters to return from the article body.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            html = response.text

        title = _extract_tag(html, "title") or url
        # Strip scripts, styles, and tags; collapse whitespace
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

        return {"url": url, "title": title, "text": text[:max_chars]}
    except Exception as exc:
        return {"url": url, "error": f"Failed to fetch article: {exc}"}


async def fetch_rss_feed(url: str, max_items: int = 10) -> list[dict[str, Any]]:
    """Fetch and parse an RSS feed, returning a list of article dicts.

    Returns a list of dicts with keys: title, description, url, publishedAt, source.

    :param url: URL of the RSS feed to fetch.
    :param max_items: Maximum number of items to return.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            raw_xml = response.text
    except Exception as exc:
        return [{"error": f"Failed to fetch RSS feed: {exc}"}]

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        return [{"error": f"Failed to parse RSS feed XML: {exc}"}]

    # Support both RSS (<channel><item>) and Atom (<feed><entry>) formats
    ns: dict[str, str] = {}
    channel = root.find("channel")
    if channel is not None:
        source_name = _et_text(channel.find("title"))
        items = channel.findall("item")[:max_items]
    else:
        # Atom feed
        atom_ns = "http://www.w3.org/2005/Atom"
        ns = {"atom": atom_ns}
        source_name = _et_text(root.find("atom:title", ns))
        items = root.findall("atom:entry", ns)[:max_items]

    results: list[dict[str, Any]] = []
    for item in items:
        if ns:
            title = _et_text(item.find("atom:title", ns))
            desc = _et_text(item.find("atom:summary", ns)) or _et_text(item.find("atom:content", ns))
            link_el = item.find("atom:link", ns)
            link = link_el.get("href", "") if link_el is not None else ""
            pub = _et_text(item.find("atom:updated", ns)) or _et_text(item.find("atom:published", ns))
        else:
            title = _et_text(item.find("title"))
            desc = _et_text(item.find("description"))
            link = _et_text(item.find("link")) or _et_text(item.find("guid"))
            pub = _et_text(item.find("pubDate"))

        if desc:
            desc = re.sub(r"<[^>]+>", " ", desc)
            desc = re.sub(r"\s+", " ", desc).strip()

        results.append({
            "title": title,
            "description": desc,
            "url": link,
            "publishedAt": pub,
            "source": source_name,
        })

    return results


def _et_text(el: ET.Element | None) -> str:
    """Return stripped text of an ElementTree element, or empty string if None."""
    if el is None:
        return ""
    return (el.text or "").strip()


def _extract_tag(html: str, tag: str) -> str:
    """Extract the text content of the first occurrence of an HTML tag."""
    match = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", html, re.IGNORECASE | re.DOTALL)
    if match:
        return re.sub(r"<[^>]+>", "", match.group(1)).strip()
    return ""
