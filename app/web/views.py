import logging
import os
import re
import sqlite3
from urllib.parse import quote

import httpx
from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.core.artwork import ArtworkWatermarker
from app.core.config import is_default_session_secret
from app.core.config import settings as runtime_settings
from app.core.models import Subscription
from app.core.speech import speech_ready
from app.core.utils import get_app_base_url, get_global_settings
from app.infra.repository import (
    ApiTokenRepository,
    EpisodeRepository,
    FeedTokenRepository,
    SubscriptionRepository,
)
from app.infra.user_admin import get_pending_requests_count as get_pending_requests_count
from app.infra.user_admin import setup_counts
from app.web.auth import get_current_user
from app.web.static_assets import configure_static_asset_versioning
from app.web.subscription_links import SubscriptionLinks, build_subscription_links
from app.web.template_filters import clean_description as safe_clean_description
from app.web.template_filters import compact_datetime, local_time, utc_isoformat
from app.web.template_filters import simple_markdown as safe_simple_markdown

logger = logging.getLogger(__name__)


TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates")


def _view_context(_request: Request) -> dict[str, object]:
    return {
        "cloud_audio": runtime_settings.CLOUD_AUDIO,
        "speech_ready": speech_ready,
        "processing_is_paused": lambda: bool(get_global_settings().get("processing_paused")),
    }


templates = Jinja2Templates(directory=TEMPLATE_DIR, context_processors=[_view_context])


# Helper to get CSP nonce from request
def get_csp_nonce(request: Request) -> str:
    """Extract CSP nonce from request state (set by SecurityHeadersMiddleware)"""
    return getattr(request.state, "csp_nonce", "")


templates.env.filters["simple_markdown"] = safe_simple_markdown
templates.env.filters["clean_description"] = safe_clean_description
templates.env.filters["compact_datetime"] = compact_datetime
templates.env.filters["local_time"] = local_time
templates.env.filters["utc_isoformat"] = utc_isoformat
configure_static_asset_versioning(templates)

sub_repo = SubscriptionRepository()
ep_repo = EpisodeRepository()
feed_token_repo = FeedTokenRepository()
api_token_repo = ApiTokenRepository()


def append_feed_access_to_enclosures(xml_content: str, param_name: str, token_value: str) -> str:
    """Append a feed access query parameter to enclosure URLs in RSS XML."""
    encoded_value = quote(token_value, safe="")

    def inject_auth(match: re.Match[str]) -> str:
        if match[0].startswith("<![CDATA["):
            return match[0]
        url = match.group(2)
        separator = "&amp;" if "?" in url else "?"
        return f"{match.group(1)}{url}{separator}{param_name}={encoded_value}"

    # Only generated enclosure elements receive credentials. Description CDATA can
    # contain arbitrary text, including literal XML-like fragments.
    return re.sub(
        r'<!\[CDATA\[.*?\]\]>|(<enclosure\s+url=")(https?://[^"]+)',
        inject_auth,
        xml_content,
        flags=re.DOTALL,
    )


def safe_local_redirect(target: str | None, fallback: str) -> str:
    """Allow redirects only to local app paths."""
    if not target:
        return fallback
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    return target


# Helper to get settings


def real_user_id(user: object) -> int | None:
    user_id = getattr(user, "id", None)
    return user_id if isinstance(user_id, int) and user_id > 0 else None


def reconcile_artwork_and_feeds(subscription_ids: list[int] | None = None) -> None:
    from app.core.rss_gen import RSSGenerator

    service = ArtworkWatermarker()
    subscriptions = sub_repo.get_all()
    selected = [
        sub for sub in subscriptions if subscription_ids is None or sub.id in subscription_ids
    ]
    for sub in selected:
        try:
            service.reconcile(sub.id)
        except (OSError, ValueError, httpx.HTTPError, sqlite3.Error) as exc:
            logger.warning(
                "Artwork reconciliation failed for subscription %s (%s)", sub.id, type(exc).__name__
            )

    generator = RSSGenerator()
    for sub in selected:
        generator.generate_feed(sub.id)
    generator.generate_unified_feed()


