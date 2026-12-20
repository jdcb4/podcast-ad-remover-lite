import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from httpx import HTTPError

from app.core.artwork import ArtworkWatermarker
from app.core.models import Subscription, SubscriptionCreate, User
from app.core.notifications import (
    EVENT_BREAKING_ERROR,
    EVENT_NEW_PODCAST,
    send_notification_async,
)
from app.core.permissions import can_manage_subscription as _can_manage_subscription
from app.core.processor import Processor
from app.core.sources import resolve_source
from app.core.speech import speech_ready
from app.core.utils import get_global_settings
from app.web.auth import require_admin, require_auth
from app.web.dashboard import render_index
from app.web.views import (
    generate_rss_links,
    real_user_id,
    reconcile_artwork_and_feeds,
    safe_local_redirect,
    sub_repo,
)

logger = logging.getLogger(__name__)


router = APIRouter()


@router.post("/add", response_class=HTMLResponse)
async def add_subscription(
    request: Request,
    background_tasks: BackgroundTasks,
    feed_url: str = Form(...),
    initial_count: str = Form("inherit"),
    *,
    user: Annotated[User, Depends(require_auth)],
) -> Response:
    try:
        source = await asyncio.to_thread(resolve_source, feed_url)
        feed_url = source.canonical_url

        existing = sub_repo.get_by_source_identity(
            source.source_type, source.external_id
        ) or sub_repo.get_by_url(feed_url)
        if existing:
            added = sub_repo.add_to_user_library(real_user_id(user), existing.id)
            message = (
                "Podcast added to My Podcasts from the library"
                if added
                else "Podcast is already in My Podcasts"
            )
            return RedirectResponse(url=f"/?view=mine&success={quote(message)}", status_code=303)

        app_settings = get_global_settings()

        inherit_retention = str(initial_count).strip().lower() == "inherit"
        default_retention_limit = app_settings["default_retention_limit"]
        if default_retention_limit is None:
            default_retention_limit = 1
        if inherit_retention:
            retention_limit = default_retention_limit
            initial_limit = retention_limit
        else:
            try:
                retention_limit = int(initial_count)
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid initial episode count") from exc
            if retention_limit > 2147483647:
                raise ValueError("Initial episode count is too large")
            if retention_limit < 0:
                raise ValueError("Initial episode count cannot be negative")
            initial_limit = retention_limit

        slug = sub_repo.available_slug(source.slug, source.external_id)
        sub_create = SubscriptionCreate(feed_url=feed_url)
        new_sub = sub_repo.create(
            sub_create,
            source.title,
            slug,
            image_url=source.image_url,
            description=source.description,
            retention_limit=retention_limit,
            owner_user_id=real_user_id(user),
            inherit_retention=inherit_retention,
            source_type=source.source_type,
            source_external_id=source.external_id,
        )

        # Apply other global defaults immediately
        sub_repo.update_settings(
            new_sub.id,
            remove_ads=bool(app_settings["default_remove_ads"]),
            remove_promos=bool(app_settings["default_remove_promos"]),
            remove_intros=bool(app_settings["default_remove_intros"]),
            remove_outros=bool(app_settings["default_remove_outros"]),
            custom_instructions=app_settings["default_custom_instructions"],
            append_summary=False,
            append_title_intro=bool(app_settings["default_append_title_intro"]),
            ai_rewrite_description=bool(app_settings["default_ai_rewrite_description"]),
            ai_audio_summary=bool(app_settings["default_ai_audio_summary"]),
            retention_days=app_settings["default_retention_days"]
            if app_settings["default_retention_days"] is not None
            else 30,
            manual_retention_days=app_settings["default_manual_retention_days"]
            if app_settings["default_manual_retention_days"] is not None
            else 14,
            retention_limit=retention_limit,
        )

        async def setup_subscription(sub_id: int, title: str, limit: int) -> None:
            from app.core.processor import Processor

            try:
                try:
                    await asyncio.to_thread(ArtworkWatermarker().reconcile, sub_id)
                except (HTTPError, OSError, ValueError, RuntimeError, sqlite3.Error):
                    logger.warning("Initial artwork generation failed for subscription %s", sub_id)

                await send_notification_async(
                    EVENT_NEW_PODCAST,
                    "Podcast added",
                    f"{title} was added to the global podcast library.",
                    severity="success",
                )

                # Now check feeds and process queue
                proc = Processor()
                await proc.check_feeds(subscription_id=sub_id, limit=limit)
                await proc.process_queue()

            except (HTTPError, OSError, ValueError, RuntimeError, sqlite3.Error):
                logger.error("Error setting up subscription %s", sub_id)
                await send_notification_async(
                    EVENT_BREAKING_ERROR,
                    "Podcast setup failed",
                    "A new podcast could not be set up.",
                    severity="error",
                )

        background_tasks.add_task(setup_subscription, new_sub.id, source.title, initial_limit)

        return RedirectResponse(url="/", status_code=303)
    except (HTTPError, OSError, ValueError, sqlite3.Error) as exc:
        message = str(exc)
        safe = {
            "Only HTTP and HTTPS URLs are supported",
            "Initial episode count cannot be negative",
            "Initial episode count is too large",
            "Invalid initial episode count",
        }
        return render_index(
            request,
            error=message
            if message in safe
            else "Could not add this podcast. Check the feed URL and try again.",
        )


