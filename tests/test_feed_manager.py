import socket
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Literal, Self
from unittest.mock import Mock

import httpx
import pytest

from app.core.config import settings
from app.core.feed import FeedManager


class FakeStreamResponse:
    def __init__(
        self,
        *,
        headers: dict[str, str] | None = None,
        chunks: list[bytes] | None = None,
        url: str = "https://example.com/feed.xml",
    ) -> None:
        self.headers = headers or {}
        self._chunks = chunks or []
        self.url = url
        self.is_redirect = False
        self.extensions: dict[str, object] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        return False

    def raise_for_status(self) -> None:
        return None

    def iter_bytes(self) -> Iterator[bytes]:
        yield from self._chunks


class FakeHttpClient:
    response = FakeStreamResponse()

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.args = args
        self.kwargs = kwargs

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        return False

    def stream(self, method: str, url: str, **kwargs: object) -> FakeStreamResponse:
        return self.response


@pytest.mark.parametrize("host", ["rss.buzzsprout.com", "feeds.buzzsprout.com"])
def test_rss_reader_header_survives_validated_redirects(
    monkeypatch: pytest.MonkeyPatch, isolated_data_dir: Path, host: str
) -> None:
    from app.infra.database import init_db

    init_db()
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        Mock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]),
    )
    requests: list[httpx.Request] = []
    xml = b'<rss version="2.0"><channel><title>Example</title></channel></rss>'

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.headers.get("User-Agent") != "PAR/2.0 (+RSS reader)":
            return httpx.Response(403, text="<html>Forbidden</html>")
        if request.headers["Host"] == "feeds.buzzsprout.com":
            return httpx.Response(
                302, headers={"Location": "https://rss.buzzsprout.com/2040953.rss"}
            )
        return httpx.Response(200, content=xml)

    client_class = httpx.Client

    def client(*, timeout: float, trust_env: bool, headers: dict[str, str]) -> httpx.Client:
        return client_class(
            timeout=timeout,
            trust_env=trust_env,
            headers=headers,
            transport=httpx.MockTransport(handler),
        )

    monkeypatch.setattr("app.core.feed.httpx.Client", client)
    document = FeedManager.fetch_page(f"https://{host}/2040953.rss")
    assert document == xml
    assert document.url == "https://rss.buzzsprout.com/2040953.rss"
    assert len(requests) == (2 if host == "feeds.buzzsprout.com" else 1)
    for request in requests:
        assert request.url.host == "8.8.8.8"
        assert request.extensions["sni_hostname"] == request.headers["Host"]
        assert request.extensions["timeout"]["read"] == 30.0


def test_feed_client_blocks_private_redirect_with_reader_header(
    monkeypatch: pytest.MonkeyPatch, isolated_data_dir: Path
) -> None:
    from app.infra.database import init_db

    init_db()
    monkeypatch.setattr(settings, "ALLOW_PRIVATE_FEEDS", False)

    def resolve(
        host: str, *_args: object, **_kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1" if host == "private.test" else "8.8.8.8", 443),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://private.test/feed"})

    client_class = httpx.Client

    def client(*, timeout: float, trust_env: bool, headers: dict[str, str]) -> httpx.Client:
        return client_class(
            timeout=timeout,
            trust_env=trust_env,
            headers=headers,
            transport=httpx.MockTransport(handler),
        )

    monkeypatch.setattr("app.core.feed.httpx.Client", client)
    with pytest.raises(ValueError, match="non-public"):
        FeedManager.fetch_page("https://public.test/feed")
    assert len(requests) == 1


@pytest.mark.usefixtures("public_download_dns")
def test_fetch_feed_rejects_oversized_content_length(
    monkeypatch: pytest.MonkeyPatch, isolated_data_dir: Path
) -> None:

    from app.infra.database import init_db

    init_db()
    monkeypatch.setattr(settings, "MAX_FEED_BYTES", 10)
    FakeHttpClient.response = FakeStreamResponse(
        headers={"Content-Length": "11"},
        chunks=[b""],
    )
    monkeypatch.setattr("app.core.feed.httpx.Client", FakeHttpClient)

    with pytest.raises(ValueError, match="larger than the configured maximum"):
        FeedManager.fetch_page("https://example.com/feed.xml")


@pytest.mark.usefixtures("public_download_dns")
def test_fetch_feed_rejects_stream_that_exceeds_limit(
    monkeypatch: pytest.MonkeyPatch, isolated_data_dir: Path
) -> None:

    from app.infra.database import init_db

    init_db()
    monkeypatch.setattr(settings, "MAX_FEED_BYTES", 10)
    FakeHttpClient.response = FakeStreamResponse(
        chunks=[b"12345", b"67890", b"x"],
    )
    monkeypatch.setattr("app.core.feed.httpx.Client", FakeHttpClient)

    with pytest.raises(ValueError, match="larger than the configured maximum"):
        FeedManager.fetch_page("https://example.com/feed.xml")


