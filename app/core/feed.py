import logging
import re
from calendar import timegm
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import wraps
from time import struct_time
from typing import ParamSpec, Self, TypeVar, cast

import feedparser
import httpx
from typing_extensions import override

from app.core.config import settings
from app.core.http_downloads import stream_get
from app.core.network_policy import private_allowed
from app.core.url_utils import validate_http_url, validate_redirect_target

_private_feed_fetch = ContextVar("private_feed_fetch", default=False)


class _FeedRequestLogFilter(logging.Filter):
    @override
    def filter(self, record: logging.LogRecord) -> bool:
        # Feed URLs can carry paid-feed credentials in the path or query string.
        return not _private_feed_fetch.get()


for _logger_name in ("httpx", "httpx2", "httpcore", "httpcore.connection", "httpcore.http11"):
    logging.getLogger(_logger_name).addFilter(_FeedRequestLogFilter())


P = ParamSpec("P")
T = TypeVar("T")


def _private_request(function: Callable[P, T]) -> Callable[P, T]:
    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        token = _private_feed_fetch.set(True)
        try:
            return function(*args, **kwargs)
        finally:
            _private_feed_fetch.reset(token)

    return wrapped


def slugify(text: str) -> str:
    """Convert text to a filename-friendly slug."""
    text = text.lower()
    text = re.sub(r"[^\w\s-]", "", text)
    return re.sub(r"[-\s]+", "-", text).strip("-")


class FeedDocument(bytes):
    """Feed bytes with their final URL for resolving explicit pagination links."""

    url: str

    def __new__(cls, content: bytes, url: str) -> Self:
        document = super().__new__(cls, content)
        document.url = url
        return document


def _order_for_discovery(episodes: list[dict[str, object]]) -> None:
    """Stable newest-first ordering in dated slots. Keep undated entries in place."""
    dated: list[tuple[datetime, dict[str, object]]] = []
    slots: list[int] = []
    for index, episode in enumerate(episodes):
        published = episode.get("pub_date")
        if isinstance(published, datetime):
            slots.append(index)
            dated.append((published, episode))
    dated.sort(key=lambda item: item[0], reverse=True)
    for index, (_, episode) in zip(slots, dated, strict=True):
        episodes[index] = episode


class FeedManager:
    RSS_USER_AGENT = "PAR/2.0 (+RSS reader)"

    @staticmethod
    @_private_request
    def fetch_page(url: str) -> FeedDocument:
        validate_http_url(url, allow_private=private_allowed())
        with (
            httpx.Client(
                trust_env=private_allowed(),
                timeout=30.0,
                headers={"User-Agent": FeedManager.RSS_USER_AGENT},
            ) as client,
            stream_get(client, url) as response,
        ):
            response.raise_for_status()
            validate_redirect_target(url, str(response.url), allow_private=private_allowed())
            content_length = int(response.headers.get("Content-Length") or 0)
            if content_length and content_length > settings.MAX_FEED_BYTES:
                raise ValueError("Feed is larger than the configured maximum size")

            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > settings.MAX_FEED_BYTES:
                    raise ValueError("Feed is larger than the configured maximum size")
                chunks.append(chunk)
            return FeedDocument(b"".join(chunks), str(response.extensions["logical_url"]))

    @staticmethod
    def parse_feed(url: str) -> tuple[str, str, str | None, str]:
        """Parse feed and return (title, slug, image_url, description). Raises error if invalid."""
        d = feedparser.parse(FeedManager.fetch_page(url))
        if d.bozo:
            raise ValueError(f"Invalid feed: {d.bozo_exception}")

        if not hasattr(d, "feed") or not hasattr(d.feed, "title"):
            raise ValueError("Feed has no title")

        title = d.feed.title
        slug = slugify(title)

        description = d.feed.get("summary", d.feed.get("description", ""))

        image_url = None
        if hasattr(d.feed, "image") and hasattr(d.feed.image, "href"):
            image_url = d.feed.image.href
        elif hasattr(d.feed, "itunes_image") and hasattr(d.feed.itunes_image, "href"):
            image_url = d.feed.itunes_image.href

        return title, slug, image_url, description if isinstance(description, str) else ""

    @staticmethod
    def parse_episodes(url: str) -> list[dict[str, object]]:
        """Order for automatic discovery only. Archive previews retain publisher order."""
        d = feedparser.parse(FeedManager.fetch_page(url))
        episodes = FeedManager.episodes_from_parsed(d)
        _order_for_discovery(episodes)
        return episodes

    @staticmethod
    def episodes_from_parsed(d: object) -> list[dict[str, object]]:
        episodes: list[dict[str, object]] = []
        entries: list[dict[str, object]] = getattr(d, "entries", [])
        for entry in entries:
            links = entry.get("links")
            if not isinstance(links, list):
                continue
            enclosure = _audio_link(cast(list[object], links))
            if enclosure is None:
                continue
            length = str(enclosure.get("length", ""))
            episodes.append(
                {
                    "guid": entry.get("id", enclosure["href"]),
                    "title": entry.get("title", "Unknown Episode"),
                    "pub_date": _published(entry.get("published_parsed")),
                    "original_url": enclosure["href"],
                    "duration": _duration(entry.get("itunes_duration")),
                    "description": entry.get("summary", entry.get("description", "")),
                    "file_size": int(length) if length.isdecimal() else 0,
                }
            )
        return episodes


def _audio_link(links: list[object]) -> dict[str, object] | None:
    for link in links:
        if isinstance(link, dict):
            fields = cast(dict[object, object], link)
            if (
                str(fields.get("type", "")).startswith("audio/")
                and isinstance(fields.get("href"), str)
                and fields["href"]
            ):
                return {"href": fields["href"], "length": fields.get("length")}
    return None


def _published(value: object) -> datetime | None:
    # Feedparser normalizes offsets to UTC. A malformed date may parse to None.
    if not isinstance(value, struct_time):
        return None
    try:
        return datetime.fromtimestamp(timegm(value), tz=UTC).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def _duration(value: object) -> int:
    if not value:
        return 0
    try:
        parts = [int(part) for part in str(value).split(":")]
    except ValueError:
        return 0
    if len(parts) > 3:
        return 0
    return sum(part * 60**index for index, part in enumerate(reversed(parts)))
