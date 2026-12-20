"""Validated partial writes to the singleton. Only named fields may become SQL identifiers."""

import sqlite3
from collections.abc import Callable, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.infra.database import get_db_connection
from app.infra.settings_store import AccessSettings, SettingsUnavailable, read_settings


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True, frozen=True)


class Notifications(Changes):
    notifications_enabled: bool
    notification_urls: str = Field(repr=False)
    notify_access_requests: bool
    notify_new_podcasts: bool
    notify_episode_downloads: bool
    notify_breaking_errors: bool


class Providers(Changes):
    active_ai_provider: str | None = None
    ai_model_cascade: str | None = None
    openai_model: str | None = None
    openrouter_model: str | None = None
    anthropic_model: str | None = None
    custom_llm_model: str | None = None
    custom_llm_base_url: str | None = None
    whisper_device: str | None = None
    whisper_model: str | None = None
    whisper_compute_type: str | None = None
    gemini_free_tier_enabled: int | None = Field(default=None, ge=0, le=1)
    stt_provider: str | None = None
    stt_model: str | None = None
    stt_route: str | None = None
    tts_provider: str | None = None
    tts_model: str | None = None
    tts_voice: str | None = None
    tts_base_url: str | None = None
    openai_api_key: str | None = Field(default=None, repr=False)
    openrouter_api_key: str | None = Field(default=None, repr=False)
    anthropic_api_key: str | None = Field(default=None, repr=False)
    custom_llm_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    gemini_api_keys: str | None = Field(default=None, repr=False)
    tts_api_key: str | None = Field(default=None, repr=False)


class TimelinePrompts(Changes):
    timeline_definitions: str | None
    timeline_summary_instructions: str | None
    timeline_output_mode: Literal["strict"]


class UnifiedFeed(Changes):
    unified_feed_title: str
    unified_feed_description: str
    unified_feed_include_podcast_name: bool
    unified_feed_artwork_url: str | None
    unified_feed_artwork_source: Literal["default", "upload", "url"]
    unified_feed_artwork_upload: str | None


class Setup(Providers):
    onboarding_status: Literal["dismissed", "completed"]
    app_external_url: str | None = None
    default_remove_ads: int | None = None
    default_remove_promos: int | None = None
    default_remove_intros: int | None = None
    default_remove_outros: int | None = None
    default_remove_non_editorial_non_speech: int | None = None
    default_retention_limit: int | None = None
    default_retention_days: int | None = None
    default_manual_retention_days: int | None = None


class SubscriptionDefaults(Changes):
    default_remove_ads: bool
    default_remove_promos: bool
    default_remove_intros: bool
    default_remove_outros: bool
    default_remove_non_editorial_non_speech: bool | None = None
    default_remove_editorial_non_speech: Literal[False]
    default_minimum_retained_seconds: float | None = None
    default_processing_workflow: Literal["complete_timeline"]
    default_ai_rewrite_description: bool
    default_ai_audio_summary: bool
    default_append_title_intro: bool
    default_watermark_artwork: bool
    default_retention_limit: int
    default_retention_days: int
    default_manual_retention_days: int
    default_custom_instructions: None
    whitelist_mode: Literal[False]
    cut_tone_enabled: bool
    podcast_title_prefix: str | None = None
    podcast_title_prefix_enabled: bool | None = None
    podcast_title_suffix: str | None = None
    podcast_title_suffix_enabled: bool | None = None


class System(Changes):
    concurrent_downloads: int | None = None
    retention_days: int | None = None
    check_interval_minutes: int | None = None
    whisper_cpu_threads: int | None = None
    ffmpeg_threads: int | None = None
    unload_whisper_after_job: bool | None = None
    processing_paused: bool | None = None
    download_max_redirects: int | None = None
    app_external_url: str | None = None
    auth_enabled: bool | None = None
    ip_allowlist: str | None = None
    enable_feed_auth: bool | None = None
    feed_auth_username: str | None = None
    feed_auth_password: str | None = Field(default=None, repr=False)
    public_subscribe_page_enabled: bool | None = None
    whitelist_mode: Literal[False]
    ai_api_enabled: bool | None = None
    ai_api_default_requests_per_minute: int | None = None
    ai_api_default_requests_per_day: int | None = None
    ai_api_unauth_requests_per_minute: int | None = None


def _write(
    conn: sqlite3.Connection, changes: Changes, *, local_transcription: bool = False
) -> None:
    values = changes.model_dump(exclude_unset=True)
    columns = [key for key in type(changes).model_fields if key in values]
    clauses = [f"{key}=:{key}" for key in columns]
    if local_transcription:
        clauses.extend(["whisper_choice_version=whisper_choice_version+1", "cuda_bootstrap_done=1"])
    clauses.append("updated_at=CURRENT_TIMESTAMP")
    if (
        conn.execute(
            "UPDATE app_settings SET " + ",".join(clauses) + " WHERE id=1", values
        ).rowcount
        != 1
    ):
        raise SettingsUnavailable("Application settings are missing")


def save(
    changes: Providers | UnifiedFeed | TimelinePrompts | SubscriptionDefaults | Notifications,
    *,
    local_transcription: bool = False,
) -> None:
    with get_db_connection() as conn:
        _write(conn, changes, local_transcription=local_transcription)
        conn.commit()


def finish_setup(changes: Setup, baseline: Mapping[str, object]) -> bool:
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = read_settings(conn)
        keys = changes.model_fields_set - {"onboarding_status"}
        if any(current.get(key) != baseline.get(key) for key in keys):
            conn.rollback()
            return False
        _write(conn, changes)
        conn.commit()
        return True


class _SavedAccess(AccessSettings):
    feed_auth_username: str | None
    feed_auth_password: str | None = Field(repr=False)


def save_system(
    changes: System, initial_credentials: Callable[[], tuple[str, str]]
) -> Literal["saved", "incomplete", "url_changed"]:
    """Read credentials under the write lock and only touch the submitted section."""
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = _SavedAccess.model_validate(read_settings(conn))
        if changes.enable_feed_auth:
            username = changes.feed_auth_username or current.feed_auth_username
            password_hash = changes.feed_auth_password or current.feed_auth_password
            if not changes.auth_enabled and not (username and password_hash):
                conn.rollback()
                return "incomplete"
            changes = changes.model_copy(update={"feed_auth_username": username})
        if (
            changes.auth_enabled
            and not current.auth_enabled
            and not conn.execute("SELECT 1 FROM users WHERE is_admin=1").fetchone()
        ):
            password, password_hash = initial_credentials()
            conn.execute(
                "INSERT INTO users (username,password_hash,is_admin) VALUES ('admin',?,1)",
                (password_hash,),
            )
            conn.execute(
                "UPDATE app_settings SET initial_password=?,require_password_change=1 WHERE id=1",
                (password,),
            )
        _write(conn, changes)
        conn.commit()
    if (
        "app_external_url" in changes.model_fields_set
        and current.app_external_url != changes.app_external_url
    ):
        return "url_changed"
    return "saved"


def initialize_public_url(url: str) -> None:
    """Avoid overwriting a simultaneous operator update during startup."""
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET app_external_url=? WHERE id=1 AND COALESCE(app_external_url,'')=''",
            (url,),
        )
        conn.commit()
