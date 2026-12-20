from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SubscriptionBase(BaseModel):
    feed_url: str


class SubscriptionCreate(SubscriptionBase):
    model_config = ConfigDict(strict=True, extra="forbid")


class Subscription(SubscriptionBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str | None = None
    description: str | None = None
    slug: str | None = None
    image_url: str | None = None
    is_active: bool
    processing_paused: bool = False
    network_trusted: bool = Field(default=False, exclude=True)
    created_at: datetime
    last_checked_at: datetime | None = None
    source_type: str = "rss"
    source_external_id: str | None = None
    last_check_error: str | None = None
    last_check_error_at: datetime | None = None
    source_truncated: bool = False
    deletion_status: str | None = None
    deletion_started_at: datetime | None = None
    deletion_updated_at: datetime | None = None
    deletion_error: str | None = None

    # Granular Ad Removal Settings
    remove_ads: bool = True
    remove_promos: bool = True
    remove_intros: bool = False
    remove_outros: bool = False
    custom_instructions: str | None = None
    processing_workflow: Literal["complete_timeline"] = "complete_timeline"
    inherit_processing_workflow: bool = False
    remove_editorial_non_speech: bool = False
    remove_non_editorial_non_speech: bool = True
    minimum_retained_seconds: float = Field(default=10, ge=0, le=600, allow_inf_nan=False)

    # New Features
    append_summary: bool = False
    append_title_intro: bool = False
    ai_rewrite_description: bool = False
    ai_audio_summary: bool = False
    owner_user_id: int | None = None

    # Explicit inheritance groups. Effective values are resolved by the
    # repository; the underlying podcast values remain available for the UI.
    inherit_content_removal: bool = False
    inherit_retention: bool = False
    inherit_default_features: bool = False
    inherit_custom_instructions: bool = False
    setting_overrides: dict[str, Any] = Field(default_factory=dict, exclude=True)
    watermark_artwork: bool = False
    watermarked_image_path: str | None = None
    watermarked_image_hash: str | None = None

    # Retention
    retention_days: int | None = 30
    manual_retention_days: int | None = 14
    retention_limit: int | None = 1
    keep_whole_show: bool = False


class EpisodeBase(BaseModel):
    guid: str
    title: str
    pub_date: datetime | None = None
    original_url: str
    duration: int | None = None


class Episode(EpisodeBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    subscription_id: int
    status: str
    processed_at: datetime | None = None
    processed_at_is_utc: bool = False
    error_message: str | None = None
    processing_step: str | None = None
    progress: int = 0
    transcript_path: str | None = None
    ai_summary: str | None = None
    ad_report_path: str | None = None
    processing_flags: str | None = None
    description: str | None = None
    report_path: str | None = None
    file_size: int | None = None
    local_filename: str | None = None
    retry_count: int = 0
    next_retry_at: datetime | None = None
    is_manual_download: bool = False
    listen_count: int = 0
    discovered_at: datetime | None = None
    source_media_path: str | None = None
    output_duration: float | None = None
    published_guid: str | None = None
    publication_pending: bool = False


class User(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    username: str
    password_hash: str
    is_admin: bool = False
    created_at: datetime | None = None
    last_login: datetime | None = None
    last_login_is_utc: bool = False


class AccessRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    username: str
    email: str | None = None
    reason: str | None = None
    password_hash: str | None = None
    requested_at: datetime | None = None
    status: str = "pending"
    ip_address: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None


class LoginAttempt(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    username: str | None = None
    ip_address: str | None = None
    success: bool
    timestamp: datetime | None = None
    user_agent: str | None = None
