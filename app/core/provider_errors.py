"""Common provider response and retry policy for analysis and speech."""

import contextlib
import math
from datetime import UTC, datetime, timedelta

from app.core.provider_budget import ProviderBudgetExceeded
from app.core.time_utils import now_utc


class PermanentProviderError(RuntimeError):
    """Configuration or billing failures require an operator change."""


class RateLimitError(Exception):
    """Custom exception for API rate limit errors with retry timing info."""

    def __init__(
        self,
        message: str,
        is_daily_limit: bool = False,
        provider: str = "gemini",
        retry_after: float | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.is_daily_limit = is_daily_limit  # True = wait until midnight PT, False = short retry
        self.provider = provider
        self.original_message = message
        self.retry_after = retry_after
        self.retry_at = retry_at

    def get_next_retry_time(self) -> datetime:
        """Calculate appropriate retry time based on limit type."""

        from zoneinfo import ZoneInfo

        if self.retry_at is not None:
            return self.retry_at
        if self.retry_after is not None:
            return now_utc() + timedelta(seconds=max(1, min(self.retry_after, 86400)))

        if self.is_daily_limit:
            # Daily limit: retry at midnight Pacific Time + 5 min buffer
            pacific = ZoneInfo("America/Los_Angeles")
            now_pt = datetime.now(pacific)
            # Next midnight
            midnight_pt = now_pt.replace(hour=0, minute=5, second=0, microsecond=0)
            if midnight_pt <= now_pt:
                midnight_pt += timedelta(days=1)
            # Convert to naive UTC for database storage
            return midnight_pt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        # Per-minute limit: short 2-minute retry

        return now_utc() + timedelta(minutes=2)


def rate_limit_error(error: Exception, provider: str) -> RateLimitError:
    from email.utils import parsedate_to_datetime

    headers = getattr(getattr(error, "response", None), "headers", {})
    value = headers.get("retry-after") if headers else None
    seconds = None
    if value:
        try:
            seconds = float(value)
        except ValueError:
            with contextlib.suppress(ValueError, TypeError):
                seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
    if seconds is not None and not math.isfinite(seconds):
        seconds = None
    daily = provider == "gemini" and any(
        word in str(error).lower() for word in ("per_day", "perday", "daily")
    )
    return RateLimitError(str(error), is_daily_limit=daily, provider=provider, retry_after=seconds)


def raise_permanent_provider_error(error: Exception) -> None:
    if isinstance(error, (ProviderBudgetExceeded, PermanentProviderError)):
        raise error
    status = getattr(error, "status_code", None) or getattr(
        getattr(error, "response", None), "status_code", None
    )
    if status in (401, 403) or any(
        code in str(error).lower() for code in ("insufficient_quota", "billing_hard_limit")
    ):
        raise PermanentProviderError(
            "Provider authentication or billing failed; review provider settings"
        ) from error
