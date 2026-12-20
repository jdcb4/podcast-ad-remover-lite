import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import Request

from app.core.models import Subscription, User
from app.web import library as web_router


class FakeLibraryRepository:
    def __init__(self, initially_member: bool = False) -> None:
        self.member = initially_member

    def get_by_id(self, subscription_id: int) -> Subscription | None:
        if subscription_id != 7:
            return None
        return Subscription(
            id=7,
            feed_url="https://example.org/feed",
            is_active=True,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )

    def is_in_user_library(self, user_id: int, subscription_id: int) -> bool:
        return self.member

    def add_to_user_library(self, user_id: int, subscription_id: int) -> bool:
        changed = not self.member
        self.member = True
        return changed

    def remove_from_user_library(self, user_id: int, subscription_id: int) -> bool:
        changed = self.member
        self.member = False
        return changed

    def count_user_library_members(self, subscription_id: int) -> int:
        return 1 if self.member else 0


@pytest.mark.asyncio
async def test_library_membership_can_return_json_without_navigation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = FakeLibraryRepository()
    monkeypatch.setattr(web_router, "sub_repo", repository)
    request = Request({"type": "http", "headers": [(b"accept", b"application/json")]})
    user = User(id=42, username="test", password_hash="unused")

    response = await web_router.update_user_library_membership(
        request=request,
        subscription_id=7,
        action="add",
        redirect_to="/?view=library",
        user=user,
    )

    payload = json.loads(bytes(response.body))
    assert response.status_code == 200
    assert payload == {
        "status": "updated",
        "subscription_id": 7,
        "changed": True,
        "in_user_library": True,
        "user_library_count": 1,
        "message": "Podcast added to My Podcasts",
    }


@pytest.mark.asyncio
async def test_library_membership_keeps_redirect_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    repository = FakeLibraryRepository(initially_member=True)
    monkeypatch.setattr(web_router, "sub_repo", repository)
    request = Request({"type": "http", "headers": [(b"accept", b"text/html")]})
    user = User(id=42, username="test", password_hash="unused")

    response = await web_router.update_user_library_membership(
        request=request,
        subscription_id=7,
        action="remove",
        redirect_to="/?view=mine",
        user=user,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/?view=mine&success=")
    assert repository.member is False


def test_dashboard_membership_script_is_progressively_enhanced() -> None:
    template = Path("app/web/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/web/static/js/dashboard-library.js").read_text(encoding="utf-8")

    assert 'class="shrink-0 library-membership-form"' in template
    assert 'src="/static/js/dashboard-library.js?v={{' in template
    assert "event.preventDefault()" in script
    assert "library-membership-changed" in script


def test_dashboard_view_switch_and_queue_refresh_preserve_page_state() -> None:
    template = Path("app/web/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/web/static/js/dashboard-refresh.js").read_text(encoding="utf-8")

    assert 'id="dashboard-library-region"' in template
    assert 'id="dashboard-podcast-results"' in template
    assert 'data-library-view-link="mine"' in template
    assert "{% if subscriptions or (user and user.id and user.id > 0) %}" in template
    assert '{% if user %}\n<form id="opml-export-form"' in template
    assert 'id="bulk-settings-form"' in template
    assert "max-h-[18rem]" in template
    assert "window.location.reload()" not in template
    assert "/api/dashboard/queue" in script
    assert "replaceChildren" in script
    assert "history.pushState" in script
    assert "window.location.assign" in script
