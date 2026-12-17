import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.config import is_default_session_secret
from app.core.config import settings as runtime_settings
from app.core.url_utils import validate_http_url
from app.infra.database import get_db_connection
from app.infra.repository import ApiTokenRepository
from app.web.auth import get_current_user, require_admin
from app.web.auth_utils import generate_secure_password, hash_password
from app.web.users import _active_users

logger = logging.getLogger(__name__)

from app.core.utils import get_global_settings
from app.web.views import (
    _safe_local_redirect,
    api_token_repo,
    get_csp_nonce,
    get_pending_requests_count,
    get_setup_status,
    templates,
)

router = APIRouter()


@router.get("/admin", response_class=RedirectResponse)
async def admin_root():
    return RedirectResponse(url="/admin/system")


@router.get("/settings", response_class=RedirectResponse)
async def view_settings_redirect():
    return RedirectResponse(url="/admin/system")


# --- Admin: System ---
@router.get("/admin/system", response_class=HTMLResponse)
async def admin_system(request: Request):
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
            "active_users": _active_users(),
            "new_api_token": new_api_token,
            "setup_status": get_setup_status(request, global_settings),
            "pending_requests_count": get_pending_requests_count(),
            "active_tab": "system",
        },
    )


@router.post("/admin/setup/admin-user")
async def create_setup_admin_user(
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    user=Depends(require_admin),
):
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

    with get_db_connection() as conn:
        existing_admin = conn.execute(
            "SELECT COUNT(*) AS count FROM users WHERE is_admin = 1"
        ).fetchone()["count"]
        if existing_admin:
            return RedirectResponse(
                url="/admin/system?error=Admin+user+already+exists", status_code=303
            )

        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, 1)",
            (username, hash_password(password)),
        )
        conn.execute("""
            UPDATE app_settings
            SET auth_enabled = 1,
                require_password_change = 0,
                initial_password = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        """)
        conn.commit()

    return RedirectResponse(url="/login?success=Admin+account+created", status_code=303)


def _ensure_admin(conn):
    # Check if ANY admin user exists (regardless of username)
    # This prevents re-creating 'admin' if the user renamed their account
    admin_exists = conn.execute(
        "SELECT COUNT(*) as count FROM users WHERE is_admin = 1"
    ).fetchone()["count"]

    if not admin_exists:
        # Create admin user with random password
        initial_password = generate_secure_password()
        password_hash = hash_password(initial_password)

        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            ("admin", password_hash, 1),
        )

        # Store initial password and set require_password_change
        conn.execute(
            "UPDATE app_settings SET initial_password = ?, require_password_change = 1 WHERE id = 1",
            (initial_password,),
        )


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
    except Exception as e:
        logger.error(f"Failed to regenerate feeds after URL change: {e}")


def _settings_error(redirect_to: str | None, message: str) -> RedirectResponse:
    url = _safe_local_redirect(redirect_to, "/admin/system")
    separator = "&" if "?" in url else "?"
    return RedirectResponse(
        url=f"{url}{separator}error={message}", status_code=status.HTTP_303_SEE_OTHER
    )


def _feed_credentials(current, username: str | None, password_hash: str | None, enabled: bool):
    if not current:
        return username, password_hash
    return username or current["feed_auth_username"], password_hash or (
        current["feed_auth_password"] if enabled else None
    )


_SYSTEM_UPDATE = """
    UPDATE app_settings SET concurrent_downloads = ?,
        download_max_redirects = COALESCE(?, download_max_redirects),
        retention_days = ?,
        check_interval_minutes = ?,
        whisper_cpu_threads = ?,
        ffmpeg_threads = ?,
        unload_whisper_after_job = ?, processing_paused = ?,
        ai_api_enabled = ?,
        ai_api_default_requests_per_minute = ?,
        ai_api_default_requests_per_day = ?,
        ai_api_unauth_requests_per_minute = ?,
        app_external_url = ?,
        auth_enabled = ?,
        ip_allowlist = ?,
        enable_feed_auth = ?,
        feed_auth_username = ?,
        feed_auth_password = COALESCE(?, feed_auth_password),
        public_subscribe_page_enabled = ?,
        whitelist_mode = ?,
        updated_at = CURRENT_TIMESTAMP
    WHERE id = 1
"""


