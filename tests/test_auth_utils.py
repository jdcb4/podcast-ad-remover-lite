from pathlib import Path

import pytest
from fastapi import APIRouter, Request
from fastapi.routing import APIRoute

from app.core.config import settings
from app.web.auth_utils import (
    get_client_ip,
    get_request_base_origin,
    hash_password,
    is_bcrypt_hash,
    is_ip_allowed,
    is_same_origin_request,
    verify_feed_password,
)


def make_request(
    headers: dict[str, str] | None = None,
    host: str = "203.0.113.10",
    method: str = "GET",
    scheme: str = "http",
    netloc: str | None = None,
) -> Request:
    values = {key.lower(): value for key, value in (headers or {}).items()}
    values["host"] = netloc or values.get("host") or host
    return Request(
        {
            "type": "http",
            "path": "/",
            "scheme": scheme,
            "client": (host, 1234),
            "method": method,
            "headers": [(key.encode(), value.encode()) for key, value in values.items()],
        }
    )


def test_client_ip_ignores_forwarded_headers_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)

    request = make_request(
        headers={
            "X-Forwarded-For": "198.51.100.1, 10.0.0.2",
            "X-Real-IP": "198.51.100.2",
            "CF-Connecting-IP": "198.51.100.3",
        },
        host="203.0.113.10",
    )

    assert get_client_ip(request) == "203.0.113.10"


def test_client_ip_uses_forwarded_headers_when_proxy_headers_are_trusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)

    request = make_request(
        headers={"X-Forwarded-For": "198.51.100.1, 10.0.0.2"},
        host="203.0.113.10",
    )

    assert get_client_ip(request) == "198.51.100.1"


def test_ip_allowlist_uses_effective_client_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    request = make_request(headers={"X-Forwarded-For": "198.51.100.1"}, host="203.0.113.10")

    assert is_ip_allowed(get_client_ip(request), "198.51.100.1") is False
    assert is_ip_allowed(get_client_ip(request), "203.0.113.10") is True


def test_ip_allowlist_supports_cidr_ranges() -> None:
    assert is_ip_allowed("192.168.1.42", "10.0.0.5, 192.168.1.0/24") is True
    assert is_ip_allowed("192.168.2.42", "10.0.0.5, 192.168.1.0/24") is False


def test_ip_allowlist_keeps_exact_match_fallback_for_unparseable_values() -> None:
    assert is_ip_allowed("unknown", "127.0.0.1, unknown") is True
    assert is_ip_allowed("unknown", "127.0.0.1") is False


def test_feed_password_verifier_accepts_bcrypt_and_legacy_plaintext() -> None:
    hashed_password = hash_password("feed-secret")

    assert is_bcrypt_hash(hashed_password) is True
    assert verify_feed_password("feed-secret", hashed_password) is True
    assert verify_feed_password("wrong", hashed_password) is False
    assert verify_feed_password("legacy-secret", "legacy-secret") is True
    assert verify_feed_password("wrong", "legacy-secret") is False
    assert verify_feed_password("anything", None) is False


def test_same_origin_allows_safe_and_headerless_unsafe_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)

    assert (
        is_same_origin_request(
            make_request(method="GET", headers={"origin": "https://evil.example"})
        )
        is True
    )
    assert (
        is_same_origin_request(make_request(method="POST", headers={"host": "app.local"})) is True
    )


def test_same_origin_blocks_mismatched_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)

    request = make_request(
        method="POST",
        headers={"host": "app.local", "origin": "https://evil.example"},
        scheme="https",
    )

    assert is_same_origin_request(request) is False


def test_same_origin_allows_configured_public_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)

    request = make_request(
        method="POST",
        headers={"host": "127.0.0.1:8000", "origin": "https://podcasts.example.com"},
    )

    assert is_same_origin_request(request, "https://podcasts.example.com") is True


def test_same_origin_uses_forwarded_host_only_when_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    request = make_request(
        method="POST",
        headers={
            "host": "127.0.0.1:8000",
            "x-forwarded-proto": "https",
            "x-forwarded-host": "podcasts.example.com",
            "origin": "https://podcasts.example.com",
        },
    )

    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    assert get_request_base_origin(request) == "http://127.0.0.1:8000"
    assert is_same_origin_request(request) is False

    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    assert get_request_base_origin(request) == "https://podcasts.example.com"
    assert is_same_origin_request(request) is True


def test_dashboard_password_is_not_stored_in_session() -> None:
    router_source = _route_source()

    assert 'session["user_pass"] =' not in router_source


