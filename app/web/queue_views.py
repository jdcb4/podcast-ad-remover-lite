import asyncio
import logging
import os
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from app.api.v2.schemas import MemoryStats, QueueStatus, StorageStats
from app.core.models import User
from app.core.processor import Processor
from app.core.queue_status import ActiveEntry, RecentEntry, get_queue_payload
from app.core.system_status import get_operation_status
from app.core.utils import get_global_settings
from app.web.auth import get_current_user, require_admin, require_auth
from app.web.permissions import require_episode_management
from app.web.subscription_links import build_subscribe_instruction_context
from app.web.views import (
    ep_repo,
    feed_token_repo,
    get_csp_nonce,
    get_pending_requests_count,
    safe_local_redirect,
    sub_repo,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


@router.get("/admin/prompts", response_class=HTMLResponse)
async def admin_prompts(request: Request) -> HTMLResponse:
    from app.core import timeline

    current = get_global_settings()

    user = get_current_user(request)

    return templates.TemplateResponse(
        request=request,
        name="admin/prompts.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "settings": current,
            "timeline_definitions": timeline.definitions(current),
            "timeline_defaults": timeline.DEFINITIONS,
            "timeline_labels": timeline.LABEL_NAMES,
            "timeline_prompt_template": timeline.PROMPT,
            "timeline_summary_default": timeline.SUMMARY_DEFAULT,
            "preview_subscriptions": sub_repo.get_all(),
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": "prompts",
        },
    )


# --- Admin: Queue ---
@router.get("/admin/queue", response_class=HTMLResponse)
async def admin_queue(request: Request) -> HTMLResponse:
    user = get_current_user(request)
    queue = ep_repo.get_queue()
    recently_processed = ep_repo.get_recently_processed(days=3)
    operation_status = await asyncio.to_thread(get_operation_status)
    return templates.TemplateResponse(
        request=request,
        name="admin/queue.html",
        context={
            "user": user,
            "queue": queue,
            "recently_processed": recently_processed,
            "operation_status": operation_status,
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": "queue",
            "csp_nonce": get_csp_nonce(request),
        },
    )


class StorageItem(BaseModel):
    key: str
    label: str
    bytes: int
    display: str


class DashboardStorage(StorageStats):
    total_display: str
    used_display: str
    free_display: str
    breakdown: list[StorageItem]


class DashboardStatus(QueueStatus):
    disk: DashboardStorage
    memory: MemoryStats | None
    load_average: dict[str, float] | None
    provider_usage: dict[str, int]


class WebQueue(BaseModel):
    queue: list[ActiveEntry]
    recently_processed: list[RecentEntry]
    operation_status: DashboardStatus


@router.get("/api/queue/status", response_model=WebQueue)
async def api_queue_status(_user: Annotated[User, Depends(require_auth)]) -> dict[str, Any]:
    # Keep display values used by the queue page, without copying private job data.
    return WebQueue.model_validate(await asyncio.to_thread(get_queue_payload)).model_dump()


@router.post("/admin/feed-token/regenerate")
async def regenerate_feed_token(
    request: Request, user: Annotated[User, Depends(require_admin)]
) -> RedirectResponse:
    current_token = request.session.get("feed_token")
    if current_token:
        feed_token_repo.revoke(current_token)
    new_token = feed_token_repo.create(
        user_id=user.id if user and user.id and user.id > 0 else None,
        name="Generated subscription links",
    )
    request.session["feed_token"] = new_token
    return RedirectResponse(url="/admin/users?success=Feed+token+regenerated", status_code=303)


@router.post("/admin/feed-token/{token_id}/revoke")
async def revoke_feed_token(
    token_id: int, _admin_user: Annotated[User, Depends(require_admin)]
) -> RedirectResponse:
    revoked = feed_token_repo.revoke_by_id(token_id)
    if not revoked:
        return RedirectResponse(url="/admin/users?error=Feed+token+not+found", status_code=303)
    return RedirectResponse(url="/admin/users?success=Feed+token+revoked", status_code=303)


@router.post("/admin/queue/cancel/{episode_id}")
async def cancel_episode(
    episode_id: int, _admin_user: Annotated[User, Depends(require_admin)]
) -> RedirectResponse:
    from app.infra.repository import JobRepository

    JobRepository().cancel_active_for_episode(episode_id)
    ep_repo.reset_status(episode_id)
    return RedirectResponse(url="/admin/queue?success=Queued+job+cancelled", status_code=303)


