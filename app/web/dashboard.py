import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.core.artwork import effective_artwork_url
from app.core.permissions import can_manage_subscription as _can_manage_subscription
from app.core.time_utils import utc_iso
from app.core.utils import get_global_settings
from app.infra.database import get_db_connection
from app.infra.repository import SubscriptionRepository
from app.web.auth import (
    SESSION_USER_KEY,
    get_current_user,
    require_auth,
)
from app.web.users import _active_users
from app.web.views import (
    _build_rss_links,
    ep_repo,
    generate_rss_links,
    get_csp_nonce,
    real_user_id,
    sub_repo,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


def _library_statistics(total_podcasts: int) -> dict[str, int | float]:
    with get_db_connection() as conn:
        totals = conn.execute("""
            SELECT COUNT(*) AS episodes, COALESCE(SUM(COALESCE(output_duration, duration)),0) AS seconds,
                   COALESCE(SUM(file_size),0) AS bytes
            FROM episodes WHERE local_filename IS NOT NULL AND status != 'ignored'
        """).fetchone()
    return {
        "podcasts": total_podcasts,
        "episodes": totals["episodes"],
        "hours": round(totals["seconds"] / 3600, 1),
        "size_gb": round(totals["bytes"] / 1024**3, 2),
    }


# Helper to render index with consistent data
def _render_index(request: Request, error: str | None = None):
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

    stats = _library_statistics(len(all_subs))
    subs_with_links = []
    global_settings = get_global_settings()
    for sub in subs:
        # Get completed episodes for this subscription
        with get_db_connection() as conn:
            episodes = conn.execute(
                """SELECT title, pub_date as published_date, status FROM episodes 
                   WHERE subscription_id = ? AND local_filename IS NOT NULL AND status != 'ignored'
                   ORDER BY pub_date DESC LIMIT 10""",
                (sub.id,),
            ).fetchall()

            # Get latest episode with AI summary
            latest_ep = conn.execute(
                """SELECT id, title, description, ai_summary, pub_date FROM episodes 
                   WHERE subscription_id = ? AND local_filename IS NOT NULL AND status != 'ignored'
                   ORDER BY pub_date DESC LIMIT 1""",
                (sub.id,),
            ).fetchone()

            # Get the latest episode date (any status) for filtering/sorting
            latest_any_ep = conn.execute(
                """SELECT pub_date FROM episodes 
                   WHERE subscription_id = ?
                   ORDER BY pub_date DESC LIMIT 1""",
                (sub.id,),
            ).fetchone()

            # Count processing/pending episodes for this subscription
            processing_row = conn.execute(
                """SELECT COUNT(*) as count FROM episodes 
                   WHERE subscription_id = ? AND status IN ('processing', 'pending')""",
                (sub.id,),
            ).fetchone()
            processing_count = processing_row["count"] if processing_row else 0
            user_library_row = conn.execute(
                "SELECT COUNT(*) as count FROM user_subscriptions WHERE subscription_id = ?",
                (sub.id,),
            ).fetchone()
            user_library_count = user_library_row["count"] if user_library_row else 0

        latest_summary = None
        latest_description = None
        latest_episode_date = ""
        if latest_ep:
            latest_summary = latest_ep["ai_summary"]
            latest_description = latest_ep["description"]
        if latest_any_ep and latest_any_ep["pub_date"]:
            # Z-suffixed UTC ISO so browser-side new Date() parses it correctly
            latest_episode_date = utc_iso(latest_any_ep["pub_date"]) or str(
                latest_any_ep["pub_date"]
            )

        subs_with_links.append(
            {
                "sub": sub,
                "links": generate_rss_links(request, sub, global_settings, user),
                "episodes": [dict(ep) for ep in episodes],
                "episode_count": ep_repo.count_by_subscription(sub.id),
                "processing_count": processing_count,
                "total_listens": ep_repo.get_subscription_listen_count(sub.id),
                "latest_ai_summary": latest_summary,
                "latest_description": latest_description,
                "latest_episode_date": latest_episode_date,
                "in_user_library": sub_repo.is_in_user_library(user_id, sub.id)
                if user_id
                else True,
                "can_manage": _can_manage_subscription(user, sub),
                "owner_username": sub_repo.get_owner_username(sub.id),
                "user_library_count": user_library_count,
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
        unified_links = _build_rss_links(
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
            "active_users": _active_users() if user and user.is_admin else [],
        },
    )


def _build_public_subscribe_context(request: Request, global_settings: dict):
    subs = sub_repo.get_all()
    public_links = []
    for sub in subs:
        with get_db_connection() as conn:
            row = conn.execute(
                """SELECT COUNT(*) as count
                   FROM episodes
                   WHERE subscription_id = ? AND local_filename IS NOT NULL AND status != 'ignored'""",
                (sub.id,),
            ).fetchone()
            latest = conn.execute(
                """SELECT title, pub_date
                   FROM episodes
                   WHERE subscription_id = ? AND local_filename IS NOT NULL AND status != 'ignored'
                   ORDER BY pub_date DESC LIMIT 1""",
                (sub.id,),
            ).fetchone()

        public_links.append(
            {
                "sub": sub,
                "links": generate_rss_links(
                    request, sub, global_settings, include_auth_token=False
                ),
                "episode_count": row["count"] if row else 0,
                "latest_episode": dict(latest) if latest else None,
                "artwork_url": effective_artwork_url(sub),
            }
        )

    unified_links = None
    if subs:
        unified_links = _build_rss_links(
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
async def index(request: Request):
    return _render_index(request)


@router.get("/api/dashboard/queue")
async def dashboard_queue():
    """Return the small, user-facing processing queue payload for partial refreshes."""
    items = []
    for episode in ep_repo.get_queue():
        items.append(
            {
                "id": episode.get("id"),
                "title": episode.get("title") or "Untitled episode",
                "podcast_title": episode.get("podcast_title") or "Unknown podcast",
                "status": episode.get("status") or "pending",
                "processing_step": episode.get("processing_step"),
                "progress": max(0, min(100, int(episode.get("progress") or 0))),
            }
        )
    return {"items": items, "total": len(items)}


@router.get("/subscribe", response_class=HTMLResponse)
async def public_subscribe(request: Request):
    global_settings = get_global_settings()
    if not global_settings.get("public_subscribe_page_enabled"):
        raise HTTPException(status_code=404, detail="Subscribe page is disabled")

    return templates.TemplateResponse(
        request=request,
        name="public_subscribe.html",
        context=_build_public_subscribe_context(request, global_settings),
    )


@router.get("/stats", response_class=HTMLResponse)
async def statistics_page(request: Request, period: str = "all", user=Depends(require_auth)):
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
