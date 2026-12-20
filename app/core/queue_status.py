"""One source of UTC queue data. The public API projects only approved fields."""

from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.system_status import OperationStatus, get_operation_status
from app.core.time_utils import QUEUE_ROW_TIMESTAMP_KEYS, with_utc_timestamps
from app.infra.repository import EpisodeRepository

_ep_repo = EpisodeRepository()


ActiveStatus = Literal["pending", "processing", "rate_limited", "failed"]
PositiveId = Annotated[int, Field(gt=0, le=2**63 - 1, strict=True)]
Progress = Annotated[int, Field(ge=0, le=100, strict=True)]


class QueueUnavailable(RuntimeError):
    """A stored queue record is invalid. Never invent a state for the UI."""


class QueueEntry(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, hide_input_in_errors=True)
    id: PositiveId
    subscription_id: PositiveId
    title: str
    podcast_title: str | None
    processing_step: str | None
    progress: Progress
    pub_date: str | None
    processed_at: str | None
    processed_at_is_utc: bool
    discovered_at: str | None
    next_retry_at: str | None
    job_id: PositiveId | None = None
    job_status: Literal["queued", "running", "retry_scheduled", "rate_limited"] | None = None
    job_attempts: int | None = Field(default=None, ge=0)
    job_locked_at: str | None = None
    job_next_run_at: str | None = None

    @field_validator("processed_at_is_utc", mode="before")
    @classmethod
    def stored_flag(cls, value: object) -> object:
        if type(value) is int and value in (0, 1):
            return bool(value)
        return value


class ActiveEntry(QueueEntry):
    status: ActiveStatus


class RecentEntry(QueueEntry):
    status: Literal["completed", "failed", "ignored"]


class QueuePayload(TypedDict):
    queue: list[ActiveEntry]
    recently_processed: list[RecentEntry]
    operation_status: OperationStatus


def get_queue_payload() -> QueuePayload:
    """Validate stored projections and preserve uncertain historical timestamps."""
    try:
        return {
            "queue": [
                ActiveEntry.model_validate(with_utc_timestamps(row, QUEUE_ROW_TIMESTAMP_KEYS))
                for row in _ep_repo.get_queue()
            ],
            "recently_processed": [
                RecentEntry.model_validate(with_utc_timestamps(row))
                for row in _ep_repo.get_recently_processed()
            ],
            "operation_status": get_operation_status(),
        }
    except ValidationError as exc:
        raise QueueUnavailable("Invalid queue data") from exc
