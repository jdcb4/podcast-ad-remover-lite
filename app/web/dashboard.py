import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.artwork import effective_artwork_url
from app.core.models import User
from app.core.permissions import can_manage_subscription as _can_manage_subscription
from app.core.queue_status import ActiveStatus, PositiveId, Progress, QueueUnavailable
from app.core.time_utils import utc_iso
from app.core.utils import get_global_settings
from app.infra.library_queries import dashboard_card, library_statistics, published_totals
from app.infra.repository import SubscriptionRepository
from app.web.auth import (
    SESSION_USER_KEY,
    get_current_user,
    require_auth,
)
from app.web.users import active_users
from app.web.views import (
    build_rss_links,
    ep_repo,
    generate_rss_links,
    get_csp_nonce,
    real_user_id,
    sub_repo,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


# Helper to render index with consistent data
def render_index(request: Request, error: str | None = None) -> HTMLResponse:
    sub_repo = SubscriptionRepository()
    user = get_current_user(request)
    user_id = real_user_id(user)
    requested_view = request.query_params.get("view") if hasattr(request, "query_params") else None
    library_view = (
        requested_view
        if requested_view in ("mine", "library")
        else ("mine" if user_id else "library")
    )
    subs = sub_repo.get_all(user_id=user_id, only_user=library_view == "mine")
    all_subs = sub_repo.get_all()

    stats = library_statistics(len(all_subs))
    subs_with_links: list[dict[str, object]] = []
    global_settings = get_global_settings()
    for sub in subs:
        card = dashboard_card(sub.id)
        latest = card.published[0] if card.published else None
        latest_any_ep = {"pub_date": card.pub_date}
        latest_episode_date = ""
        if latest_any_ep and latest_any_ep["pub_date"]:
            # Z-suffixed UTC ISO so browser-side new Date() parses it correctly
            latest_episode_date = utc_iso(latest_any_ep["pub_date"]) or str(
                latest_any_ep["pub_date"]
            )

        subs_with_links.append(
            {
                "sub": sub,
                "links": generate_rss_links(request, sub, global_settings, user),
                "episodes": [
                    ep.model_dump(include={"title", "published_date", "status"})
                    for ep in card.published
                ],
                "episode_count": ep_repo.count_by_subscription(sub.id),
                "processing_count": card.processing_count,
                "total_listens": ep_repo.get_subscription_listen_count(sub.id),
                "latest_ai_summary": latest.ai_summary if latest else None,
                "latest_description": latest.description if latest else None,
                "latest_episode_date": latest_episode_date,
                "in_user_library": sub_repo.is_in_user_library(user_id, sub.id)
                if user_id
                else True,
                "can_manage": _can_manage_subscription(user, sub),
                "owner_username": sub_repo.get_owner_username(sub.id),
                "user_library_count": card.user_library_count,
                "artwork_url": effective_artwork_url(sub),
            }
        )

    # Get queue data for dashboard display
    queue = ep_repo.get_queue()

    from app.core.provider_readiness import provider_configuration_error

    config_warning = provider_configuration_error(global_settings)

    # Generate Unified Links if subscriptions exist
    unified_links = None
    if all_subs:
        unified_links = build_rss_links(
            request,
            f"/feed/users/{user_id}/unified.xml"
            if library_view == "mine" and user_id
            else "/feed/unified.xml",
            global_settings,
            user,
        )

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "request": request,
            "user": user,
            "subscriptions": subs_with_links,
            "library_view": library_view,
            "my_podcast_count": len(sub_repo.get_all(user_id=user_id, only_user=True))
            if user_id
            else len(all_subs),
            "library_podcast_count": len(all_subs),
            "stats": stats,
            "error": error,
            "success": request.query_params.get("success")
            if hasattr(request, "query_params")
            else None,
            "config_warning": config_warning,
            "queue": queue,
            "unified_links": unified_links,
            "settings": global_settings,
            "active_users": active_users() if user and user.is_admin else [],
        },
    )


def _build_public_subscribe_context(
    request: Request, global_settings: dict[str, Any]
) -> dict[str, Any]:
    subs = sub_repo.get_all()
    public_links: list[dict[str, object]] = []
    for sub in subs:
        totals = published_totals(sub.id)
        public_links.append(
            {
                "sub": sub,
                "links": generate_rss_links(
                    request, sub, global_settings, include_auth_token=False
                ),
                "episode_count": totals.count,
                "latest_episode": totals.model_dump(exclude={"count"}) if totals.count else None,
                "artwork_url": effective_artwork_url(sub),
            }
        )

    unified_links = None
    if subs:
        unified_links = build_rss_links(
            request,
            "/feed/unified.xml",
            global_settings,
            include_auth_token=False,
        )

    feed_auth_enabled = str(global_settings.get("enable_feed_auth")).lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    return {
        "request": request,
        "csp_nonce": get_csp_nonce(request),
        "user": get_current_user(request) if request.session.get(SESSION_USER_KEY) else None,
        "subscriptions": public_links,
        "unified_links": unified_links,
        "feed_auth_enabled": feed_auth_enabled,
        "settings": global_settings,
    }


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return render_index(request)


class QueueItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", hide_input_in_errors=True)
    id: PositiveId
    title: str
    podcast_title: str
    status: ActiveStatus
    processing_step: str | None
    progress: Progress

    @field_validator("title", mode="before")
    @classmethod
    def episode_title(cls, value: object) -> object:
        return "Untitled episode" if value is None or value == "" else value

    @field_validator("podcast_title", mode="before")
    @classmethod
    def show_title(cls, value: object) -> object:
        return "Unknown podcast" if value is None or value == "" else value


class DashboardQueue(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    items: list[QueueItem]
    total: int = Field(ge=0)


@router.get("/api/dashboard/queue", response_model=DashboardQueue)
async def dashboard_queue() -> dict[str, Any]:
    """Return the small, user-facing processing queue payload for partial refreshes."""
    try:
        items = [QueueItem.model_validate(row) for row in ep_repo.get_queue()]
        return DashboardQueue(items=items, total=len(items)).model_dump()
    except ValidationError as exc:
        raise QueueUnavailable("Invalid dashboard queue") from exc


@router.get("/subscribe", response_class=HTMLResponse)
async def public_subscribe(request: Request) -> HTMLResponse:
    global_settings = get_global_settings()
    if not global_settings.get("public_subscribe_page_enabled"):
        raise HTTPException(status_code=404, detail="Subscribe page is disabled")

    return templates.TemplateResponse(
        request=request,
        name="public_subscribe.html",
        context=_build_public_subscribe_context(request, global_settings),
    )


@router.get("/stats", response_class=HTMLResponse)
async def statistics_page(
    request: Request, period: str = "all", *, user: Annotated[User, Depends(require_auth)]
) -> HTMLResponse:
    from app.core.statistics import get_statistics, statistics_periods

    if period not in {"all", "week", "month", "year"}:
        raise HTTPException(422, "Unknown statistics period")
    user_id = real_user_id(user)
    scopes = {"mine": user_id}
    if user.is_admin:
        scopes["library"] = None
    periods = statistics_periods()
    statistics = {
        scope: {
            "current": get_statistics(user_id=scope_user),
            "history": {
                key: get_statistics(
                    user_id=scope_user, period=key, historical=True, include_usage=user.is_admin
                )
                for key in periods
            },
        }
        for scope, scope_user in scopes.items()
    }
    return templates.TemplateResponse(
        request=request,
        name="stats.html",
        context={
            "request": request,
            "user": user,
            "csp_nonce": get_csp_nonce(request),
            "period": period,
            "statistics": statistics,
            "periods": periods,
        },
    )