def test_parse_feed_and_episodes_from_sample_rss(monkeypatch: pytest.MonkeyPatch) -> None:
    sample_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>Example Podcast!</title>
    <description>Useful show notes.</description>
    <itunes:image href="https://example.com/art.jpg" />
    <item>
      <guid>episode-one</guid>
      <title>Episode One</title>
      <pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate>
      <description>Episode notes.</description>
      <itunes:duration>01:02:03</itunes:duration>
      <enclosure url="https://cdn.example.com/episode-one.mp3" type="audio/mpeg" length="12345" />
    </item>
    <item>
      <guid>non-audio</guid>
      <title>Skipped</title>
      <enclosure url="https://cdn.example.com/file.txt" type="text/plain" length="9" />
    </item>
  </channel>
</rss>
"""

    def fetch_fixture(_url: str) -> bytes:
        return sample_rss

    monkeypatch.setattr(FeedManager, "fetch_page", staticmethod(fetch_fixture))

    title, slug, image_url, description = FeedManager.parse_feed("https://example.com/feed.xml")
    episodes = FeedManager.parse_episodes("https://example.com/feed.xml")

    assert title == "Example Podcast!"
    assert slug == "example-podcast"
    assert image_url == "https://example.com/art.jpg"
    assert description == "Useful show notes."
    assert episodes == [
        {
            "guid": "episode-one",
            "title": "Episode One",
            "pub_date": episodes[0]["pub_date"],
            "original_url": "https://cdn.example.com/episode-one.mp3",
            "duration": 3723,
            "description": "Episode notes.",
            "file_size": 12345,
        }
    ]
    assert episodes[0]["pub_date"] == datetime(2024, 1, 1, 10, tzinfo=UTC).replace(tzinfo=None)


def test_parse_problematic_feed_reproduces_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test to reproduce and debug the specific parsing issue with a known problematic feed.
    """
    # 1. Resolve the path to your saved XML file and read its bytes
    # This assumes the 'test_data' folder is in the same directory as this test file.
    current_dir = Path(__file__).parent
    feed_path = current_dir / "test_data" / "problematic_feed.xml"

    # Sanity check to ensure the file exists so the test doesn't fail for the wrong reason
    assert feed_path.exists(), f"Could not find test feed at {feed_path}"

    mock_xml_content = feed_path.read_bytes()

    # 2. Mock fetch_page to return the local file's content
    def fetch_fixture(_url: str) -> bytes:
        return mock_xml_content

    monkeypatch.setattr(FeedManager, "fetch_page", staticmethod(fetch_fixture))

    # 3. Call the parsing logic
    # If the bug causes an unhandled exception, the test will fail right here,
    # giving you a clean traceback to debug.
    try:
        title, _, _, _ = FeedManager.parse_feed("https://fake-url.com/feed.xml")
        episodes = FeedManager.parse_episodes("https://fake-url.com/feed.xml")

        # 4. Add assertions based on what *should* happen when the bug is fixed.
        # For now, you can just assert that the data isn't completely empty,
        # or place a breakpoint() here to inspect the variables.
        assert title is not None, "Title should be parsed"
        assert len(episodes) > 0, "Should have parsed at least one episode"

    except ValueError as e:
        # If the bug raises a specific ValueError (like d.bozo), it will get caught here.
        pytest.fail(f"FeedManager raised an unexpected ValueError: {e}")


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        ([1, 3, 2, 3], [1, 3, 2, 0]),
        ([1, None, 3, 0, 2], [2, 1, 4, 3, 0]),
        ([None, 0, None], [0, 1, 2]),
    ],
)
def test_discovery_ranks_dated_slots_only(
    monkeypatch: pytest.MonkeyPatch, days: list[int | None], expected: list[int]
) -> None:
    items: list[str] = []
    for index, day in enumerate(days):
        date = f"{day:02} Jan 2024 10:00:00 GMT" if day else "invalid"
        published = "" if day is None else f"<pubDate>{date}</pubDate>"
        items.append(
            f'<item><guid>item-{index}</guid>{published}<enclosure type="audio/mpeg" url="https://example.org/{index}.mp3"/></item>'
        )
    document = ('<rss version="2.0"><channel>' + "".join(items) + "</channel></rss>").encode()

    def fetch(url: str) -> bytes:
        return document

    monkeypatch.setattr(FeedManager, "fetch_page", staticmethod(fetch))
    episodes = FeedManager.parse_episodes("https://example.org/feed")
    assert [episode["guid"] for episode in episodes] == [f"item-{i}" for i in expected]
