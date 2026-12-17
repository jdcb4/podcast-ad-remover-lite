import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.notifications import (
    EVENT_ACCESS_REQUEST,
    send_notification,
)
from app.core.time_utils import now_utc
from app.infra.database import get_db_connection
from app.web.auth import SESSION_USER_KEY, log_login_attempt, require_auth
from app.web.auth_utils import get_client_ip, hash_password, verify_password
from app.web.rate_limiter import check_rate_limit, login_rate_limiter

logger = logging.getLogger(__name__)

from app.core.utils import get_global_settings
from app.web.views import _build_rss_links, _real_user_id, get_csp_nonce, templates

router = APIRouter()


@router.get("/account/feed")
async def account_feed(request: Request, view: str = "mine", user=Depends(require_auth)):
    if view not in {"mine", "library"}:
        raise HTTPException(422, "Unknown collection")
    user_id = _real_user_id(user)
    path = (
        f"/feed/users/{user_id}/unified.xml" if view == "mine" and user_id else "/feed/unified.xml"
    )
    return _build_rss_links(request, path, get_global_settings(), user)


# --- Authentication Routes ---
@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Display login page or first-time setup."""
    with get_db_connection() as conn:
        settings = conn.execute(
            "SELECT auth_enabled, initial_password, public_subscribe_page_enabled FROM app_settings WHERE id = 1"
        ).fetchone()
        user_count = conn.execute("SELECT COUNT(*) as count FROM users").fetchone()["count"]

    # Check if this is first launch
    first_launch = user_count == 0

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "first_launch": first_launch,
            "initial_password": settings["initial_password"] if settings else None,
            "auth_enabled": settings["auth_enabled"] if settings else False,
            "public_subscribe_page_enabled": settings["public_subscribe_page_enabled"]
            if settings
            else True,
        },
    )


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    """Handle login submission with rate limiting protection."""
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    public_subscribe_page_enabled = True
    with get_db_connection() as conn:
        settings_row = conn.execute(
            "SELECT public_subscribe_page_enabled FROM app_settings WHERE id = 1"
        ).fetchone()
        if settings_row:
            public_subscribe_page_enabled = bool(settings_row["public_subscribe_page_enabled"])

    # Check rate limit before processing login
    try:
        check_rate_limit(client_ip)
    except HTTPException as e:
        # Return user-friendly error page instead of raw exception
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "error": e.detail,
                "first_launch": False,
                "auth_enabled": True,
                "rate_limited": True,
                "public_subscribe_page_enabled": public_subscribe_page_enabled,
            },
            status_code=e.status_code,
        )

    with get_db_connection() as conn:
        user_row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

    if not user_row or not verify_password(password, user_row["password_hash"]):
        # Record failed attempt and check if now locked
        is_locked = login_rate_limiter.record_failed_attempt(client_ip)
        log_login_attempt(username, client_ip, False, user_agent)

        error_msg = "Invalid username or password"
        if is_locked:
            error_msg = f"Too many failed login attempts. Your IP has been locked for {login_rate_limiter.lockout_seconds // 60} minutes."

        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "error": error_msg,
                "first_launch": False,
                "auth_enabled": True,
                "rate_limited": is_locked,
                "public_subscribe_page_enabled": public_subscribe_page_enabled,
            },
        )

    # Successful login - clear rate limiting for this IP
    login_rate_limiter.record_successful_login(client_ip)
    log_login_attempt(username, client_ip, True, user_agent)

    # Update last login
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE users SET last_login = ?, last_login_is_utc = 1 WHERE id = ?",
            (now_utc(), user_row["id"]),
        )
        conn.commit()

    # Set session
    request.session.pop("user_pass", None)
    request.session[SESSION_USER_KEY] = user_row["id"]

    return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)


@router.get("/logout")
async def logout(request: Request):
    """Handle logout."""
    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@router.get("/change-password", response_class=HTMLResponse)
async def change_password_page(request: Request, user: dict = Depends(require_auth)):
    """Display password change page."""
    with get_db_connection() as conn:
        settings = conn.execute(
            "SELECT require_password_change FROM app_settings WHERE id = 1"
        ).fetchone()

    return templates.TemplateResponse(
        request=request,
        name="change_password.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "required": settings["require_password_change"] if settings else False,
        },
    )


@router.post("/change-password")
async def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    user: dict = Depends(require_auth),
):
    """Handle password change submission."""
    if new_password != confirm_password:
        return templates.TemplateResponse(
            request=request,
            name="change_password.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "user": user,
                "error": "Passwords do not match",
            },
        )

    # Verify current password
    with get_db_connection() as conn:
        user_row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user.id,)
        ).fetchone()

    if not verify_password(current_password, user_row["password_hash"]):
        return templates.TemplateResponse(
            request=request,
            name="change_password.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "user": user,
                "error": "Current password is incorrect",
            },
        )

    # Update password
    new_hash = hash_password(new_password)
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user.id))
        conn.execute(
            "UPDATE app_settings SET require_password_change = 0, initial_password = NULL WHERE id = 1"
        )
        conn.commit()

    request.session.pop("user_pass", None)

    return RedirectResponse(
        url="/admin/system?password_changed=1", status_code=status.HTTP_302_FOUND
    )


@router.get("/request-access", response_class=HTMLResponse)
async def request_access_page(request: Request):
    """Display access request form."""
    return templates.TemplateResponse(
        request=request, name="request_access.html", context={"csp_nonce": get_csp_nonce(request)}
    )


@router.post("/submit-access-request")
async def submit_access_request(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    email: str = Form(None),
    reason: str = Form(None),
):
    """Handle access request submission."""
    client_ip = get_client_ip(request)
    username = username.strip()

    def render_error(message: str):
        return templates.TemplateResponse(
            request=request,
            name="request_access.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "error": message,
                "username": username,
                "email": email,
                "reason": reason,
            },
            status_code=400,
        )

    if len(username) < 3:
        return render_error("Username must be at least 3 characters.")
    if password != confirm_password:
        return render_error("Passwords do not match.")
    if len(password) < 8:
        return render_error("Password must be at least 8 characters.")

    with get_db_connection() as conn:
        existing_user = conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing_user:
            return render_error("Username already exists.")

        existing_request = conn.execute(
            "SELECT id FROM access_requests WHERE username = ? AND status = 'pending'",
            (username,),
        ).fetchone()
        if existing_request:
            return render_error("There is already a pending request for that username.")

        conn.execute(
            "INSERT INTO access_requests (username, email, reason, password_hash, ip_address) VALUES (?, ?, ?, ?, ?)",
            (username, email, reason, hash_password(password), client_ip),
        )
        conn.commit()

    send_notification(
        EVENT_ACCESS_REQUEST,
        "Podcast Ad Remover access request",
        f"{username} requested dashboard access.",
        severity="info",
    )

    return templates.TemplateResponse(
        request=request,
        name="request_access.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "success": "Your access request has been submitted. You can use your chosen password after an administrator approves the request.",
        },
    )