@router.post("/subscriptions/{subscription_id}/library")
async def update_user_library_membership(
    request: Request,
    subscription_id: int,
    action: str = Form("toggle"),
    redirect_to: str | None = Form(None),
    *,
    user: Annotated[User, Depends(require_auth)],
) -> Response:
    sub = sub_repo.get_by_id(subscription_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")

    user_id = real_user_id(user)
    if not user_id:
        return RedirectResponse(url=safe_local_redirect(redirect_to, "/"), status_code=303)

    is_member = sub_repo.is_in_user_library(user_id, subscription_id)
    changed = False
    if action == "add" or (action == "toggle" and not is_member):
        changed = sub_repo.add_to_user_library(user_id, subscription_id)
        message = "Podcast added to My Podcasts" if changed else "Podcast is already in My Podcasts"
    elif action == "remove" or (action == "toggle" and is_member):
        changed = sub_repo.remove_from_user_library(user_id, subscription_id)
        message = (
            "Podcast removed from My Podcasts" if changed else "Podcast was not in My Podcasts"
        )
    else:
        message = "No library change made"

    in_user_library = sub_repo.is_in_user_library(user_id, subscription_id)
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(
            {
                "status": "updated",
                "subscription_id": subscription_id,
                "changed": changed,
                "in_user_library": in_user_library,
                "user_library_count": sub_repo.count_user_library_members(subscription_id),
                "message": message,
            }
        )

    target = safe_local_redirect(redirect_to, "/")
    separator = "&" if "?" in target else "?"
    return RedirectResponse(url=f"{target}{separator}success={quote(message)}", status_code=303)


@router.post("/subscriptions/{subscription_id}/owner")
async def update_subscription_owner(
    subscription_id: int,
    owner_user_id: str = Form(""),
    *,
    _admin_user: Annotated[User, Depends(require_admin)],
) -> RedirectResponse:
    owner_user_id = owner_user_id.strip()
    new_owner_id = None
    if owner_user_id:
        try:
            new_owner_id = int(owner_user_id)
        except ValueError:
            return RedirectResponse(
                url=f"/subscriptions/{subscription_id}?error=Invalid+owner", status_code=303
            )
        if not 0 < new_owner_id < 2**63:
            return RedirectResponse(
                url=f"/subscriptions/{subscription_id}?error=Invalid+owner", status_code=303
            )

    updated = sub_repo.set_owner(subscription_id, new_owner_id)
    if not updated:
        return RedirectResponse(
            url=f"/subscriptions/{subscription_id}?error=Owner+or+podcast+not+found",
            status_code=303,
        )

    message = "Podcast owner updated" if new_owner_id else "Podcast owner cleared"
    return RedirectResponse(
        url=f"/subscriptions/{subscription_id}?success={quote(message)}", status_code=303
    )


@router.post("/subscriptions/export-opml")
async def export_selected_podcasts(
    request: Request,
    subscription_ids: Annotated[list[int], Form()],
    user: Annotated[User, Depends(require_auth)],
) -> Response:
    from xml.etree import ElementTree as ET

    from app.web.podcast_import import require_import_origin

    require_import_origin(request)
    ids = list(dict.fromkeys(subscription_ids))
    if not ids or len(subscription_ids) > 1500 or len(ids) > 500:
        raise HTTPException(400, "Select between 1 and 500 podcasts to export.")
    subscriptions: list[Subscription] = []
    for identifier in ids:
        sub = sub_repo.get_by_id(identifier)
        if sub is None or sub.deletion_status is not None:
            raise HTTPException(404, "One or more selected podcasts are no longer available.")
        subscriptions.append(sub)
    # Shared Library podcasts are subscribable even when this user cannot manage
    # their processing settings. Export never changes membership or processing.
    global_settings = get_global_settings()
    root = ET.Element("opml", version="2.0")
    ET.SubElement(ET.SubElement(root, "head"), "title").text = "PAR subscriptions"
    body = ET.SubElement(root, "body")
    for sub in subscriptions:
        ET.SubElement(
            body,
            "outline",
            text=sub.title or "Untitled podcast",
            title=sub.title or "Untitled podcast",
            type="rss",
            xmlUrl=generate_rss_links(request, sub, global_settings, user)["rss"],
        )
    return Response(
        ET.tostring(root, encoding="utf-8", xml_declaration=True),
        media_type="text/x-opml",
        headers={
            "Content-Disposition": 'attachment; filename="par-subscriptions.opml"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _validate_selection(
    user: User,
    subscription_ids: list[int],
    *,
    pause_mode: str,
    content_mode: str,
    retention_mode: str,
    features_mode: str,
    instructions_mode: str,
    owner_mode: str,
    owner_user_id: str,
) -> tuple[list[int], int | None]:
    if pause_mode not in {"unchanged", "pause", "resume"}:
        raise HTTPException(422, "Invalid pause mode")
    if pause_mode != "unchanged" and not user.is_admin:
        raise HTTPException(403, "Only administrators can pause feeds")
    ids = list(dict.fromkeys(subscription_ids))
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one podcast")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="Bulk updates are limited to 500 podcasts")

    valid_group_modes = {"unchanged", "inherit", "override"}
    if any(
        mode not in valid_group_modes for mode in (content_mode, retention_mode, features_mode)
    ) or instructions_mode not in {"unchanged", "inherit", "override", "clear"}:
        raise HTTPException(status_code=400, detail="Invalid bulk settings mode")
    if owner_mode not in {"unchanged", "set", "clear"}:
        raise HTTPException(status_code=400, detail="Invalid owner update mode")

    subscriptions = [sub_repo.get_by_id(subscription_id) for subscription_id in ids]
    if any(sub is None for sub in subscriptions):
        raise HTTPException(status_code=404, detail="One or more podcasts no longer exist")
    if any(not _can_manage_subscription(user, sub) for sub in subscriptions):
        raise HTTPException(
            status_code=403,
            detail="The selection contains a podcast you are not allowed to manage",
        )
    if owner_mode != "unchanged" and not getattr(user, "is_admin", False):
        raise HTTPException(status_code=403, detail="Only administrators can reassign owners")

    owner_id = None
    if owner_mode == "set":
        try:
            owner_id = int(owner_user_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Select a valid owner") from exc
        if not 0 < owner_id < 2**63:
            raise HTTPException(status_code=400, detail="Select a valid owner")
    return ids, owner_id


@router.post("/subscriptions/bulk-settings")
async def bulk_update_subscription_settings(
    background_tasks: BackgroundTasks,
    subscription_ids: Annotated[list[int], Form()],
    *,
    content_mode: str = Form("unchanged"),
    pause_mode: Annotated[str, Form()] = "unchanged",
    remove_ads: bool = Form(False),
    remove_promos: bool = Form(False),
    remove_intros: bool = Form(False),
    remove_outros: bool = Form(False),
    retention_mode: str = Form("unchanged"),
    retention_limit: int = Form(1),
    retention_days: int = Form(30),
    manual_retention_days: int = Form(14),
    features_mode: str = Form("unchanged"),
    ai_rewrite_description: bool = Form(False),
    ai_audio_summary: bool = Form(False),
    append_title_intro: bool = Form(False),
    watermark_artwork: bool = Form(False),
    instructions_mode: str = Form("unchanged"),
    custom_instructions: str = Form(""),
    owner_mode: str = Form("unchanged"),
    owner_user_id: str = Form(""),
    user: Annotated[User, Depends(require_auth)],
) -> RedirectResponse:
    ids, owner_id = _validate_selection(
        user,
        subscription_ids,
        pause_mode=pause_mode,
        content_mode=content_mode,
        retention_mode=retention_mode,
        features_mode=features_mode,
        instructions_mode=instructions_mode,
        owner_mode=owner_mode,
        owner_user_id=owner_user_id,
    )
    custom_instructions = custom_instructions.strip()
    if retention_mode == "override" and (
        max(retention_limit, retention_days, manual_retention_days) > 2147483647
        or retention_limit < 0
        or retention_days < 1
        or manual_retention_days < 1
    ):
        raise HTTPException(
            status_code=400, detail="Retention values are outside the allowed range"
        )

    changes: dict[str, object] = {}

    def set_value(column: str, value: object) -> None:
        changes[column] = value

    if pause_mode != "unchanged":
        set_value("processing_paused", int(pause_mode == "pause"))

    if content_mode == "inherit":
        set_value("inherit_content_removal", 1)
    elif content_mode == "override":
        set_value("inherit_content_removal", 0)
        for column, value in (
            ("remove_ads", remove_ads),
            ("remove_promos", remove_promos),
            ("remove_intros", remove_intros),
            ("remove_outros", remove_outros),
        ):
            set_value(column, int(value))

    _apply_retention(
        set_value, retention_mode, retention_limit, retention_days, manual_retention_days
    )
    if features_mode == "inherit":
        set_value("inherit_default_features", 1)
    elif features_mode == "override":
        set_value("inherit_default_features", 0)
        for column, value in (
            ("ai_rewrite_description", ai_rewrite_description),
            ("ai_audio_summary", ai_audio_summary),
            ("append_title_intro", append_title_intro),
            ("watermark_artwork", watermark_artwork),
        ):
            if column in ("ai_audio_summary", "append_title_intro") and not speech_ready(
                get_global_settings()
            ):
                continue
            set_value(column, int(value))

    if instructions_mode == "inherit":
        raise HTTPException(422, "Global classification guidance was retired in v2")
    if instructions_mode == "clear":
        set_value("inherit_custom_instructions", 0)
        set_value("custom_instructions", None)
    elif instructions_mode == "override":
        set_value("inherit_custom_instructions", 0)
        set_value("custom_instructions", custom_instructions)

    if owner_mode == "set":
        set_value("owner_user_id", owner_id)
    elif owner_mode == "clear":
        set_value("owner_user_id", None)

    if not changes:
        return RedirectResponse(
            url="/?view=library&success=" + quote("No bulk changes selected"),
            status_code=303,
        )

    _save_bulk_settings(ids, changes, user)

    async def post_bulk_update_tasks() -> None:
        await asyncio.to_thread(reconcile_artwork_and_feeds, ids)
        processor = Processor()
        await processor.cleanup_old_episodes()
        for subscription_id in ids:
            await processor.check_feeds(subscription_id)

    background_tasks.add_task(post_bulk_update_tasks)
    return RedirectResponse(
        url="/?view=library&success="
        + quote(f"Updated settings for {len(ids)} podcast{'s' if len(ids) != 1 else ''}"),
        status_code=303,
    )


@router.post("/subscriptions/bulk-delete")
async def bulk_delete_subscriptions(
    background_tasks: BackgroundTasks,
    subscription_ids: Annotated[list[int], Form()],
    delete_confirmation: str = Form(""),
    *,
    _admin_user: Annotated[User, Depends(require_admin)],
) -> RedirectResponse:
    """Start the normal durable deletion workflow for selected subscriptions."""
    ids = list(dict.fromkeys(subscription_ids))
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one podcast")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="Bulk deletion is limited to 500 podcasts")
    if delete_confirmation != "delete":
        raise HTTPException(status_code=400, detail="Confirm the permanent bulk deletion")

    subscriptions = [sub_repo.get_by_id(subscription_id) for subscription_id in ids]
    if any(sub is None for sub in subscriptions):
        raise HTTPException(status_code=404, detail="One or more podcasts no longer exist")

    processor = Processor()
    for subscription_id in ids:
        await asyncio.to_thread(processor.sub_repo.begin_deletion, subscription_id)

    async def finish_bulk_deletion() -> None:
        for subscription_id in ids:
            try:
                await processor.delete_subscription(subscription_id)
            except Exception:
                logger.exception(
                    "Background cleanup failed for bulk-deleted subscription %s; "
                    "the durable deletion state will be retried",
                    subscription_id,
                )

    background_tasks.add_task(finish_bulk_deletion)
    return RedirectResponse(
        url="/?view=library&success="
        + quote(f"Deletion started for {len(ids)} podcast{'s' if len(ids) != 1 else ''}"),
        status_code=303,
    )


def _apply_retention(
    set_value: Callable[[str, object], None],
    retention_mode: str,
    retention_limit: int,
    retention_days: int,
    manual_retention_days: int,
) -> None:
    if retention_mode == "inherit":
        set_value("inherit_retention", 1)
    elif retention_mode == "override":
        set_value("inherit_retention", 0)
        set_value("retention_limit", retention_limit)
        set_value("retention_days", retention_days)
        set_value("manual_retention_days", manual_retention_days)


def _save_bulk_settings(ids: list[int], changes: dict[str, object], user: User) -> None:
    try:
        sub_repo.apply_bulk_settings(ids, changes, actor=user)
    except ValueError as exc:
        raise HTTPException(400, "The selected owner or podcast is no longer available.") from exc
    except PermissionError as exc:
        raise HTTPException(403, "Only owners and admins may change these settings.") from exc