@router.post("/admin/system/update")
async def update_system_settings(
    request: Request,
    download_max_redirects: Annotated[int | None, Form(ge=0, le=50)] = None,
    *,
    concurrent_downloads: int = Form(2),
    retention_days: int = Form(30),
    check_interval_minutes: int = Form(60),
    whisper_cpu_threads: int = Form(0),
    ffmpeg_threads: int = Form(0),
    unload_whisper_after_job: bool = Form(False),
    processing_paused: Annotated[bool | None, Form()] = None,
    ai_api_enabled: bool = Form(False),
    ai_api_default_requests_per_minute: int = Form(60),
    ai_api_default_requests_per_day: int = Form(1000),
    ai_api_unauth_requests_per_minute: int = Form(10),
    app_external_url: Annotated[str | None, Form()] = None,
    auth_enabled: bool = Form(False),
    ip_allowlist: str = Form(None),
    enable_feed_auth: bool = Form(False),
    feed_auth_username: str = Form(None),
    feed_auth_password: str = Form(None),
    public_subscribe_page_enabled: bool = Form(False),
    section: Annotated[str | None, Form()] = None,
    redirect_to: str = Form(None),
    admin_user=Depends(require_admin),
):
    current = get_global_settings()
    if processing_paused is None or section not in {None, "system"}:
        processing_paused = bool(current.get("processing_paused"))
    if section not in {None, "system", "access", "api"}:
        raise HTTPException(422, "Unknown settings section")
    if section is not None and section != "system":
        concurrent_downloads = current.get("concurrent_downloads")
        retention_days = current.get("retention_days")
        check_interval_minutes = current.get("check_interval_minutes")
        whisper_cpu_threads = current.get("whisper_cpu_threads")
        ffmpeg_threads = current.get("ffmpeg_threads")
        unload_whisper_after_job = current.get("unload_whisper_after_job")
        app_external_url = current.get("app_external_url")
    if runtime_settings.CLOUD_AUDIO:
        concurrent_downloads = current.get("concurrent_downloads")
        whisper_cpu_threads = current.get("whisper_cpu_threads")
        ffmpeg_threads = current.get("ffmpeg_threads")
        unload_whisper_after_job = current.get("unload_whisper_after_job")
    if section is not None and section != "access":
        auth_enabled = current.get("auth_enabled")
        ip_allowlist = current.get("ip_allowlist")
        enable_feed_auth = current.get("enable_feed_auth")
        feed_auth_username = current.get("feed_auth_username")
        public_subscribe_page_enabled = current.get("public_subscribe_page_enabled")
    if section is not None and section != "api":
        ai_api_enabled = current.get("ai_api_enabled")
        ai_api_default_requests_per_minute = current.get("ai_api_default_requests_per_minute")
        ai_api_default_requests_per_day = current.get("ai_api_default_requests_per_day")
        ai_api_unauth_requests_per_minute = current.get("ai_api_unauth_requests_per_minute")
    if app_external_url:
        validate_http_url(app_external_url, allow_private=True)
    from app.infra.database import get_db_connection

    if (auth_enabled or enable_feed_auth) and is_default_session_secret():
        return _settings_error(
            redirect_to, "Set+SESSION_SECRET_KEY+before+enabling+dashboard+or+feed+authentication"
        )

    # Standalone feed password is retained for Basic Auth compatibility.
    # Generated podcast links now prefer feed tokens instead.
    hashed_feed_password = hash_password(feed_auth_password) if feed_auth_password else None

    with get_db_connection() as conn:
        # Get current settings
        current_settings = conn.execute(
            "SELECT auth_enabled, feed_auth_username, feed_auth_password, whitelist_mode FROM app_settings WHERE id = 1"
        ).fetchone()

        effective_feed_username, hashed_feed_password = _feed_credentials(
            current_settings, feed_auth_username, hashed_feed_password, enable_feed_auth
        )
        if (
            enable_feed_auth
            and not auth_enabled
            and not (effective_feed_username and hashed_feed_password)
        ):
            return _settings_error(
                redirect_to, "Standalone+feed+authentication+requires+a+username+and+password"
            )
        # Check if auth is being enabled for the first time
        if auth_enabled and (not current_settings or not current_settings["auth_enabled"]):
            _ensure_admin(conn)
        # Check if app_external_url is changing
        old_url = conn.execute("SELECT app_external_url FROM app_settings WHERE id = 1").fetchone()
        url_changed = old_url and old_url["app_external_url"] != app_external_url

        next_whitelist_mode = 0

        # Update settings
        whisper_cpu_threads = max(0, min(64, whisper_cpu_threads or 0))
        ffmpeg_threads = max(0, min(64, ffmpeg_threads or 0))
        ai_api_default_requests_per_minute = max(
            1, min(10000, ai_api_default_requests_per_minute or 60)
        )
        ai_api_default_requests_per_day = max(
            1, min(1000000, ai_api_default_requests_per_day or 1000)
        )
        ai_api_unauth_requests_per_minute = max(
            1, min(1000, ai_api_unauth_requests_per_minute or 10)
        )

        conn.execute(
            _SYSTEM_UPDATE,
            (
                concurrent_downloads,
                download_max_redirects,
                retention_days,
                check_interval_minutes,
                whisper_cpu_threads,
                ffmpeg_threads,
                1 if unload_whisper_after_job else 0,
                int(processing_paused),
                1 if ai_api_enabled else 0,
                ai_api_default_requests_per_minute,
                ai_api_default_requests_per_day,
                ai_api_unauth_requests_per_minute,
                app_external_url,
                1 if auth_enabled else 0,
                ip_allowlist,
                1 if enable_feed_auth else 0,
                effective_feed_username
                if enable_feed_auth
                else (feed_auth_username if feed_auth_username else None),
                hashed_feed_password if hashed_feed_password else None,
                1 if public_subscribe_page_enabled else 0,
                next_whitelist_mode,
            ),
        )
        conn.commit()
    if url_changed:
        await asyncio.to_thread(_regenerate_feeds, app_external_url)
    url = _safe_local_redirect(redirect_to, "/admin/system?success=System+settings+updated")
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)


@router.post("/admin/api-tokens")
async def create_api_token(
    request: Request,
    name: str = Form(...),
    *,
    user_id: int = Form(...),
    scopes: list[str] = Form(["read"]),
    requests_per_minute: int = Form(None),
    requests_per_day: int = Form(None),
    admin_user=Depends(require_admin),
):
    with get_db_connection() as conn:
        token_user = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not token_user:
            return RedirectResponse(
                url="/admin/users?error=Select+a+valid+user+for+the+API+token", status_code=303
            )

    allowed_scopes = ApiTokenRepository.VALID_SCOPES
    selected_scopes = [scope for scope in scopes if scope in allowed_scopes]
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
async def revoke_api_token(token_id: int, admin_user=Depends(require_admin)):
    revoked = api_token_repo.revoke_by_id(token_id)
    if not revoked:
        return RedirectResponse(url="/admin/users?error=API+token+not+found", status_code=303)
    return RedirectResponse(url="/admin/users?success=API+token+revoked", status_code=303)
