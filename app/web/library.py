import asyncio
import logging
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.core.artwork import ArtworkWatermarker
from app.core.models import SubscriptionCreate
from app.core.notifications import (
    EVENT_BREAKING_ERROR,
    EVENT_NEW_PODCAST,
    send_notification_async,
)
from app.core.permissions import can_manage_subscription as _can_manage_subscription
from app.core.sources import resolve_source
from app.infra.database import get_db_connection
from app.web.auth import require_admin, require_auth

logger = logging.getLogger(__name__)

from app.core.processor import Processor
from app.core.speech import speech_ready
from app.core.utils import get_global_settings
from app.web.dashboard import _render_index
from app.web.views import (
    _real_user_id,
    _reconcile_artwork_and_feeds,
    _safe_local_redirect,
    generate_rss_links,
    sub_repo,
)

router = APIRouter()


@router.post("/add", response_class=HTMLResponse)
async def add_subscription(
    request: Request,
    background_tasks: BackgroundTasks,
    feed_url: str = Form(...),
    initial_count: str = Form("inherit"),
    user=Depends(require_auth),
):
    try:
        source = await asyncio.to_thread(resolve_source, feed_url)
        feed_url = source.canonical_url

        existing = sub_repo.get_by_source_identity(
            source.source_type, source.external_id
        ) or sub_repo.get_by_url(feed_url)
        if existing:
            added = sub_repo.add_to_user_library(_real_user_id(user), existing.id)
            message = (
                "Podcast added to My Podcasts from the library"
                if added
                else "Podcast is already in My Podcasts"
            )
            return RedirectResponse(url=f"/?view=mine&success={quote(message)}", status_code=303)

        with get_db_connection() as conn:
            app_settings = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()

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
            owner_user_id=_real_user_id(user),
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
            retention_days=app_settings["default_retention_days"] or 30,
            manual_retention_days=app_settings["default_manual_retention_days"] or 14,
            retention_limit=retention_limit,
        )

        async def setup_subscription(sub_id: int, title: str, limit: int):
            from app.core.processor import Processor

            try:
                try:
                    ArtworkWatermarker().reconcile(sub_id)
                except Exception as exc:
                    logger.warning(
                        "Initial artwork generation failed for subscription %s: %s", sub_id, exc
                    )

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

            except Exception as e:
                logger.error(f"Error setting up subscription {sub_id}: {e}")
                await send_notification_async(
                    EVENT_BREAKING_ERROR,
                    "Podcast setup failed",
                    f"A new podcast could not be set up: {e}",
                    severity="error",
                )

        background_tasks.add_task(setup_subscription, new_sub.id, source.title, initial_limit)

        return RedirectResponse(url="/", status_code=303)
    except Exception as e:
        return _render_index(request, error=str(e))


@router.post("/subscriptions/{id}/library")
async def update_user_library_membership(
    request: Request,
    id: int,
    action: str = Form("toggle"),
    redirect_to: str = Form(None),
    user=Depends(require_auth),
):
    sub = sub_repo.get_by_id(id)
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")

    user_id = _real_user_id(user)
    if not user_id:
        return RedirectResponse(url=_safe_local_redirect(redirect_to, "/"), status_code=303)

    is_member = sub_repo.is_in_user_library(user_id, id)
    if action == "add" or (action == "toggle" and not is_member):
        changed = sub_repo.add_to_user_library(user_id, id)
        message = "Podcast added to My Podcasts" if changed else "Podcast is already in My Podcasts"
    elif action == "remove" or (action == "toggle" and is_member):
        changed = sub_repo.remove_from_user_library(user_id, id)
        message = (
            "Podcast removed from My Podcasts" if changed else "Podcast was not in My Podcasts"
        )
    else:
        message = "No library change made"

    in_user_library = sub_repo.is_in_user_library(user_id, id)
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(
            {
                "status": "updated",
                "subscription_id": id,
                "changed": changed if "changed" in locals() else False,
                "in_user_library": in_user_library,
                "user_library_count": sub_repo.count_user_library_members(id),
                "message": message,
            }
        )

    target = _safe_local_redirect(redirect_to, "/")
    separator = "&" if "?" in target else "?"
    return RedirectResponse(url=f"{target}{separator}success={quote(message)}", status_code=303)


