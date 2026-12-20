import asyncio
import logging
import re
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from app.core.config import settings as runtime_settings
from app.core.models import User
from app.core.speech import speech_ready
from app.core.unified_feed import (
    DEFAULT_UNIFIED_FEED_DESCRIPTION,
    DEFAULT_UNIFIED_FEED_TITLE,
    normalize_unified_feed_settings,
    resolve_unified_feed_artwork_preview,
    resolve_unified_feed_settings,
)
from app.core.utils import get_app_base_url, get_global_settings
from app.infra import admin_settings
from app.web.auth import require_admin
from app.web.auth_utils import get_request_base_origin
from app.web.views import (
    build_rss_links,
    get_csp_nonce,
    reconcile_artwork_and_feeds,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


@router.get("/artwork/unified/{filename}")
async def unified_artwork(filename: str) -> FileResponse:
    if not re.fullmatch(r"[a-f0-9]{64}\.jpg", filename):
        raise HTTPException(404)
    path = Path(runtime_settings.ARTWORK_DIR) / "unified" / filename
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


# --- Admin: Podcast Preferences ---
@router.get("/admin/unified-feed", response_class=HTMLResponse)
async def admin_unified_feed(
    request: Request,
    admin_user: Annotated[User, Depends(require_admin)],
) -> HTMLResponse:
    global_settings = get_global_settings()
    base_url = get_app_base_url(global_settings, request)
    feed_settings = resolve_unified_feed_settings(global_settings, base_url)
    links = build_rss_links(request, "/feed/unified.xml", global_settings, admin_user)

    return templates.TemplateResponse(
        request=request,
        name="admin/unified_feed.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": admin_user,
            "settings": feed_settings,
            "feed_url": links["direct"],
            "artwork_preview_url": resolve_unified_feed_artwork_preview(
                feed_settings["artwork_url"]
                if feed_settings["artwork_source"] != "default"
                else None,
                get_request_base_origin(request),
            ),
            "default_title": DEFAULT_UNIFIED_FEED_TITLE,
            "default_description": DEFAULT_UNIFIED_FEED_DESCRIPTION,
            "active_tab": "unified_feed",
        },
    )


