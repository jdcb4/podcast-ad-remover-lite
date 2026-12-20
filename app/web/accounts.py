import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.core.models import User
from app.core.notifications import (
    EVENT_ACCESS_REQUEST,
    send_notification,
)
from app.core.utils import get_global_settings
from app.infra import accounts
from app.infra.settings_store import set_requests_enabled
from app.web.auth import SESSION_USER_KEY, log_login_attempt, require_admin, require_auth
from app.web.auth_utils import get_client_ip, hash_password, verify_password
from app.web.rate_limiter import check_rate_limit, login_rate_limiter
from app.web.subscription_links import SubscriptionLinks
from app.web.views import build_rss_links, get_csp_nonce, real_user_id, templates

logger = logging.getLogger(__name__)


router = APIRouter()


@router.get("/account/feed", response_model=None)
async def account_feed(
    request: Request, user: Annotated[User, Depends(require_auth)], view: str = "mine"
) -> SubscriptionLinks:
    if view not in {"mine", "library"}:
        raise HTTPException(422, "Unknown collection")
    user_id = real_user_id(user)
    path = (
        f"/feed/users/{user_id}/unified.xml" if view == "mine" and user_id else "/feed/unified.xml"
    )
    return build_rss_links(request, path, get_global_settings(), user)


# --- Authentication Routes ---
@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    """Display login page or first-time setup."""
    settings, first_launch = accounts.login_settings()
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "first_launch": first_launch,
            "allow_access_requests": bool(settings.allow_access_requests),
            "initial_password": settings.initial_password,
            "auth_enabled": bool(settings.auth_enabled),
            "public_subscribe_page_enabled": bool(settings.public_subscribe_page_enabled),
        },
    )


@router.post("/login")
async def login(
    request: Request, username: Annotated[str, Form()], password: Annotated[str, Form()]
) -> Response:
    """Handle login submission with rate limiting protection."""
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    settings, _ = accounts.login_settings()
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
                "allow_access_requests": bool(settings.allow_access_requests),
                "auth_enabled": True,
                "rate_limited": True,
                "public_subscribe_page_enabled": bool(settings.public_subscribe_page_enabled),
            },
            status_code=e.status_code,
        )

    account = accounts.credentials(username)
    if (
        not account
        or not verify_password(password, account.password_hash)
        or not accounts.record_login(account)
    ):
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
                "allow_access_requests": bool(settings.allow_access_requests),
                "auth_enabled": True,
                "rate_limited": is_locked,
                "public_subscribe_page_enabled": bool(settings.public_subscribe_page_enabled),
            },
        )

    # Successful login - clear rate limiting for this IP
    login_rate_limiter.record_successful_login(client_ip)
    log_login_attempt(username, client_ip, True, user_agent)

    # Set session
    request.session.pop("user_pass", None)
    request.session[SESSION_USER_KEY] = account.id

    return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)


@router.get("/logout")
async def logout(request: Request) -> RedirectResponse:
    """Handle logout."""
    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@router.get("/change-password", response_class=HTMLResponse)
async def change_password_page(
    request: Request, user: Annotated[User, Depends(require_auth)]
) -> HTMLResponse:
    """Display password change page."""
    settings, _ = accounts.login_settings()
    return templates.TemplateResponse(
        request=request,
        name="change_password.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "user": user,
            "required": bool(settings.require_password_change),
        },
    )


@router.post("/change-password")
async def change_password(
    request: Request,
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    user: Annotated[User, Depends(require_auth)],
) -> Response:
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

    if (
        not user.id
        or not verify_password(current_password, user.password_hash)
        or not accounts.replace_password(user.id, user.password_hash, hash_password(new_password))
    ):
        return templates.TemplateResponse(
            request=request,
            name="change_password.html",
            context={
                "csp_nonce": get_csp_nonce(request),
                "user": user,
                "error": "Current password is incorrect",
            },
        )

    request.session.pop("user_pass", None)

    return RedirectResponse(
        url="/admin/system?password_changed=1", status_code=status.HTTP_302_FOUND
    )


@router.post("/admin/access-requests/policy", dependencies=[Depends(require_admin)])
async def request_policy(enabled: Annotated[bool, Form()] = False) -> RedirectResponse:
    set_requests_enabled(enabled)
    return RedirectResponse("/admin/users#access-requests", status_code=303)


def _require_open_requests() -> None:
    if not get_global_settings()["allow_access_requests"]:
        raise HTTPException(404, "Access requests are closed")


@router.get("/request-access", response_class=HTMLResponse)
async def request_access_page(request: Request) -> HTMLResponse:
    _require_open_requests()
    return templates.TemplateResponse(
        request=request, name="request_access.html", context={"csp_nonce": get_csp_nonce(request)}
    )


@router.post("/submit-access-request")
async def submit_access_request(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    email: Annotated[str | None, Form()] = None,
    reason: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    _require_open_requests()
    client_ip = get_client_ip(request)
    username = username.strip()

    def render_error(message: str) -> HTMLResponse:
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

    result = accounts.request_access(
        username=username,
        email=email,
        reason=reason,
        password_hash=hash_password(password),
        ip_address=client_ip,
    )
    if result == "closed":
        raise HTTPException(404, "Access requests are closed")
    if result == "existing":
        return render_error("Username already exists.")
    if result == "pending":
        return render_error("There is already a pending request for that username.")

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
