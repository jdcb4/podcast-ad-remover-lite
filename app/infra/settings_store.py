"""Read runtime settings once, including inside an active write transaction."""

import sqlite3
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.infra.database import get_db_connection


class SettingsUnavailable(RuntimeError):
    """The settings database was unavailable or its singleton failed validation."""


class AccessSettings(BaseModel):
    # Other columns belong to provider, display and retention contracts.
    model_config = ConfigDict(strict=True, extra="ignore", frozen=True, hide_input_in_errors=True)
    auth_enabled: int = Field(ge=0, le=1)
    enable_feed_auth: int = Field(ge=0, le=1)
    allow_access_requests: int = Field(ge=0, le=1)
    ai_api_enabled: int = Field(ge=0, le=1)
    require_password_change: int = Field(ge=0, le=1)
    public_subscribe_page_enabled: int = Field(ge=0, le=1)
    processing_paused: int = Field(ge=0, le=1)
    ip_allowlist: str | None
    app_external_url: str | None


def read_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    try:
        row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        if row is None:
            raise SettingsUnavailable("Application settings are missing")
        data = dict(row)
        AccessSettings.model_validate(data)
        return data
    except (sqlite3.Error, ValidationError) as exc:
        raise SettingsUnavailable("Application settings are unavailable") from exc


def load_settings() -> dict[str, Any]:
    try:
        with get_db_connection() as conn:
            return read_settings(conn)
    except (sqlite3.Error, OSError) as exc:
        raise SettingsUnavailable("Cannot open the settings database") from exc


def set_requests_enabled(enabled: bool) -> None:
    with get_db_connection() as conn:
        if (
            conn.execute(
                "UPDATE app_settings SET allow_access_requests=? WHERE id=1", (int(enabled),)
            ).rowcount
            != 1
        ):
            raise SettingsUnavailable("Application settings are missing")
        conn.commit()