@router.post("/subscriptions/{id}/owner")
async def update_subscription_owner(
    id: int,
    owner_user_id: str = Form(""),
    admin_user=Depends(require_admin),
):
    owner_user_id = owner_user_id.strip()
    new_owner_id = None
    if owner_user_id:
        try:
            new_owner_id = int(owner_user_id)
        except ValueError:
            return RedirectResponse(url=f"/subscriptions/{id}?error=Invalid+owner", status_code=303)
        if new_owner_id <= 0:
            return RedirectResponse(url=f"/subscriptions/{id}?error=Invalid+owner", status_code=303)

    updated = sub_repo.set_owner(id, new_owner_id)
    if not updated:
        return RedirectResponse(
            url=f"/subscriptions/{id}?error=Owner+or+podcast+not+found", status_code=303
        )

    message = "Podcast owner updated" if new_owner_id else "Podcast owner cleared"
    return RedirectResponse(url=f"/subscriptions/{id}?success={quote(message)}", status_code=303)


@router.post("/subscriptions/export-opml")
async def export_selected_podcasts(
    request: Request, subscription_ids: list[int] = Form(...), user=Depends(require_auth)
):
    from xml.etree import ElementTree as ET

    from app.web.podcast_import import require_import_origin

    require_import_origin(request)
    ids = list(dict.fromkeys(subscription_ids))
    if not ids or len(subscription_ids) > 1500 or len(ids) > 500:
        raise HTTPException(400, "Select between 1 and 500 podcasts to export.")
    subscriptions = [sub_repo.get_by_id(identifier) for identifier in ids]
    if any(sub is None or sub.deletion_status is not None for sub in subscriptions):
        raise HTTPException(404, "One or more selected podcasts are no longer available.")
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
            text=sub.title,
            title=sub.title,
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
    user,
    subscription_ids,
    *,
    pause_mode,
    content_mode,
    retention_mode,
    features_mode,
    instructions_mode,
    owner_mode,
    owner_user_id,
):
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
        if owner_id <= 0:
            raise HTTPException(status_code=400, detail="Select a valid owner")
    return ids, owner_id


def _apply_bulk_settings(ids, owner_mode, owner_id, assignments, values):
    placeholders = ",".join("?" for _ in ids)
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if owner_mode == "set":
            owner = conn.execute("SELECT id FROM users WHERE id = ?", (owner_id,)).fetchone()
            if not owner:
                conn.rollback()
                raise HTTPException(status_code=400, detail="Selected owner no longer exists")
        conn.execute(
            f"UPDATE subscriptions SET {', '.join(assignments)} WHERE id IN ({placeholders})",
            (*values, *ids),
        )
        if owner_mode == "set":
            conn.executemany(
                """
                INSERT OR IGNORE INTO user_subscriptions (user_id, subscription_id)
                VALUES (?, ?)
                """,
                [(owner_id, subscription_id) for subscription_id in ids],
            )
        conn.commit()


@router.post("/subscriptions/bulk-settings")
async def bulk_update_subscription_settings(
    background_tasks: BackgroundTasks,
    subscription_ids: list[int] = Form(...),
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
    user=Depends(require_auth),
):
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
        retention_limit < 0 or retention_days < 1 or manual_retention_days < 1
    ):
        raise HTTPException(
            status_code=400, detail="Retention values are outside the allowed range"
        )

    assignments = []
    values = []

    def set_value(column: str, value):
        assignments.append(f"{column} = ?")
        values.append(value)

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
    elif instructions_mode == "clear":
        set_value("inherit_custom_instructions", 0)
        set_value("custom_instructions", None)
    elif instructions_mode == "override":
        set_value("inherit_custom_instructions", 0)
        set_value("custom_instructions", custom_instructions)

    if owner_mode == "set":
        set_value("owner_user_id", owner_id)
    elif owner_mode == "clear":
        set_value("owner_user_id", None)

    if not assignments:
        return RedirectResponse(
            url="/?view=library&success=" + quote("No bulk changes selected"),
            status_code=303,
        )

    _apply_bulk_settings(ids, owner_mode, owner_id, assignments, values)

    async def post_bulk_update_tasks():
        await asyncio.to_thread(_reconcile_artwork_and_feeds, ids)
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
    subscription_ids: list[int] = Form(...),
    delete_confirmation: str = Form(""),
    admin_user=Depends(require_admin),
):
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

    async def finish_bulk_deletion():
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
    set_value,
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
