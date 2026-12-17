import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.notifications import (
    send_test_notification,
)
from app.core.time_utils import now_utc
from app.infra.database import get_db_connection
from app.web.auth import require_admin
from app.web.auth_utils import hash_password

logger = logging.getLogger(__name__)

from app.web.views import _admin_context, api_token_repo, feed_token_repo, templates

router = APIRouter()


def _recent_login_history() -> list[dict]:
    from datetime import timedelta

    with get_db_connection() as conn:
        thirty_days_ago = (now_utc() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        rows = conn.execute(
            """SELECT * FROM login_attempts 
               WHERE timestamp > ? 
               ORDER BY timestamp DESC 
               LIMIT 100""",
            (thirty_days_ago,),
        ).fetchall()
        return [dict(row) for row in rows]


def _active_users() -> list[dict]:
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]


def _pending_access_requests() -> list[dict]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM access_requests WHERE status = 'pending' ORDER BY requested_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


@router.get("/admin/access", response_class=RedirectResponse)
async def admin_access_legacy_redirect():
    return RedirectResponse(url="/admin/access-requests", status_code=status.HTTP_302_FOUND)


@router.get("/admin/users", response_class=HTMLResponse)
async def admin_users(request: Request):
    context = _admin_context(request, "users")
    context.update(
        {
            "active_users": _active_users(),
            "login_history": _recent_login_history(),
            "pending_requests": _pending_access_requests(),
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
async def create_user(
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    is_admin: bool = Form(False),
    admin_user=Depends(require_admin),
):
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

    with get_db_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (cleaned_username,)
        ).fetchone()
        if existing:
            return RedirectResponse(
                url="/admin/users?error=Username+already+exists", status_code=303
            )

        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            (cleaned_username, hash_password(password), 1 if is_admin else 0),
        )
        conn.commit()

    return RedirectResponse(
        url=f"/admin/users?success=User+created+for+{quote(cleaned_username)}", status_code=303
    )


@router.get("/admin/access-requests", response_class=HTMLResponse)
async def admin_access_requests(request: Request):
    return RedirectResponse("/admin/users#access-requests", status_code=303)


@router.get("/admin/feed-access", response_class=HTMLResponse)
async def admin_feed_access(request: Request):
    return RedirectResponse("/admin/users#feed-tokens", status_code=303)


