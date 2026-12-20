from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.feed_urls import feed_key
from app.core.processing_contracts import Cut, EditPolicy
from app.core.queue_status import ActiveEntry, PositiveId, Progress, RecentEntry


class ApiInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Projection(BaseModel):
    """Allow additional internal columns, never serialise them."""

    model_config = ConfigDict(extra="ignore", from_attributes=True, hide_input_in_errors=True)


class ApiPrincipal(BaseModel):
    token_id: int
    token_prefix: str
    name: str
    scopes: set[str]
    user_id: int | None = None
    username: str | None = None
    is_admin: bool = False
    requests_per_minute: int | None = None
    requests_per_day: int | None = None


class ApiStatus(BaseModel):
    status: str
    enabled: bool


class CapabilityResponse(BaseModel):
    name: str = "Podcast Ad Remover API"
    version: str = "v2"
    auth: str = "bearer"
    scopes: list[str]
    rate_limits: dict[str, int]


class SearchRequest(ApiInput):
    query: str = Field(..., min_length=1, max_length=200)


class SubscriptionCreateRequest(ApiInput):
    feed_url: str = Field(..., min_length=1, max_length=4096)
    initial_count: int = Field(default=5, ge=0, le=50)

    @field_validator("feed_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return feed_key(value)


class PodcastImportRequest(ApiInput):
    content: str = Field(
        min_length=1,
        max_length=1048576,
        description="UTF-8 OPML text or one HTTP(S) feed URL per line; at most 100 entries and 1 MiB.",
    )
    dry_run: bool = Field(
        default=True,
        description="Preview without network requests or changes. Set false to import; normal scheduled processing applies.",
    )


class PodcastImportItem(BaseModel):
    url: str
    title: str = ""
    status: Literal["ready", "join", "duplicate", "existing", "invalid", "added", "joined", "error"]
    detail: str = ""
    subscription_id: int | None = None


class PodcastImportResponse(BaseModel):
    dry_run: bool
    items: list[PodcastImportItem]


class SubscriptionSettingsUpdate(ApiInput):
    remove_ads: bool | None = None
    remove_promos: bool | None = None
    remove_intros: bool | None = None
    remove_outros: bool | None = None
    custom_instructions: str | None = Field(default=None, max_length=10_000)
    append_summary: Literal[False] | None = None
    append_title_intro: bool | None = None
    ai_rewrite_description: bool | None = None
    ai_audio_summary: bool | None = None
    watermark_artwork: bool | None = None
    retention_days: int | None = Field(default=None, ge=0, le=2_147_483_647)
    manual_retention_days: int | None = Field(default=None, ge=0, le=2_147_483_647)
    retention_limit: int | None = Field(default=None, ge=0, le=2_147_483_647)
    keep_whole_show: bool | None = None
    inherit_content_removal: bool | None = None
    inherit_retention: bool | None = None
    inherit_default_features: bool | None = None
    inherit_custom_instructions: Literal[False] | None = None
    processing_workflow: Literal["complete_timeline"] | None = None
    inherit_processing_workflow: bool | None = None
    remove_editorial_non_speech: Literal[False] | None = None
    remove_non_editorial_non_speech: bool | None = None
    minimum_retained_seconds: Literal[10] | None = None

    @field_validator(
        "append_summary",
        "inherit_custom_instructions",
        "remove_editorial_non_speech",
        mode="before",
    )
    @classmethod
    def strict_flag(cls, value: object) -> object:
        if value is not None and value is not False:
            raise ValueError("Only false is supported.")
        return value

    @field_validator("minimum_retained_seconds", mode="before")
    @classmethod
    def strict_seconds(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            raise ValueError("Use an integer.")
        return value


class ActionResponse(BaseModel):
    status: str
    id: int | None = None
    detail: str | None = None


class Podcast(Projection):
    id: PositiveId
    title: str | None
    description: str | None
    slug: str | None
    is_active: bool
    processing_paused: bool
    created_at: datetime
    last_checked_at: datetime | None
    source_type: str
    source_truncated: bool
    deletion_status: str | None
    remove_ads: bool
    remove_promos: bool
    remove_intros: bool
    remove_outros: bool
    custom_instructions: str | None
    processing_workflow: Literal["complete_timeline"]
    inherit_processing_workflow: bool
    remove_editorial_non_speech: bool
    remove_non_editorial_non_speech: bool
    minimum_retained_seconds: float
    append_summary: bool
    append_title_intro: bool
    ai_rewrite_description: bool
    ai_audio_summary: bool
    owner_user_id: int | None
    inherit_content_removal: bool
    inherit_retention: bool
    inherit_default_features: bool
    inherit_custom_instructions: bool
    watermark_artwork: bool
    retention_days: int | None
    manual_retention_days: int | None
    retention_limit: int | None
    keep_whole_show: bool


class EpisodeSummary(Projection):
    id: PositiveId
    subscription_id: PositiveId
    title: str
    status: str
    pub_date: str | None
    duration: int | None
    output_duration: float | None = None
    processed_at: str | None
    processed_at_is_utc: bool
    processing_step: str | None
    progress: Progress
    description: str | None
    ai_summary: str | None
    file_size: int | None
    listen_count: int
    next_retry_at: str | None


class EpisodeDetail(EpisodeSummary):
    subscription_slug: str
    podcast_title: str | None


class PaginatedEpisodes(BaseModel):
    episodes: list[EpisodeSummary]
    total: int
    offset: int
    limit: int
    search: str | None = None
    has_more: bool


class TranscriptSegment(Projection):
    start: float = Field(ge=0, allow_inf_nan=False, strict=True)
    end: float = Field(ge=0, allow_inf_nan=False, strict=True)
    text: str


class Transcript(Projection):
    text: str = ""
    segments: list[TranscriptSegment]
    duration: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class TranscriptResponse(BaseModel):
    episode_id: int
    transcript: Transcript


class ReportAnalysis(Projection):
    summary: str | None = None
    segments: list[Cut]
    provider: str | None = None
    model: str | None = None


class RemovalReport(Projection):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    kind: Literal["removals"] = "removals"
    segments: list[Cut]
    analysis: ReportAnalysis | None = None
    edit_policy: EditPolicy | None = None


class LegacySummary(BaseModel):
    kind: Literal["legacy_summary"] = "legacy_summary"
    title: str
    summary: str | None
    duration: int | None
    output_duration: float | None


class ReportResponse(BaseModel):
    episode_id: PositiveId
    content_type: Literal["application/json"] = "application/json"
    report: Annotated[RemovalReport | LegacySummary, Field(discriminator="kind")]


class SearchResult(Projection):
    title: str | None
    feed_url: str | None
    image: str | None
    description: str | None
    source_type: str
    source_external_id: str | None


class Job(Projection):
    status: Literal["running", "retry_scheduled", "rate_limited"]
    episode_title: str
    podcast_title: str | None
    next_run_at: str | None
    locked_at: str | None = None
    processing_step: str | None = None
    progress: Progress | None = None


class Worker(Projection):
    state: Literal["healthy", "stale", "disabled", "starting"]
    label: str


class QueueStatus(Projection):
    active_job: Job | None
    next_retry: Job | None
    next_feed_check: str
    worker: Worker
    pending_publications: int
    queue_counts: dict[str, int]


class StorageStats(Projection):
    total: int
    used: int
    used_percent: float
    free: int


class MemoryStats(Projection):
    total: int
    used: int
    used_percent: float
    available: int
    scope: str


class SystemStatus(QueueStatus):
    disk: StorageStats
    memory: MemoryStats | None
    load_average: dict[str, float] | None
    provider_usage: dict[str, int]


class QueueResponse(BaseModel):
    queue: list[ActiveEntry]
    recently_processed: list[RecentEntry]
    operation_status: QueueStatus