@router.post("/admin/unified-feed/update", dependencies=[Depends(require_admin)])
async def update_unified_feed_settings(
    background_tasks: BackgroundTasks,
    unified_feed_title: Annotated[str, Form()],
    *,
    artwork_source: Annotated[str, Form()] = "default",
    artwork_upload: Annotated[UploadFile | None, File()] = None,
    unified_feed_include_podcast_name: Annotated[bool, Form()] = False,
    unified_feed_artwork_url: Annotated[str, Form()] = "",
) -> RedirectResponse:
    try:
        normalized = normalize_unified_feed_settings(
            unified_feed_title,
            DEFAULT_UNIFIED_FEED_DESCRIPTION,
            unified_feed_include_podcast_name,
            unified_feed_artwork_url,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/admin/unified-feed?error={quote(str(exc))}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    from app.core.feed_artwork import MAX_UPLOAD_BYTES, save_artwork

    upload_name = get_global_settings().get("unified_feed_artwork_upload")
    try:
        if artwork_source not in ("default", "url", "upload"):
            raise ValueError("Choose an artwork source")
        if artwork_upload and artwork_upload.filename:
            payload = await artwork_upload.read(MAX_UPLOAD_BYTES + 1)
            upload_name = await asyncio.to_thread(save_artwork, payload)
        if artwork_source == "upload" and not upload_name:
            raise ValueError("Upload an image first")
        if artwork_source == "url" and not normalized["custom_artwork_url"]:
            raise ValueError("Enter an artwork URL")
    except ValueError as exc:
        return RedirectResponse(f"/admin/unified-feed?error={quote(str(exc))}", status_code=303)

    admin_settings.save(
        admin_settings.UnifiedFeed(
            unified_feed_title=normalized["title"],
            unified_feed_description=normalized["description"],
            unified_feed_include_podcast_name=normalized["include_podcast_name"],
            unified_feed_artwork_url=normalized["custom_artwork_url"],
            unified_feed_artwork_source=artwork_source,
            unified_feed_artwork_upload=upload_name,
        )
    )

    from app.core.rss_gen import RSSGenerator

    background_tasks.add_task(RSSGenerator().generate_unified_feed)
    return RedirectResponse(
        url="/admin/unified-feed?success=Unified+feed+settings+updated",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/admin/unified-feed/reset", dependencies=[Depends(require_admin)])
async def reset_unified_feed_settings(
    background_tasks: BackgroundTasks,
) -> RedirectResponse:
    admin_settings.save(
        admin_settings.UnifiedFeed(
            unified_feed_title=DEFAULT_UNIFIED_FEED_TITLE,
            unified_feed_description=DEFAULT_UNIFIED_FEED_DESCRIPTION,
            unified_feed_include_podcast_name=True,
            unified_feed_artwork_url=None,
            unified_feed_artwork_source="default",
            unified_feed_artwork_upload=None,
        )
    )

    from app.core.rss_gen import RSSGenerator

    background_tasks.add_task(RSSGenerator().generate_unified_feed)
    return RedirectResponse(
        url="/admin/unified-feed?success=Unified+feed+defaults+restored",
        status_code=status.HTTP_303_SEE_OTHER,
    )


# --- Admin: Global Subscription Settings ---
@router.get("/admin/global-subscription-settings", response_class=HTMLResponse)
async def admin_global_subscription_settings(
    request: Request, user: Annotated[User, Depends(require_admin)]
) -> HTMLResponse:
    from app.core.podcast_titles import podcast_feed_title

    settings_row = get_global_settings()
    return templates.TemplateResponse(
        request=request,
        name="admin/global_subscription_settings.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "settings": settings_row,
            "active_tab": "global_subs",
            "podcast_title_example": podcast_feed_title("The Rest is History", dict(settings_row)),
        },
    )


@router.post("/admin/global-subscription-settings/update", dependencies=[Depends(require_admin)])
async def update_global_subscription_settings(
    background_tasks: BackgroundTasks,
    *,
    default_remove_ads: Annotated[bool, Form()] = False,
    default_remove_promos: Annotated[bool, Form()] = False,
    default_remove_intros: Annotated[bool, Form()] = False,
    default_remove_outros: Annotated[bool, Form()] = False,
    default_ai_rewrite_description: Annotated[bool, Form()] = False,
    default_ai_audio_summary: Annotated[bool, Form()] = False,
    default_append_title_intro: Annotated[bool, Form()] = False,
    default_watermark_artwork: Annotated[bool, Form()] = False,
    default_retention_limit: Annotated[int, Form(ge=0)] = 1,
    default_retention_days: Annotated[int, Form(ge=0)] = 30,
    default_manual_retention_days: Annotated[int, Form(ge=0)] = 14,
    default_processing_workflow: Annotated[str | None, Form()] = None,
    default_remove_non_editorial_non_speech: Annotated[bool | None, Form()] = None,
    default_minimum_retained_seconds: Annotated[float | None, Form()] = None,
    timeline_settings_present: Annotated[bool, Form()] = False,
    cut_tone_enabled: Annotated[bool, Form()] = False,
    podcast_titles_present: Annotated[bool, Form()] = False,
    podcast_title_prefix_enabled: Annotated[bool, Form()] = False,
    podcast_title_prefix: Annotated[str | None, Form()] = None,
    podcast_title_suffix_enabled: Annotated[bool, Form()] = False,
    podcast_title_suffix: Annotated[str | None, Form()] = None,
) -> RedirectResponse:
    saved = get_global_settings()
    from app.core.podcast_titles import validate_title_affix

    title_updates: dict[str, str | bool] = {}
    if podcast_titles_present:
        try:
            for kind, enabled, value in (
                ("prefix", podcast_title_prefix_enabled, podcast_title_prefix),
                ("suffix", podcast_title_suffix_enabled, podcast_title_suffix),
            ):
                # Disabled inputs are omitted by browsers; keep their saved text.
                text = (
                    saved[f"podcast_title_{kind}"]
                    if value is None and not enabled
                    else (value or "")
                )
                title_updates[f"podcast_title_{kind}"] = validate_title_affix(
                    text, kind.capitalize(), enabled
                )
                title_updates[f"podcast_title_{kind}_enabled"] = enabled
        except ValueError as exc:
            return RedirectResponse(
                "/admin/global-subscription-settings?error=" + quote(str(exc)), status_code=303
            )
    if not speech_ready(saved):
        default_ai_audio_summary = bool(saved.get("default_ai_audio_summary"))
        default_append_title_intro = bool(saved.get("default_append_title_intro"))
    from app.core.timeline import WORKFLOWS

    if default_processing_workflow is not None and default_processing_workflow not in WORKFLOWS:
        raise HTTPException(400, "Unknown processing workflow")
    if default_minimum_retained_seconds is not None and default_minimum_retained_seconds != 10:
        raise HTTPException(400, "Retained-island timing is fixed at 10 seconds")
    if timeline_settings_present:
        default_remove_non_editorial_non_speech = bool(default_remove_non_editorial_non_speech)
    updates: dict[str, object] = {
        **title_updates,
        "default_remove_ads": default_remove_ads,
        "default_remove_promos": default_remove_promos,
        "default_remove_intros": default_remove_intros,
        "default_remove_outros": default_remove_outros,
        "default_ai_rewrite_description": default_ai_rewrite_description,
        "default_ai_audio_summary": default_ai_audio_summary,
        "default_append_title_intro": default_append_title_intro,
        "default_watermark_artwork": default_watermark_artwork,
        "default_retention_limit": default_retention_limit,
        "default_retention_days": default_retention_days,
        "default_manual_retention_days": default_manual_retention_days,
        "default_custom_instructions": None,
        "whitelist_mode": False,
        "default_processing_workflow": "complete_timeline",
        "default_remove_editorial_non_speech": False,
        "cut_tone_enabled": cut_tone_enabled,
    }
    if default_remove_non_editorial_non_speech is not None:
        updates["default_remove_non_editorial_non_speech"] = default_remove_non_editorial_non_speech
    if default_minimum_retained_seconds is not None:
        updates["default_minimum_retained_seconds"] = default_minimum_retained_seconds
    admin_settings.save(admin_settings.SubscriptionDefaults.model_validate(updates))

    background_tasks.add_task(reconcile_artwork_and_feeds)

    return RedirectResponse(
        url="/admin/global-subscription-settings?success=Settings updated", status_code=303
    )
