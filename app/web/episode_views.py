import asyncio
import logging
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.api.v2.schemas import EpisodeSummary
from app.core.artwork import effective_artwork_url
from app.core.models import User
from app.core.permissions import can_manage_subscription as _can_manage_subscription
from app.core.processor import Processor
from app.core.speech import speech_ready
from app.core.time_utils import with_utc_timestamps
from app.core.utils import get_global_settings
from app.infra.published_audio import AUDIO_TYPES
from app.web.auth import (
    require_admin,
    require_auth,
)
from app.web.template_filters import format_duration
from app.web.users import active_users
from app.web.views import (
    ep_repo,
    generate_rss_links,
    get_csp_nonce,
    real_user_id,
    reconcile_artwork_and_feeds,
    sub_repo,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


class EpisodeCard(EpisodeSummary):
    discovered_at: str | None
    is_manual_download: bool


def _retention_values(stored: dict[str, Any]) -> tuple[int, int, int]:
    def value(key: str, default: int) -> int:
        raw = stored.get(key)
        return default if raw is None else int(raw)

    return (
        value("retention_days", 30),
        value("manual_retention_days", 14),
        value("retention_limit", 1),
    )


def _basename(path: str | None) -> str:
    return path.split("/")[-1] if path else ""


@router.get("/episodes/{episode_id}/audio")
def play_episode(episode_id: int, download: bool = False) -> RedirectResponse:
    from app.core.config import settings as app_settings

    episode = ep_repo.get_by_id(episode_id)
    if not episode or episode.status == "ignored" or not episode.local_filename:
        raise HTTPException(404, "Published audio not found")
    path = Path(episode.local_filename).resolve()
    root = Path(app_settings.PODCASTS_DIR).resolve()
    from app.core.media_storage import StorageUnavailable, resolve

    try:
        if (
            path.suffix.lower() not in AUDIO_TYPES
            or not path.is_relative_to(root)
            or not resolve(path.relative_to(root).as_posix()).is_file()
        ):
            raise HTTPException(404, "Published audio not found")
    except (OSError, StorageUnavailable) as exc:
        raise HTTPException(503, "Media storage unavailable") from exc
    url = "/audio/" + quote(path.relative_to(root).as_posix(), safe="/")
    return RedirectResponse(url + ("?download=true" if download else ""), status_code=307)


@router.get("/subscriptions/{subscription_id}", response_class=HTMLResponse)
async def view_subscription(request: Request, subscription_id: int) -> Response:
    sub = sub_repo.get_by_id(subscription_id)
    if not sub:
        return RedirectResponse(url="/")

    # Initial page size for lazy loading
    initial_page_size = 20

    # Get first batch of episodes using pagination
    episodes = ep_repo.get_by_subscription_paginated(
        subscription_id, limit=initial_page_size, offset=0
    )
    total_episodes = ep_repo.count_by_subscription(subscription_id)
    has_more = total_episodes > initial_page_size

    # Generate Links
    global_settings = get_global_settings()

    # Get current user for nav bar and links
    from app.web import auth

    user = auth.get_current_user(request)
    user_id = real_user_id(user)

    links = generate_rss_links(request, sub, global_settings, user)

    # Get total listen count for this subscription
    total_listens = ep_repo.get_subscription_listen_count(sub.id)
    user_library_count = sub_repo.count_user_library_members(sub.id)

    return templates.TemplateResponse(
        request=request,
        name="episodes.html",
        context={
            "request": request,  # Required for some template helpers
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "subscription": sub,
            "episodes": episodes,
            "links": links,
            "is_in_user_library": sub_repo.is_in_user_library(user_id, sub.id) if user_id else True,
            "can_manage_subscription": _can_manage_subscription(user, sub),
            "owner_username": sub_repo.get_owner_username(sub.id),
            "user_library_count": user_library_count,
            "active_users": active_users() if user and user.is_admin else [],
            "basename": _basename,
            "format_duration": format_duration,
            "total_listens": total_listens,
            "total_episodes": total_episodes,
            "has_more": has_more,
            "page_size": initial_page_size,
            "settings": global_settings,
            "artwork_url": effective_artwork_url(sub),
        },
    )


@router.get("/api/subscriptions/{subscription_id}/episodes")
async def get_subscription_episodes_api(
    request: Request,
    subscription_id: int,
    *,
    limit: int = 20,
    offset: int = 0,
    search: str | None = None,
    category: Annotated[str, Query(alias="filter")] = "all",
    user: Annotated[User, Depends(require_auth)],
) -> dict[str, Any]:
    """Return episodes for a subscription as JSON for lazy loading. Supports search by title."""
    sub = sub_repo.get_by_id(subscription_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")

    if (
        limit < 1
        or limit > 100
        or not 0 <= offset <= 2_147_483_647
        or category not in {"all", "completed", "manual", "not-downloaded", "ignored", "played"}
    ):
        raise HTTPException(422, "Invalid episode pagination or filter")
    # Filter before pagination, with the same predicates for the count.
    episodes = ep_repo.get_by_subscription_paginated(
        subscription_id, limit=limit, offset=offset, search=search, category=category
    )
    total = ep_repo.count_by_subscription(subscription_id, search=search, category=category)

    # Convert sqlite rows to dicts, every timestamp Z-suffixed for the browser
    episodes_data = [
        EpisodeCard.model_validate(with_utc_timestamps(dict(ep))).model_dump() for ep in episodes
    ]

    return {
        "episodes": episodes_data,
        "html": templates.get_template("_episode_cards.html").render(
            request=request,
            episodes=episodes,
            format_duration=format_duration,
            can_manage_subscription=_can_manage_subscription(user, sub),
        ),
        "total": total,
        "offset": offset,
        "limit": limit,
        "search": search,
        "has_more": offset + len(episodes) < total,
        "subscription_slug": sub.slug,
    }


@router.post("/subscriptions/{subscription_id}/settings")
async def update_settings(
    subscription_id: int,
    background_tasks: BackgroundTasks,
    *,
    remove_ads: bool = Form(False),
    remove_promos: bool = Form(False),
    remove_intros: bool = Form(False),
    remove_outros: bool = Form(False),
    custom_instructions: str | None = Form(None, max_length=10000),
    append_summary: bool = Form(False),
    append_title_intro: bool = Form(False),
    ai_rewrite_description: bool = Form(False),
    ai_audio_summary: bool = Form(False),
    watermark_artwork: bool = Form(False),
    retention_days: int = Form(30),
    manual_retention_days: int = Form(14),
    retention_limit: int = Form(1),
    keep_whole_show: bool = Form(False),
    keep_whole_show_present: bool = Form(False),
    inherit_content_removal: bool = Form(False),
    inherit_retention: bool = Form(False),
    inherit_default_features: bool = Form(False),
    inherit_custom_instructions: bool = Form(False),
    processing_workflow: str | None = Form(None),
    inherit_processing_workflow: bool | None = Form(None),
    remove_editorial_non_speech: bool | None = Form(None),
    remove_non_editorial_non_speech: bool | None = Form(None),
    minimum_retained_seconds: float | None = Form(None),
    timeline_settings_present: bool = Form(False),
    user: Annotated[User, Depends(require_auth)],
) -> RedirectResponse:
    sub = sub_repo.get_by_id(subscription_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    if not _can_manage_subscription(user, sub):
        raise HTTPException(
            status_code=403, detail="Only admins and the podcast owner can change podcast settings"
        )

    if (
        min(retention_limit, retention_days, manual_retention_days) < 0
        or max(retention_limit, retention_days, manual_retention_days) > 2_147_483_647
    ):
        raise HTTPException(422, "Invalid retention settings")
    if remove_editorial_non_speech or inherit_custom_instructions or append_summary:
        raise HTTPException(
            422, "Editorial removal and global classification guidance were retired in v2"
        )
    remove_editorial_non_speech = False

    stored = sub.setting_overrides
    from app.core.timeline import WORKFLOWS

    if processing_workflow is not None and inherit_processing_workflow is None:
        inherit_processing_workflow = False
    if processing_workflow is not None and processing_workflow not in WORKFLOWS:
        raise HTTPException(400, "Unknown processing workflow")
    if minimum_retained_seconds is not None and minimum_retained_seconds != 10:
        raise HTTPException(400, "Retained-island timing is fixed at 10 seconds")
    if timeline_settings_present:
        inherit_processing_workflow = bool(inherit_processing_workflow)
        if inherit_processing_workflow:
            processing_workflow = stored.get("processing_workflow")
        if inherit_content_removal:
            remove_editorial_non_speech = stored.get("remove_editorial_non_speech")
            remove_non_editorial_non_speech = stored.get("remove_non_editorial_non_speech")
            minimum_retained_seconds = stored.get("minimum_retained_seconds")
        else:
            remove_editorial_non_speech = bool(remove_editorial_non_speech)
            remove_non_editorial_non_speech = bool(remove_non_editorial_non_speech)
    if inherit_content_removal:
        remove_ads = bool(stored.get("remove_ads"))
        remove_promos = bool(stored.get("remove_promos"))
        remove_intros = bool(stored.get("remove_intros"))
        remove_outros = bool(stored.get("remove_outros"))
    if inherit_retention:
        retention_days, manual_retention_days, retention_limit = _retention_values(stored)
    if inherit_default_features:
        append_summary = bool(stored.get("append_summary"))
        append_title_intro = bool(stored.get("append_title_intro"))
        ai_rewrite_description = bool(stored.get("ai_rewrite_description"))
        ai_audio_summary = bool(stored.get("ai_audio_summary"))
        watermark_artwork = bool(stored.get("watermark_artwork"))
    if not speech_ready(get_global_settings()):
        ai_audio_summary = bool(stored.get("ai_audio_summary"))
        append_title_intro = bool(stored.get("append_title_intro"))
    custom_instructions = (custom_instructions or "").strip() or None

    sub_repo.update_settings(
        subscription_id,
        remove_ads=remove_ads,
        remove_promos=remove_promos,
        remove_intros=remove_intros,
        remove_outros=remove_outros,
        custom_instructions=custom_instructions,
        append_summary=append_summary,
        append_title_intro=append_title_intro,
        ai_rewrite_description=ai_rewrite_description,
        ai_audio_summary=ai_audio_summary,
        retention_days=retention_days,
        manual_retention_days=manual_retention_days,
        retention_limit=retention_limit,
        inherit_content_removal=inherit_content_removal,
        inherit_retention=inherit_retention,
        inherit_default_features=inherit_default_features,
        inherit_custom_instructions=inherit_custom_instructions,
        watermark_artwork=watermark_artwork,
        processing_workflow=processing_workflow,
        inherit_processing_workflow=inherit_processing_workflow,
        remove_editorial_non_speech=remove_editorial_non_speech,
        remove_non_editorial_non_speech=remove_non_editorial_non_speech,
        minimum_retained_seconds=minimum_retained_seconds,
        keep_whole_show=keep_whole_show if keep_whole_show_present else None,
    )

    # Trigger processing if any ads/promos settings were changed
    proc = Processor()

    async def post_update_tasks(sub_id: int) -> None:
        await asyncio.to_thread(reconcile_artwork_and_feeds, [sub_id])
        await proc.cleanup_old_episodes()
        await proc.check_feeds(sub_id)
        await proc.process_queue()

    background_tasks.add_task(post_update_tasks, subscription_id)
    return RedirectResponse(url=f"/subscriptions/{subscription_id}", status_code=303)


@router.post("/subscriptions/{subscription_id}/network", dependencies=[Depends(require_admin)])
async def set_network_trust(
    subscription_id: int, trusted: Annotated[bool, Form()] = False
) -> RedirectResponse:
    from app.core.config import settings

    if trusted and not settings.ALLOW_PRIVATE_FEEDS:
        raise HTTPException(409, "Private feed access is disabled on this installation")
    if not sub_repo.set_network_trust(subscription_id, trusted):
        raise HTTPException(404, "Podcast not found")
    return RedirectResponse(url=f"/subscriptions/{subscription_id}", status_code=303)


@router.post("/subscriptions/{subscription_id}/pause")
async def pause_subscription(
    subscription_id: int,
    processing_paused: bool = Form(False),
    *,
    _user: Annotated[User, Depends(require_admin)],
) -> RedirectResponse:
    if not sub_repo.set_paused(subscription_id, processing_paused):
        raise HTTPException(404, "Podcast not found")
    return RedirectResponse(
        f"/subscriptions/{subscription_id}#processing-settings", status_code=303
    )
