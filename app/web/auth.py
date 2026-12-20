import asyncio
import logging

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.api.v2.errors import api_error
from app.core.models import User
from app.core.network_policy import private_access
from app.core.time_utils import now_utc
from app.infra import accounts
from app.infra.settings_store import SettingsUnavailable, load_settings
from app.web.auth_utils import get_client_ip, is_ip_allowed, is_same_origin_request

logger = logging.getLogger(__name__)

# Session key
SESSION_USER_KEY = "user_id"


def get_current_user(request: Request) -> User | None:
    """Get the currently logged-in user from session."""
    if not load_settings()["auth_enabled"]:
        return User(
            id=0,
            username="admin",
            password_hash="",
            is_admin=True,
            created_at=now_utc(),
            last_login=now_utc(),
            last_login_is_utc=True,
        )

    user_id = request.session.get(SESSION_USER_KEY)
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id < 1:
        return None
    return accounts.session_user(user_id)


def require_auth(request: Request) -> User:
    """Dependency that requires authentication."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return user


def require_admin(request: Request) -> User:
    """Dependency that requires admin privileges."""
    user = require_auth(request)
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required"
        )
    return user


async def auth_middleware(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """
    Middleware to handle authentication and IP allowlisting.
    """
    path = request.url.path

    try:
        settings = await asyncio.to_thread(load_settings)
    except SettingsUnavailable:
        return (
            api_error(503)
            if path.startswith("/api/v2/")
            else JSONResponse(
                status_code=503, content={"detail": "Application settings unavailable"}
            )
        )

    # 1. GLOBAL IP CHECK (High Priority)
    # If an allowlist is set, it applies to EVERYTHING (Admin, Feeds, Audio, Dashboard)
    if settings["ip_allowlist"]:
        client_ip = get_client_ip(request)
        if not is_ip_allowed(client_ip, settings["ip_allowlist"]):
            logger.warning(f"AUTH - IP blocked: {client_ip} - Path: {path}")
            if path.startswith("/api/v2/"):
                return api_error(403)
            return JSONResponse(
                status_code=403, content={"detail": "Access denied from your IP address"}
            )

    if path == "/api/v1" or path.startswith("/api/v1/"):
        return api_error(404)
    if path.startswith("/api/v2/"):
        with private_access(False):
            return await call_next(request)

    # Skip dashboard auth for public paths after applying the global IP allowlist.
    if (
        path in ["/robots.txt", "/health", "/login", "/request-access", "/submit-access-request"]
        or path == "/subscribe"
        or path.startswith(("/static/", "/subscribe/", "/feeds/", "/feed/", "/artwork/", "/audio/"))
    ):
        return await call_next(request)

    # Local installs without login still need protection from cross-site forms.
    if not is_same_origin_request(request, settings["app_external_url"]):
        client_ip = get_client_ip(request)
        logger.warning(f"AUTH - Cross-origin unsafe request blocked: {client_ip} - Path: {path}")
        return JSONResponse(
            status_code=403, content={"detail": "Cross-origin management requests are not allowed"}
        )

    administrator = True
    # 2. USER AUTHENTICATION CHECK
    # Only if auth is enabled
    if settings["auth_enabled"]:
        # Dashboard and Admin routes require user auth
        user = await asyncio.to_thread(get_current_user, request)
        if not user:
            # Log the attempt
            client_ip = get_client_ip(request)
            await asyncio.to_thread(
                accounts.record_login_attempt,
                None,
                client_ip,
                False,
                request.headers.get("user-agent", ""),
            )

            logger.info(f"AUTH - Unauthorized access attempt: {client_ip} - Path: {path}")
            return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

        administrator = user.is_admin
        # Check if password change is required
        if settings["require_password_change"] and path != "/change-password":
            return RedirectResponse(url="/change-password", status_code=status.HTTP_302_FOUND)

        # 3. ADMIN PRIVILEGE CHECK
        # Protect /admin routes from non-admin users
        if path.startswith("/admin") and not user.is_admin:
            return JSONResponse(status_code=403, content={"detail": "Admin privileges required"})

    with private_access(administrator):
        return await call_next(request)


def log_login_attempt(username: str, ip_address: str, success: bool, user_agent: str) -> None:
    """Log a login attempt to the database."""
    accounts.record_login_attempt(username, ip_address, success, user_agent)

    status_str = "SUCCESS" if success else "FAILED"
    logger.info(f"AUTH - Login {status_str}: {username} from {ip_address}")