@router.get("/admin/notifications", response_class=HTMLResponse)
async def admin_notifications(request: Request, admin_user=Depends(require_admin)):
    return templates.TemplateResponse(
        request=request,
        name="admin/notifications.html",
        context=_admin_context(request, "notifications"),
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
    admin_user=Depends(require_admin),
):
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE app_settings
            SET notifications_enabled = ?,
                notification_urls = ?,
                notify_access_requests = ?,
                notify_new_podcasts = ?,
                notify_episode_downloads = ?,
                notify_breaking_errors = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
            """,
            (
                1 if notifications_enabled else 0,
                notification_urls.strip(),
                1 if notify_access_requests else 0,
                1 if notify_new_podcasts else 0,
                1 if notify_episode_downloads else 0,
                1 if notify_breaking_errors else 0,
            ),
        )
        conn.commit()

    return RedirectResponse(
        url="/admin/notifications?success=Notification+settings+updated", status_code=303
    )


@router.post("/admin/notifications/test")
async def test_notification_settings(admin_user=Depends(require_admin)):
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
async def admin_change_user_password(
    request: Request,
    user_id: int,
    password: str = Form(...),
    admin_user: dict = Depends(require_admin),
):
    """Admin route to force change a user's password."""
    # Prevent changing own password via this route (use /change-password instead)
    if user_id == admin_user.id:
        return RedirectResponse(
            url="/admin/users?error=Use+My+Profile+to+change+your+own+password",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    # Hash new password
    new_hash = hash_password(password)

    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        # Check if user exists
        user = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return RedirectResponse(
                url="/admin/users?error=User+not+found", status_code=status.HTTP_303_SEE_OTHER
            )

        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))
        conn.commit()

    return RedirectResponse(
        url=f"/admin/users?success=Password+updated+for+{user['username']}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.delete("/admin/users/{user_id}")
async def delete_user(user_id: int, request: Request, user: dict = Depends(require_admin)):
    # Check admin
    if user.id == user_id:
        return RedirectResponse(
            url="/admin/users?error=Cannot+delete+your+own+account",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()

    return RedirectResponse(
        url="/admin/users?success=User+deleted+successfully", status_code=status.HTTP_303_SEE_OTHER
    )


@router.post("/admin/users/{user_id}/delete")
async def delete_user_post(user_id: int, request: Request, user: dict = Depends(require_admin)):
    return await delete_user(user_id, request, user)


# --- Admin: Approve Access Request ---
@router.post("/admin/access-requests/{request_id}/approve")
async def approve_access_request(
    request: Request, request_id: int, admin_user=Depends(require_admin)
):
    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        # Get the access request
        access_req = conn.execute(
            "SELECT * FROM access_requests WHERE id = ?", (request_id,)
        ).fetchone()

        if not access_req:
            return RedirectResponse(url="/admin/users?error=Request+not+found", status_code=303)

        if not access_req["password_hash"]:
            return RedirectResponse(
                url="/admin/users?error=Request+was+submitted+before+password+capture.+Ask+the+user+to+submit+a+new+request.",
                status_code=303,
            )

        # Check if username already exists
        existing_user = conn.execute(
            "SELECT id FROM users WHERE username = ?", (access_req["username"],)
        ).fetchone()

        if existing_user:
            # Update request status to denied with reason
            conn.execute(
                "UPDATE access_requests SET status = 'denied', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
                (request_id,),
            )
            conn.commit()
            return RedirectResponse(
                url="/admin/users?error=Username+already+exists", status_code=303
            )

        # Create the new user
        conn.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, 0)",
            (access_req["username"], access_req["password_hash"]),
        )

        # Update access request status
        conn.execute(
            "UPDATE access_requests SET status = 'approved', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (request_id,),
        )
        conn.commit()

        logger.info(f"AUTH - Access request approved: {access_req['username']}")

    # Redirect back to access page with success message
    return RedirectResponse(url=f"/admin/users?approved={access_req['username']}", status_code=303)


# --- Admin: Deny Access Request ---
@router.post("/admin/access-requests/{request_id}/deny")
async def deny_access_request(request: Request, request_id: int, admin_user=Depends(require_admin)):
    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        # Get the access request to log username
        access_req = conn.execute(
            "SELECT username FROM access_requests WHERE id = ?", (request_id,)
        ).fetchone()

        if not access_req:
            return RedirectResponse(url="/admin/users?error=Request+not+found", status_code=303)

        # Update access request status to denied
        conn.execute(
            "UPDATE access_requests SET status = 'denied', reviewed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (request_id,),
        )
        conn.commit()

        logger.info(f"AUTH - Access request denied: {access_req['username']}")

    return RedirectResponse(url="/admin/users?denied=1", status_code=303)


# --- Admin: Update User Username ---
@router.post("/admin/users/{user_id}/username")
async def update_user_username(
    request: Request,
    user_id: int,
    username: str = Form(...),
    admin_user=Depends(require_admin),
):
    with get_db_connection() as conn:
        # Check if username already exists
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ? AND id != ?", (username, user_id)
        ).fetchone()
        if existing:
            return RedirectResponse(
                url="/admin/users?error=Username+already+exists", status_code=303
            )

        conn.execute("UPDATE users SET username = ? WHERE id = ?", (username, user_id))
        conn.commit()
    return RedirectResponse(url="/admin/users", status_code=303)


# --- Admin: Update Request Username ---
@router.post("/admin/access-requests/{request_id}/username")
async def update_request_username(
    request: Request,
    request_id: int,
    username: str = Form(...),
    admin_user=Depends(require_admin),
):
    with get_db_connection() as conn:
        conn.execute("UPDATE access_requests SET username = ? WHERE id = ?", (username, request_id))
        conn.commit()
    return RedirectResponse(url="/admin/access-requests", status_code=303)
