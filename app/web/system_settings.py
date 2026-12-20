import asyncio
import logging
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.config import is_default_session_secret
from app.core.config import settings as runtime_settings
from app.core.url_utils import validate_http_url
from app.core.utils import get_global_settings
from app.infra import admin_settings
from app.infra.accounts import create_initial_admin, user_exists
from app.infra.repository import ApiTokenRepository
from app.web.auth import get_current_user, require_admin
from app.web.auth_utils import generate_secure_password, hash_password
from app.web.users import active_users
from app.web.views import (
    api_token_repo,
    get_csp_nonce,
    get_pending_requests_count,
    get_setup_status,
    safe_local_redirect,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/admin", response_class=RedirectResponse)
async def admin_root() -> RedirectResponse:
    return RedirectResponse(url="/admin/system")


@router.get("/settings", response_class=RedirectResponse)
async def view_settings_redirect() -> RedirectResponse:
    return RedirectResponse(url="/admin/system")


# --- Admin: System ---
@router.get("/admin/system", response_class=HTMLResponse)
async def admin_system(request: Request) -> HTMLResponse:
    user = get_current_user(request)
    global_settings = get_global_settings()
    new_api_token = request.session.pop("new_api_token", None)
    return templates.TemplateResponse(
        request=request,
        name="admin/system.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "settings": global_settings,
            "active_api_tokens": api_token_repo.list_active(),
            "active_users": active_users(),
            "new_api_token": new_api_token,
            "setup_status": get_setup_status(request, global_settings),
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": "system",
        },
    )


@router.post("/admin/setup/admin-user")
async def create_setup_admin_user(
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
) -> RedirectResponse:
    if is_default_session_secret():
        return RedirectResponse(
            url="/admin/system?error=Set+SESSION_SECRET_KEY+before+enabling+login",
            status_code=303,
        )

    if password != confirm_password:
        return RedirectResponse(url="/admin/system?error=Passwords+do+not+match", status_code=303)
    if len(password) < 8:
        return RedirectResponse(
            url="/admin/system?error=Password+must+be+at+least+8+characters", status_code=303
        )

    if not create_initial_admin(username, hash_password(password)):
        return RedirectResponse(
            url="/admin/system?error=Admin+or+username+already+exists", status_code=303
        )

    return RedirectResponse(url="/login?success=Admin+account+created", status_code=303)


def _initial_credentials() -> tuple[str, str]:
    password = generate_secure_password()
    return password, hash_password(password)


def _regenerate_feeds(app_external_url: str | None) -> None:
    try:
        from app.core.rss_gen import RSSGenerator

        logger.info(f"Public URL changed to '{app_external_url}', regenerating all RSS feeds...")
        rss_gen = RSSGenerator()

        # Get all subscriptions
        from app.infra.repository import SubscriptionRepository

        sub_repo = SubscriptionRepository()
        subs = sub_repo.get_all()

        for sub in subs:
            rss_gen.generate_feed(sub.id)
        rss_gen.generate_unified_feed()

        logger.info(f"Successfully regenerated {len(subs) + 1} feeds with new URL.")
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as e:
        logger.error("Failed to regenerate feeds after URL change (%s)", type(e).__name__)


def _settings_error(redirect_to: str | None, message: str) -> RedirectResponse:
    url = safe_local_redirect(redirect_to, "/admin/system")
    separator = "&" if "?" in url else "?"
    return RedirectResponse(
        url=f"{url}{separator}error={message}", status_code=status.HTTP_303_SEE_OTHER
    )


def _bounded(value: int | None, maximum: int, default: int) -> int:
    """Thread counts accept zero (automatic). Request quotas require at least one."""
    return max(0 if default == 0 else 1, min(maximum, value or default))


