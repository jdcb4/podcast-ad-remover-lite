import logging
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.models import User
from app.core.notifications import (
    send_test_notification,
)
from app.core.publication import remove_personal_feed
from app.infra import admin_settings, user_admin
from app.infra.user_admin import active_users as active_users
from app.web.auth import require_admin
from app.web.auth_utils import hash_password
from app.web.views import admin_context, api_token_repo, feed_token_repo, templates

logger = logging.getLogger(__name__)


router = APIRouter()
Admin = Annotated[User, Depends(require_admin)]


@router.get("/admin/access", response_class=RedirectResponse)
async def admin_access_legacy_redirect() -> RedirectResponse:
    return RedirectResponse(url="/admin/access-requests", status_code=status.HTTP_302_FOUND)


@router.get("/admin/users", response_class=HTMLResponse)
async def admin_users(request: Request, _admin_user: Admin) -> HTMLResponse:
    context = admin_context(request, "users")
    context.update(
        {
            "active_users": active_users(),
            "login_history": user_admin.recent_login_history(),
            "pending_requests": user_admin.pending_access_requests(),
            "active_api_tokens": api_token_repo.list_active(),
            "active_feed_tokens": feed_token_repo.list_active(),
            "new_api_token": request.session.pop("new_api_token", None),
        }
    )

    return templates.TemplateResponse(
        request=request,
        name="admin/users.html",
        context=context,
    )


@router.post("/admin/users")
def create_user(
    *,
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    is_admin: bool = Form(False),
    _admin_user: Admin,
) -> RedirectResponse:
    cleaned_username = username.strip()
    if len(cleaned_username) < 3:
        return RedirectResponse(
            url="/admin/users?error=Username+must+be+at+least+3+characters", status_code=303
        )
    if password != confirm_password:
        return RedirectResponse(url="/admin/users?error=Passwords+do+not+match", status_code=303)
    if len(password) < 8:
        return RedirectResponse(
            url="/admin/users?error=Password+must+be+at+least+8+characters", status_code=303
        )

    if not user_admin.create_account(cleaned_username, hash_password(password), is_admin=is_admin):
        return RedirectResponse(url="/admin/users?error=Username+already+exists", status_code=303)

    return RedirectResponse(
        url=f"/admin/users?success=User+created+for+{quote(cleaned_username)}", status_code=303
    )


@router.get("/admin/access-requests", response_class=HTMLResponse)
async def admin_access_requests() -> RedirectResponse:
    return RedirectResponse("/admin/users#access-requests", status_code=303)


@router.get("/admin/feed-access", response_class=HTMLResponse)
async def admin_feed_access() -> RedirectResponse:
    return RedirectResponse("/admin/users#feed-tokens", status_code=303)


@router.get("/admin/notifications", response_class=HTMLResponse)
async def admin_notifications(request: Request, _admin_user: Admin) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="admin/notifications.html",
        context=admin_context(request, "notifications"),
    )


@router.post("/admin/notifications/update")
async def update_notification_settings(
    notifications_enabled: bool = Form(False),
    notification_urls: str = Form(""),
    *,
    notify_access_requests: bool = Form(False),
    notify_new_podcasts: bool = Form(False),
    notify_episode_downloads: bool = Form(False),
    notify_breaking_errors: bool = Form(False),
    _admin_user: Admin,
) -> RedirectResponse:
    admin_settings.save(
        admin_settings.Notifications(
            notifications_enabled=notifications_enabled,
            notification_urls=notification_urls.strip(),
            notify_access_requests=notify_access_requests,
            notify_new_podcasts=notify_new_podcasts,
            notify_episode_downloads=notify_episode_downloads,
            notify_breaking_errors=notify_breaking_errors,
        )
    )

    return RedirectResponse(
        url="/admin/notifications?success=Notification+settings+updated", status_code=303
    )


@router.post("/admin/notifications/test")
def test_notification_settings(_admin_user: Admin) -> RedirectResponse:
    sent = send_test_notification()
    if sent:
        return RedirectResponse(
            url="/admin/notifications?success=Test+notification+sent", status_code=303
        )
    return RedirectResponse(
        url="/admin/notifications?error=Test+notification+could+not+be+sent.+Check+that+notifications+are+enabled+and+the+Apprise+URL+is+valid.",
        status_code=303,
    )


