"""Explicit user-management projections and atomic administrator actions."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.time_utils import now_utc
from app.infra.database import get_db_connection


class _Projection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True, frozen=True)


class LoginAttempt(_Projection):
    username: str | None
    timestamp: str | None
    ip_address: str | None
    success: int | None


class Account(_Projection):
    id: int
    username: str
    is_admin: int
    created_at: str | None
    last_login: str | None
    last_login_is_utc: int


class AccessRequest(_Projection):
    id: int
    username: str
    email: str | None
    reason: str | None


class _Pending(_Projection):
    username: str
    password_hash: str | None = Field(repr=False)


def recent_login_history() -> list[LoginAttempt]:
    cutoff = (now_utc() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection() as conn:
        rows = conn.execute(
            """SELECT username,timestamp,ip_address,success FROM login_attempts
               WHERE timestamp>? ORDER BY timestamp DESC LIMIT 100""",
            (cutoff,),
        )
        return [LoginAttempt.model_validate(dict(row)) for row in rows]


def active_users() -> list[Account]:
    with get_db_connection() as conn:
        rows = conn.execute(
            """SELECT id,username,is_admin,created_at,last_login,last_login_is_utc
               FROM users ORDER BY created_at DESC"""
        )
        return [Account.model_validate(dict(row)) for row in rows]


def pending_access_requests() -> list[AccessRequest]:
    with get_db_connection() as conn:
        rows = conn.execute(
            """SELECT id,username,email,reason FROM access_requests
               WHERE status='pending' ORDER BY requested_at DESC"""
        )
        return [AccessRequest.model_validate(dict(row)) for row in rows]


def get_pending_requests_count() -> int:
    with get_db_connection() as conn:
        return int(
            conn.execute("SELECT COUNT(*) FROM access_requests WHERE status='pending'").fetchone()[
                0
            ]
        )


def setup_counts() -> tuple[int, int]:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT (SELECT COUNT(*) FROM users WHERE is_admin=1),(SELECT COUNT(*) FROM subscriptions)"
        ).fetchone()
        return int(row[0]), int(row[1])


def create_account(username: str, password_hash: str, *, is_admin: bool) -> bool:
    with get_db_connection() as conn:
        result = conn.execute(
            """INSERT INTO users(username,password_hash,is_admin) VALUES(?,?,?)
                               ON CONFLICT(username) DO NOTHING""",
            (username, password_hash, int(is_admin)),
        )
        conn.commit()
        return result.rowcount == 1


def reset_password(user_id: int, password_hash: str) -> str | None:
    with get_db_connection() as conn:
        row = conn.execute(
            "UPDATE users SET password_hash=? WHERE id=? RETURNING username",
            (password_hash, user_id),
        ).fetchone()
        conn.commit()
        return str(row[0]) if row else None


def rename_user(user_id: int, username: str) -> Literal["missing", "duplicate", "renamed"]:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM users WHERE username=? AND id!=?", (username, user_id)
        ).fetchone():
            return "duplicate"
        updated = conn.execute("UPDATE users SET username=? WHERE id=?", (username, user_id))
        conn.commit()
        return "renamed" if updated.rowcount else "missing"


def rename_request(request_id: int, username: str) -> bool:
    with get_db_connection() as conn:
        result = conn.execute(
            "UPDATE access_requests SET username=? WHERE id=? AND status='pending'",
            (username, request_id),
        )
        conn.commit()
        return result.rowcount == 1


@dataclass(frozen=True)
class RequestReview:
    status: Literal["missing", "legacy", "duplicate", "approved", "denied"]
    username: str = ""


def review_request(request_id: int, *, approve: bool) -> RequestReview:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT username,password_hash FROM access_requests WHERE id=? AND status='pending'",
            (request_id,),
        ).fetchone()
        if not row:
            return RequestReview("missing")
        request = _Pending.model_validate(dict(row))
        review = RequestReview("denied")
        if approve:
            if not request.password_hash:
                return RequestReview("legacy")
            created = conn.execute(
                """INSERT INTO users(username,password_hash,is_admin) VALUES(?,?,0)
                                  ON CONFLICT(username) DO NOTHING""",
                (request.username, request.password_hash),
            )
            review = (
                RequestReview("approved", request.username)
                if created.rowcount
                else RequestReview("duplicate")
            )
        conn.execute(
            "UPDATE access_requests SET status=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
            ("approved" if review.status == "approved" else "denied", request_id),
        )
        conn.commit()
        return review


def delete_account(user_id: int) -> bool:
    """Revoke credentials and release the user's library in the same write transaction."""
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
            return False
        conn.execute(
            "UPDATE feed_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND revoked_at IS NULL",
            (user_id,),
        )
        conn.execute(
            "UPDATE api_tokens SET revoked_at=CURRENT_TIMESTAMP WHERE user_id=? AND revoked_at IS NULL",
            (user_id,),
        )
        conn.execute("DELETE FROM user_subscriptions WHERE user_id=?", (user_id,))
        conn.execute(
            "UPDATE subscriptions SET owner_user_id=NULL WHERE owner_user_id=?", (user_id,)
        )
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
        conn.commit()
        return True
