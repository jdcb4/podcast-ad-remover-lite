from datetime import UTC, datetime

import pytest
from fastapi import BackgroundTasks, Request
from fastapi.responses import HTMLResponse

from app.api import subscriptions
from app.core.feed import FeedManager
from app.core.models import Subscription, SubscriptionCreate, User
from app.core.sources import ResolvedSource
from app.web import library as web_router


class FakeSubscriptionRepository:
    def __init__(self) -> None:
        self.created: dict[str, object] | None = None

    def get_by_source_identity(self, source_type: str, external_id: str | None) -> None:
        return None

    def available_slug(self, slug: str, external_id: str | None) -> str:
        return slug

    def get_by_url(self, url: str) -> None:
        return None

    def create(
        self,
        sub: SubscriptionCreate,
        title: str,
        slug: str,
        *,
        image_url: str | None = None,
        description: str | None = None,
        retention_limit: int = 1,
        owner_user_id: int | None = None,
        inherit_retention: bool = True,
        **source: object,
    ) -> Subscription:
        self.created = {
            "sub": sub,
            "title": title,
            "slug": slug,
            "image_url": image_url,
            "description": description,
            "retention_limit": retention_limit,
            "owner_user_id": owner_user_id,
            "inherit_retention": inherit_retention,
        }
        return Subscription(
            id=1,
            feed_url=sub.feed_url,
            title=title,
            slug=slug,
            image_url=image_url,
            description=description,
            is_active=True,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )


class FakeProcessor:
    def __init__(self) -> None:
        self.checked: dict[str, int | None] | None = None

    async def check_feeds(self, subscription_id: int | None = None, limit: int = 5) -> None:
        self.checked = {"subscription_id": subscription_id, "limit": limit}


@pytest.mark.asyncio
async def test_create_subscription_accepts_parse_feed_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_repo = FakeSubscriptionRepository()
    fake_processor = FakeProcessor()

    monkeypatch.setattr(subscriptions, "repo", fake_repo)

    def parse_feed(url: str) -> tuple[str, str, str, str]:
        return "Example", "example", "https://example.com/art.jpg", "Feed notes"

    monkeypatch.setattr(FeedManager, "parse_feed", staticmethod(parse_feed))
    monkeypatch.setattr(subscriptions, "get_processor", lambda: fake_processor)

    created = await subscriptions.create_subscription(
        SubscriptionCreate(feed_url="https://example.com/feed.xml"),
        initial_count=3,
        user=User(username="user", password_hash="unused"),
    )

    assert created.description == "Feed notes"
    assert fake_repo.created is not None
    assert fake_repo.created["description"] == "Feed notes"
    assert fake_processor.checked == {"subscription_id": 1, "limit": 3}


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 2, 10])
async def test_create_rss_subscription_persists_requested_limit(
    monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    repo = FakeSubscriptionRepository()
    processor = FakeProcessor()
    monkeypatch.setattr(subscriptions, "repo", repo)
    monkeypatch.setattr(subscriptions, "get_processor", lambda: processor)

    def resolve(url: str) -> ResolvedSource:
        return ResolvedSource(
            source_type="rss",
            external_id=None,
            canonical_url=url,
            title="Test",
            slug="test",
            image_url=None,
            description="",
        )

    monkeypatch.setattr(subscriptions, "resolve_source", resolve)
    await subscriptions.create_subscription(
        SubscriptionCreate(feed_url="https://example.org/rss"),
        initial_count=count,
        user=User(username="user", password_hash="unused"),
    )
    assert repo.created is not None
    assert repo.created["retention_limit"] == count
    assert repo.created["inherit_retention"] is False
    assert processor.checked == {"subscription_id": 1, "limit": count}


@pytest.mark.asyncio
async def test_web_add_subscription_validates_feed_url_before_placeholder_insert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_repo = FakeSubscriptionRepository()
    rendered: dict[str, str | None] = {}

    def fake_render_index(request: Request, error: str | None = None) -> HTMLResponse:
        rendered["error"] = error
        return HTMLResponse(error or "")

    monkeypatch.setattr(web_router, "sub_repo", fake_repo)
    monkeypatch.setattr(web_router, "render_index", fake_render_index)

    response = await web_router.add_subscription(
        request=Request({"type": "http", "headers": []}),
        background_tasks=BackgroundTasks(),
        feed_url="file:///etc/passwd",
        initial_count="1",
        user=User(username="user", password_hash="unused"),
    )

    assert bytes(response.body) == b"Only HTTP and HTTPS URLs are supported"
    assert rendered["error"] == "Only HTTP and HTTPS URLs are supported"
    assert fake_repo.created is None