def build_rss_links(
    request: Request,
    feed_path: str,
    global_settings: dict[str, object],
    user_obj: object = None,
    include_auth_token: bool = True,
) -> SubscriptionLinks:
    """Consolidated logic for generating RSS links with optional auth injection."""
    base_url = get_app_base_url(global_settings, request)

    rss_url = f"{base_url}{feed_path}"

    # Inject Auth if Enabled
    auth_enabled_val = global_settings.get("enable_feed_auth")
    is_auth_enabled = (
        str(auth_enabled_val).lower() in ("1", "true", "yes", "on")
        if auth_enabled_val is not None
        else False
    )

    if is_auth_enabled and include_auth_token:
        token = get_or_create_feed_token(request, user_obj)
        if token:
            separator = "&" if "?" in rss_url else "?"
            rss_url = f"{rss_url}{separator}token={token}"

    return build_subscription_links(rss_url)


def generate_rss_links(
    request: Request,
    sub: Subscription,
    global_settings: dict[str, object],
    user_obj: object = None,
    include_auth_token: bool = True,
) -> SubscriptionLinks:
    return build_rss_links(
        request,
        f"/feeds/{sub.slug}.xml",
        global_settings,
        user_obj,
        include_auth_token,
    )


def get_setup_status(request: Request, global_settings: dict[str, object]) -> dict[str, object]:
    admin_count, subscription_count = setup_counts()
    base_url = get_app_base_url(global_settings, request)
    feed_auth_enabled = str(global_settings.get("enable_feed_auth")).lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    public_subscribe_enabled = str(
        global_settings.get("public_subscribe_page_enabled")
    ).lower() in ("1", "true", "yes", "on")
    auth_enabled = bool(global_settings.get("auth_enabled"))
    security_warnings: list[str] = []
    if is_default_session_secret():
        security_warnings.append(
            "SESSION_SECRET_KEY is still using the default value. "
            "Set a unique SESSION_SECRET_KEY before enabling dashboard or feed authentication."
        )
    if (
        (auth_enabled or feed_auth_enabled)
        and base_url.lower().startswith("https://")
        and not runtime_settings.COOKIE_SECURE
    ):
        security_warnings.append(
            "COOKIE_SECURE is false while authentication is enabled on an HTTPS base URL. "
            "Set COOKIE_SECURE=true when users access this app through HTTPS."
        )

    return {
        "admin_count": admin_count,
        "has_admin": admin_count > 0,
        "auth_enabled": auth_enabled,
        "base_url": base_url,
        "health_url": f"{base_url}/health",
        "subscribe_url": f"{base_url}/subscribe",
        "unified_feed_url": f"{base_url}/feed/unified.xml",
        "subscription_count": subscription_count,
        "feed_auth_enabled": feed_auth_enabled,
        "public_subscribe_enabled": public_subscribe_enabled,
        "security_warnings": security_warnings,
    }


def get_or_create_feed_token(request: Request, user_obj: object = None) -> str:
    """Return the current session's feed token, creating one if needed."""
    session_token = request.session.get("feed_token")
    user_id = real_user_id(user_obj)
    if isinstance(session_token, str):
        access = feed_token_repo.authenticate(session_token)
        if access and access.user_id == user_id:
            return session_token
    token = feed_token_repo.create(user_id=user_id, name="Generated subscription links")
    request.session["feed_token"] = token
    return token


def admin_context(request: Request, active_tab: str) -> dict[str, object]:
    settings = get_global_settings()
    return {
        "csp_nonce": get_csp_nonce(request),
        "user": get_current_user(request),
        "active_tab": active_tab,
        "settings": settings,
        "app_base_url": get_app_base_url(settings, request),
        "pending_requests_count": get_pending_requests_count(),
    }