@router.post("/admin/system/update")
async def update_system_settings(
    download_max_redirects: Annotated[int | None, Form(ge=0, le=50)] = None,
    *,
    concurrent_downloads: Annotated[int, Form(ge=1, le=10)] = 2,
    retention_days: Annotated[int, Form(ge=0)] = 30,
    check_interval_minutes: Annotated[int, Form(ge=1)] = 60,
    whisper_cpu_threads: Annotated[int, Form()] = 0,
    ffmpeg_threads: Annotated[int, Form()] = 0,
    unload_whisper_after_job: Annotated[bool, Form()] = False,
    processing_paused: Annotated[bool | None, Form()] = None,
    ai_api_enabled: Annotated[bool, Form()] = False,
    ai_api_default_requests_per_minute: Annotated[int, Form()] = 60,
    ai_api_default_requests_per_day: Annotated[int, Form()] = 1000,
    ai_api_unauth_requests_per_minute: Annotated[int, Form()] = 10,
    app_external_url: Annotated[str | None, Form()] = None,
    auth_enabled: Annotated[bool, Form()] = False,
    ip_allowlist: Annotated[str | None, Form()] = None,
    enable_feed_auth: Annotated[bool, Form()] = False,
    feed_auth_username: Annotated[str | None, Form()] = None,
    feed_auth_password: Annotated[str | None, Form()] = None,
    public_subscribe_page_enabled: Annotated[bool, Form()] = False,
    section: Annotated[str | None, Form()] = None,
    redirect_to: Annotated[str | None, Form()] = None,
) -> RedirectResponse:
    if section not in {None, "system", "access", "api"}:
        raise HTTPException(422, "Unknown settings section")
    updates: dict[str, object] = {"whitelist_mode": False}
    if section in {None, "system"}:
        if app_external_url:
            validate_http_url(app_external_url, allow_private=True)
        updates.update(
            app_external_url=app_external_url,
            retention_days=retention_days,
            check_interval_minutes=check_interval_minutes,
        )
        if processing_paused is not None:
            updates["processing_paused"] = processing_paused
        if download_max_redirects is not None:
            updates["download_max_redirects"] = download_max_redirects
        if not runtime_settings.CLOUD_AUDIO:
            updates.update(
                concurrent_downloads=concurrent_downloads,
                whisper_cpu_threads=_bounded(whisper_cpu_threads, 64, 0),
                ffmpeg_threads=_bounded(ffmpeg_threads, 64, 0),
                unload_whisper_after_job=unload_whisper_after_job,
            )
    if section in {None, "access"}:
        if (auth_enabled or enable_feed_auth) and is_default_session_secret():
            return _settings_error(
                redirect_to,
                "Set+SESSION_SECRET_KEY+before+enabling+dashboard+or+feed+authentication",
            )
        updates.update(
            auth_enabled=auth_enabled,
            enable_feed_auth=enable_feed_auth,
            feed_auth_username=feed_auth_username or None,
            ip_allowlist=ip_allowlist,
            public_subscribe_page_enabled=public_subscribe_page_enabled,
        )
        if feed_auth_password:
            updates["feed_auth_password"] = hash_password(feed_auth_password)
    if section in {None, "api"}:
        updates.update(
            ai_api_enabled=ai_api_enabled,
            ai_api_default_requests_per_minute=_bounded(
                ai_api_default_requests_per_minute, 10000, 60
            ),
            ai_api_default_requests_per_day=_bounded(
                ai_api_default_requests_per_day, 1000000, 1000
            ),
            ai_api_unauth_requests_per_minute=_bounded(ai_api_unauth_requests_per_minute, 1000, 10),
        )
    result = admin_settings.save_system(
        admin_settings.System.model_validate(updates), _initial_credentials
    )
    if result == "incomplete":
        return _settings_error(
            redirect_to, "Standalone+feed+authentication+requires+a+username+and+password"
        )
    if result == "url_changed":
        await asyncio.to_thread(_regenerate_feeds, app_external_url)
    url = safe_local_redirect(redirect_to, "/admin/system?success=System+settings+updated")
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)


@router.post("/admin/api-tokens")
async def create_api_token(
    request: Request,
    name: Annotated[str, Form()],
    *,
    user_id: Annotated[int, Form()],
    scopes: Annotated[list[str] | None, Form()] = None,
    requests_per_minute: Annotated[int | None, Form()] = None,
    requests_per_day: Annotated[int | None, Form()] = None,
) -> RedirectResponse:
    if not user_exists(user_id):
        return RedirectResponse(
            url="/admin/users?error=Select+a+valid+user+for+the+API+token", status_code=303
        )

    allowed_scopes = ApiTokenRepository.VALID_SCOPES
    selected_scopes = [scope for scope in scopes or () if scope in allowed_scopes]
    if not selected_scopes:
        selected_scopes = ["read"]

    token = api_token_repo.create(
        name=name,
        scopes=selected_scopes,
        user_id=user_id,
        requests_per_minute=requests_per_minute,
        requests_per_day=requests_per_day,
    )
    request.session["new_api_token"] = token
    return RedirectResponse(url="/admin/users?success=API+token+created", status_code=303)


@router.post("/admin/api-tokens/{token_id}/revoke")
async def revoke_api_token(token_id: int) -> RedirectResponse:
    revoked = api_token_repo.revoke_by_id(token_id)
    if not revoked:
        return RedirectResponse(url="/admin/users?error=API+token+not+found", status_code=303)
    return RedirectResponse(url="/admin/users?success=API+token+revoked", status_code=303)