@router.post("/admin/users/{user_id}/password")
def admin_change_user_password(
    user_id: int,
    admin_user: Admin,
    password: str = Form(...),
) -> RedirectResponse:
    """Admin route to force change a user's password."""
    # Prevent changing own password via this route (use /change-password instead)
    if user_id == admin_user.id:
        return RedirectResponse(
            url="/admin/users?error=Use+My+Profile+to+change+your+own+password",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if len(password) < 8:
        return RedirectResponse(
            url="/admin/users?error=Password+must+be+at+least+8+characters", status_code=303
        )
    username = user_admin.reset_password(user_id, hash_password(password))
    if username is None:
        return RedirectResponse(url="/admin/users?error=User+not+found", status_code=303)

    return RedirectResponse(
        url=f"/admin/users?success=Password+updated+for+{quote(username, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.delete("/admin/users/{user_id}")
@router.post("/admin/users/{user_id}/delete")
def delete_user_post(user_id: int, user: Admin) -> RedirectResponse:
    if user.id == user_id:
        return RedirectResponse(
            url="/admin/users?error=Cannot+delete+your+own+account", status_code=303
        )
    if not user_admin.delete_account(user_id):
        return RedirectResponse(url="/admin/users?error=User+not+found", status_code=303)
    try:
        remove_personal_feed(user_id)
    except OSError:
        # The account is gone. Requests cannot serve the old snapshot from disk.
        logger.warning("Could not remove obsolete RSS snapshot for user %d", user_id)
    return RedirectResponse(url="/admin/users?success=User+deleted+successfully", status_code=303)


# --- Admin: Approve Access Request ---
@router.post("/admin/access-requests/{request_id}/approve")
async def approve_access_request(request_id: int, admin_user: Admin) -> RedirectResponse:
    logger.info("Admin %s reviewed access request %s", admin_user.id, request_id)
    result = user_admin.review_request(request_id, approve=True)
    if result.status == "missing":
        return RedirectResponse(url="/admin/users?error=Request+not+found", status_code=303)
    if result.status == "legacy":
        return RedirectResponse(
            url="/admin/users?error=Request+was+submitted+before+password+capture.+Ask+the+user+to+submit+a+new+request.",
            status_code=303,
        )
    if result.status == "duplicate":
        return RedirectResponse(url="/admin/users?error=Username+already+exists", status_code=303)
    return RedirectResponse(
        url=f"/admin/users?approved={quote(result.username, safe='')}", status_code=303
    )


# --- Admin: Deny Access Request ---
@router.post("/admin/access-requests/{request_id}/deny")
async def deny_access_request(request_id: int, _admin_user: Admin) -> RedirectResponse:
    result = user_admin.review_request(request_id, approve=False)
    if result.status == "missing":
        return RedirectResponse(url="/admin/users?error=Request+not+found", status_code=303)

    return RedirectResponse(url="/admin/users?denied=1", status_code=303)


# --- Admin: Update User Username ---
@router.post("/admin/users/{user_id}/username")
async def update_user_username(
    user_id: int,
    _admin_user: Admin,
    username: str = Form(...),
) -> RedirectResponse:
    if len(username.strip()) < 3:
        return RedirectResponse("/admin/users?error=Invalid+username", status_code=303)
    result = user_admin.rename_user(user_id, username.strip())
    if result == "missing":
        return RedirectResponse("/admin/users?error=User+not+found", status_code=303)
    if result == "duplicate":
        return RedirectResponse("/admin/users?error=Username+already+exists", status_code=303)
    return RedirectResponse(url="/admin/users", status_code=303)


# --- Admin: Update Request Username ---
@router.post("/admin/access-requests/{request_id}/username")
async def update_request_username(
    request_id: int,
    _admin_user: Admin,
    username: str = Form(...),
) -> RedirectResponse:
    if len(username.strip()) < 3:
        return RedirectResponse("/admin/users?error=Invalid+username", status_code=303)
    if not user_admin.rename_request(request_id, username.strip()):
        return RedirectResponse("/admin/users?error=Pending+request+not+found", status_code=303)
    return RedirectResponse(url="/admin/access-requests", status_code=303)