@router.post("/admin/queue/retry/{episode_id}")
async def retry_episode(
    episode_id: int, _admin_user: Annotated[User, Depends(require_admin)]
) -> RedirectResponse:
    # Check if already processing?
    status = ep_repo.get_status(episode_id)
    if status == "processing":
        return RedirectResponse(url="/admin/queue", status_code=303)

    # Force to pending (Background processor will pick it up)
    proc = Processor()
    await proc.version_episode(episode_id)
    ep_repo.update_status(episode_id, "pending")
    await proc.process_queue()
    return RedirectResponse(url="/admin/queue", status_code=303)


@router.post("/api/episodes/{episode_id}/reprocess")
async def api_reprocess_episode(
    episode_id: int,
    skip_transcription: bool = False,
    *,
    user: Annotated[User, Depends(require_auth)],
) -> dict[str, str]:
    require_episode_management(user, episode_id)
    import json

    logger.info(f"Reprocess request for {episode_id} with skip_transcription={skip_transcription}")

    # API version of retry - force status to pending
    current_status = ep_repo.get_status(episode_id)
    if current_status == "processing":
        raise HTTPException(409, "Episode is already processing")

    # Set processing flags (like subscriptions.py does)
    flags = {"skip_transcription": skip_transcription}
    flags_json = json.dumps(flags)

    # Reset status with flags so processor respects skip_transcription
    proc = Processor()
    await proc.version_episode(episode_id)
    ep_repo.reset_status(episode_id, processing_flags=flags_json)
    ep_repo.update_status(episode_id, "pending")
    await proc.process_queue()
    return {"status": "ok"}


@router.post("/api/episodes/{episode_id}/ignore")
async def api_ignore_episode(
    episode_id: int, user: Annotated[User, Depends(require_auth)]
) -> dict[str, str]:
    require_episode_management(user, episode_id)
    # API version of cancel/delete - soft delete
    proc = Processor()
    await proc.delete_episode(episode_id)
    return {"status": "ok"}


@router.post("/episodes/{episode_id}/download")
async def manual_download_episode(
    episode_id: int, request: Request, user: Annotated[User, Depends(require_auth)]
) -> Response:
    require_episode_management(user, episode_id)
    if not ep_repo.queue_manual(episode_id):
        raise HTTPException(
            409, "This episode cannot be queued while unavailable or already processing"
        )

    from app.core.processor import Processor

    proc = Processor()
    await proc.process_queue()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"status": "queued"})
    return RedirectResponse(
        url=safe_local_redirect(request.headers.get("referer"), "/"), status_code=303
    )


# --- Admin: Logs ---
@router.get("/admin/logs", response_class=HTMLResponse)
def admin_logs(request: Request, lines: int = 1000, level: str = "ALL") -> HTMLResponse:
    from app.core.config import settings

    log_path = os.path.join(settings.DATA_DIR, "app.log")
    logs = ""

    if os.path.exists(log_path):
        try:
            # Read relevant lines
            # For simplicity, read last N bytes then filter lines
            # Reading 1MB roughly
            with open(log_path, encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 1024 * 1024))  # 1MB
                raw_logs = f.read()

            log_lines = raw_logs.splitlines()

            # Simple Filter
            filtered: list[str] = []
            for line in log_lines:
                if level != "ALL" and level not in line:
                    continue
                filtered.append(line)

            # Take last N
            logs = "\n".join(filtered[-lines:])

        except OSError:
            logs = "Could not read the log file."
    else:
        logs = "Log file not found."

    user = get_current_user(request)

    return templates.TemplateResponse(
        request=request,
        name="admin/logs.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "logs": logs,
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": "logs",
            "current_lines": lines,
            "current_level": level,
        },
    )


# --- Admin: Access ---


@router.get("/subscribe/apple", response_class=HTMLResponse)
async def apple_subscribe_page(request: Request, url: str) -> HTMLResponse:
    """Render the Apple Podcasts subscription instruction page."""
    context = build_subscribe_instruction_context("apple", url)
    return templates.TemplateResponse(
        request=request,
        name="subscribe_instructions.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "client": context,
        },
    )


@router.get("/subscribe/{client_key}", response_class=HTMLResponse)
async def subscribe_instruction_page(request: Request, client_key: str, url: str) -> HTMLResponse:
    context = build_subscribe_instruction_context(client_key, url)
    if not context:
        raise HTTPException(status_code=404, detail="Subscription client not found")
    return templates.TemplateResponse(
        request=request,
        name="subscribe_instructions.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "client": context,
        },
    )
