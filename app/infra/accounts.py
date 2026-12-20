"""Account records and atomic login, password change and access request writes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.models import User
from app.core.time_utils import now_utc
from app.infra.database import get_db_connection
from app.infra.settings_store import AccessSettings, read_settings


class LoginSettings(AccessSettings):
    initial_password: str | None = Field(repr=False)
    public_subscribe_page_enabled: int = Field(ge=0, le=1)
    require_password_change: int = Field(ge=0, le=1)


class Credentials(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)
    id: int = Field(gt=0)
    password_hash: str = Field(repr=False)


def login_settings() -> tuple[LoginSettings, bool]:
    with get_db_connection() as conn:
        settings = LoginSettings.model_validate(read_settings(conn))
        return settings, conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


def credentials(username: str) -> Credentials | None:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT id,password_hash FROM users WHERE username=?", (username,)
        ).fetchone()
    return Credentials.model_validate(dict(row)) if row else None


def record_login(account: Credentials) -> bool:
    """Do not grant a session if the account changed during verification."""
    with get_db_connection() as conn:
        updated = conn.execute(
            "UPDATE users SET last_login=?,last_login_is_utc=1 WHERE id=? AND password_hash=?",
            (now_utc(), account.id, account.password_hash),
        )
        conn.commit()
        return updated.rowcount == 1


def replace_password(user_id: int, previous_hash: str, new_hash: str) -> bool:
    with get_db_connection() as conn:
        updated = conn.execute(
            "UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
            (new_hash, user_id, previous_hash),
        )
        if updated.rowcount != 1:
            conn.rollback()
            return False
        conn.execute(
            "UPDATE app_settings SET require_password_change=0,initial_password=NULL WHERE id=1 "
            "AND EXISTS (SELECT 1 FROM users WHERE id=? AND is_admin=1)",
            (user_id,),
        )
        conn.commit()
    return True


def request_access(
    *, username: str, email: str | None, reason: str | None, password_hash: str, ip_address: str
) -> Literal["closed", "existing", "pending", "submitted"]:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not read_settings(conn)["allow_access_requests"]:
            return "closed"
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            return "existing"
        if conn.execute(
            "SELECT 1 FROM access_requests WHERE username=? AND status='pending'", (username,)
        ).fetchone():
            return "pending"
        conn.execute(
            "INSERT INTO access_requests (username,email,reason,password_hash,ip_address) VALUES (?,?,?,?,?)",
            (username, email, reason, password_hash, ip_address),
        )
        conn.commit()
        return "submitted"


def create_initial_admin(username: str, password_hash: str) -> bool:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM users WHERE is_admin=1 OR username=?", (username,)
        ).fetchone():
            return False
        conn.execute(
            "INSERT INTO users (username,password_hash,is_admin) VALUES (?,?,1)",
            (username, password_hash),
        )
        conn.execute("""
            UPDATE app_settings
            SET auth_enabled = 1, require_password_change = 0,
                initial_password = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = 1
        """)
        conn.commit()
    return True


def user_exists(user_id: int) -> bool:
    with get_db_connection() as conn:
        return conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is not None


def session_user(user_id: int) -> User | None:
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return User.model_validate(dict(row)) if row else None


def record_login_attempt(
    username: str | None, ip_address: str, success: bool, user_agent: str
) -> None:
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO login_attempts (username,ip_address,success,user_agent) VALUES (?,?,?,?)",
            (username, ip_address, int(success), user_agent),
        )
        conn.commit()