@pytest.mark.asyncio
async def test_new_standalone_feed_passwords_are_hashed_before_storage(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.infra.database import get_db_connection, init_db
    from app.web.system_settings import update_system_settings

    init_db()
    monkeypatch.setattr(settings, "SESSION_SECRET_KEY", "synthetic-test-secret-only")
    password = "test-only-standalone"
    for supplied in (password, None):
        response = await update_system_settings(
            section="access",
            enable_feed_auth=True,
            feed_auth_username="listener",
            feed_auth_password=supplied,
        )
        assert response.status_code == 303
        with get_db_connection() as conn:
            stored = conn.execute(
                "SELECT feed_auth_password FROM app_settings WHERE id=1"
            ).fetchone()[0]
        assert is_bcrypt_hash(stored)
        assert verify_feed_password(password, stored)


def test_sensitive_admin_routes_have_route_level_admin_dependency() -> None:
    from app.web import ai_settings, feed_settings, library, queue_views, system_settings, users
    from app.web.auth import require_admin

    sensitive_handlers = [
        "update_system_settings",
        "update_notification_settings",
        "test_notification_settings",
        "update_ai_settings",
        "test_ai_connection",
        "refresh_models",
        "cancel_episode",
        "retry_episode",
        "revoke_feed_token",
        "update_global_subscription_settings",
        "update_unified_feed_settings",
        "reset_unified_feed_settings",
        "update_subscription_owner",
        "bulk_delete_subscriptions",
        "delete_user_post",
        "approve_access_request",
        "deny_access_request",
        "update_user_username",
        "update_request_username",
    ]

    _check_dependencies(
        [
            ai_settings.router,
            feed_settings.router,
            library.router,
            queue_views.router,
            system_settings.router,
            users.router,
        ],
        sensitive_handlers,
        require_admin,
    )


def test_management_api_routes_have_route_level_auth_dependency() -> None:
    from app.api.subscriptions import router as api_router
    from app.web import episode_views, library, queue_views
    from app.web.auth import require_auth

    api_handlers = [
        "list_subscriptions",
        "create_subscription",
        "delete_subscription",
        "delete_episode",
        "check_subscription_updates",
        "process_episode",
        "cancel_episode",
        "search_podcasts",
        "track_listen",
    ]
    web_handlers = [
        "api_reprocess_episode",
        "api_ignore_episode",
        "manual_download_episode",
        "add_subscription",
        "update_settings",
    ]

    _check_dependencies([api_router], api_handlers, require_auth)
    _check_dependencies(
        [queue_views.router, episode_views.router, library.router], web_handlers, require_auth
    )


def _check_dependencies(routers: list[APIRouter], handlers: list[str], expected: object) -> None:
    for name in handlers:
        matches = [
            r
            for router in routers
            for r in router.routes
            if isinstance(r, APIRoute) and r.name == name
        ]
        assert matches, f"{name} not found"
        for route in matches:
            assert any(dep.call is expected for dep in route.dependant.dependencies), (
                f"{name} lacks the required route-level dependency"
            )


def test_user_management_delete_uses_post_route() -> None:
    router_source = _route_source()
    users_template = Path("app/web/templates/admin/users.html").read_text(encoding="utf-8")

    assert '@router.post("/admin/users/{user_id}/delete")' in router_source
    assert 'action="/admin/users/{{ active_user.id }}/delete"' in users_template
    assert 'action="/admin/users/delete/' not in users_template


def test_user_management_has_admin_create_user_form() -> None:
    from app.web.auth import require_admin
    from app.web.users import router

    users_template = Path("app/web/templates/admin/users.html").read_text(encoding="utf-8")
    _check_dependencies([router], ["create_user"], require_admin)
    assert any(
        isinstance(route, APIRoute)
        and route.name == "create_user"
        and route.path == "/admin/users"
        and "POST" in (route.methods or set())
        for route in router.routes
    )
    assert 'action="/admin/users"' in users_template
    assert "text('confirm_password'" in users_template
    assert "toggle('is_admin'" in users_template


@pytest.mark.parametrize("enabled", [False, True])
def test_login_page_offers_public_subscribe_link_when_enabled(
    isolated_data_dir: Path, enabled: bool
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.infra.database import get_db_connection, init_db
    from app.web.accounts import router

    init_db()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET public_subscribe_page_enabled=? WHERE id=1", (enabled,)
        )
        conn.commit()
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        page = client.get("/login")
    assert page.status_code == 200
    assert ('href="/subscribe"' in page.text) is enabled
    assert ("Browse and subscribe here" in page.text) is enabled


def test_protected_feed_links_warn_that_tokens_are_bearer_secrets() -> None:
    feed_access_template = Path("app/web/templates/admin/feed_access.html").read_text(
        encoding="utf-8"
    )
    index_template = Path("app/web/templates/admin/users.html").read_text(encoding="utf-8")
    episodes_template = Path("app/web/templates/episodes.html").read_text(encoding="utf-8")
    router_source = _route_source()

    for template_source in [feed_access_template, index_template, episodes_template]:
        assert "bearer secret" in template_source
        assert "until the token is revoked" in template_source

    assert '"settings": global_settings' in router_source


def test_manual_download_uses_repository_enqueue_path() -> None:
    router_source = _route_source()

    assert "ep_repo.queue_manual(episode_id)" in router_source
    assert "await proc.process_queue()" in router_source


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "null"},
        {"origin": "not-an-origin", "referer": "http://app.local/"},
        {"sec-fetch-site": "cross-site"},
    ],
)
def test_same_origin_rejects_opaque_or_cross_site_browser_context(headers: dict[str, str]) -> None:
    assert not is_same_origin_request(make_request(method="POST", headers=headers))


def _route_source() -> str:
    return "\n".join(path.read_text(encoding="utf8") for path in Path("app/web").glob("*.py"))
