"""Abstract base class for news API providers."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, TypedDict

from .rate_tracker import RateTracker

logger = logging.getLogger(__name__)


class Article(TypedDict):
    """Normalized article dict returned by every provider."""

    title: str
    description: str
    url: str
    published_at: str
    source: str
    provider: str


class NewsProvider(ABC):
    """Base class that all news-API providers must implement.

    Each subclass wraps a single external API and normalizes its response
    into a list of :class:`Article` dicts.

    Parameters
    ----------
    api_key:
        Credential for the upstream API.
    daily_limit:
        Optional daily request cap forwarded to the built-in
        :class:`RateTracker`.
    monthly_limit:
        Optional monthly request cap forwarded to the built-in
        :class:`RateTracker`.
    """

    def __init__(
        self,
        api_key: str,
        daily_limit: int | None = None,
        monthly_limit: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.rate_tracker = RateTracker(
            daily_limit=daily_limit,
            monthly_limit=monthly_limit,
        )

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable provider identifier (e.g. ``"newsdata.io"``)."""

    def has_budget(self) -> bool:
        """Return whether this provider can still accept requests."""
        return self.rate_tracker.has_budget()

    @abstractmethod
    async def _fetch(
        self, query: str, max_results: int
    ) -> list[dict[str, Any]]:
        """Hit the upstream API and return raw results.

        Implementations should raise on HTTP / parsing errors so that
        :meth:`search` can catch them uniformly.
        """

    @abstractmethod
    def _normalize(self, raw: dict[str, Any]) -> Article:
        """Convert a single raw API result into the normalized format."""

    async def search(self, query: str, max_results: int = 10) -> list[Article]:
        """Query this provider and return normalized articles.

        Handles rate-tracking, error logging, and normalization so that
        subclasses only need to implement :meth:`_fetch` and
        :meth:`_normalize`.
        """
        if not self.has_budget():
            logger.info("%s: no remaining budget, skipping", self.name)
            return []

        try:
            raw_results = await self._fetch(query, max_results)
        except Exception:
            logger.exception("%s: fetch failed", self.name)
            return []

        self.rate_tracker.record_usage()

        articles: list[Article] = []
        for raw in raw_results:
            try:
                articles.append(self._normalize(raw))
            except Exception:
                logger.warning(
                    "%s: failed to normalize result: %s",
                    self.name,
                    raw,
                    exc_info=True,
                )

        logger.info(
            "%s: returned %d/%d articles for query %r",
            self.name,
            len(articles),
            max_results,
            query,
        )
        return articles
