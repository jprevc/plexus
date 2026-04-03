"""In-memory rate-usage tracker with automatic daily and monthly resets."""

from __future__ import annotations

import threading
from datetime import date, datetime, timezone


class RateTracker:
    """Track API usage against daily or monthly budgets.

    The tracker is thread-safe and resets counters automatically when the
    calendar day or month rolls over.

    Parameters
    ----------
    daily_limit:
        Maximum requests allowed per calendar day (UTC).  ``None`` means
        no daily cap is enforced.
    monthly_limit:
        Maximum requests allowed per calendar month (UTC).  ``None`` means
        no monthly cap is enforced.
    """

    def __init__(
        self,
        daily_limit: int | None = None,
        monthly_limit: int | None = None,
    ) -> None:
        self.daily_limit = daily_limit
        self.monthly_limit = monthly_limit

        self._lock = threading.Lock()
        self._daily_count: int = 0
        self._monthly_count: int = 0
        self._current_day: date = self._today()
        self._current_month: tuple[int, int] = self._year_month()

    @staticmethod
    def _today() -> date:
        return datetime.now(timezone.utc).date()

    @staticmethod
    def _year_month() -> tuple[int, int]:
        now = datetime.now(timezone.utc)
        return (now.year, now.month)

    def _maybe_reset(self) -> None:
        """Reset counters if the calendar period has rolled over."""
        today = self._today()
        if today != self._current_day:
            self._daily_count = 0
            self._current_day = today

        ym = self._year_month()
        if ym != self._current_month:
            self._monthly_count = 0
            self._current_month = ym

    def has_budget(self) -> bool:
        """Return ``True`` if at least one more request fits within limits."""
        with self._lock:
            self._maybe_reset()
            if self.daily_limit is not None and self._daily_count >= self.daily_limit:
                return False
            if self.monthly_limit is not None and self._monthly_count >= self.monthly_limit:
                return False
            return True

    def record_usage(self, n: int = 1) -> None:
        """Record *n* requests against both daily and monthly counters."""
        with self._lock:
            self._maybe_reset()
            self._daily_count += n
            self._monthly_count += n

    @property
    def daily_remaining(self) -> int | None:
        """Remaining daily budget, or ``None`` if no daily limit is set."""
        if self.daily_limit is None:
            return None
        with self._lock:
            self._maybe_reset()
            return max(0, self.daily_limit - self._daily_count)

    @property
    def monthly_remaining(self) -> int | None:
        """Remaining monthly budget, or ``None`` if no monthly limit is set."""
        if self.monthly_limit is None:
            return None
        with self._lock:
            self._maybe_reset()
            return max(0, self.monthly_limit - self._monthly_count)
