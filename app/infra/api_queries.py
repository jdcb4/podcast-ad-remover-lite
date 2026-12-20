"""Read-only projections needed by the external API."""

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.infra.database import get_db_connection
from app.infra.settings_store import SettingsUnavailable, load_settings


class ApiSettings(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)
    ai_api_enabled: int = Field(ge=0, le=1)
    ai_api_default_requests_per_minute: int = Field(gt=0)
    ai_api_default_requests_per_day: int = Field(gt=0)
    ai_api_unauth_requests_per_minute: int = Field(gt=0)


def get_api_settings() -> ApiSettings:
    try:
        return ApiSettings.model_validate(load_settings())
    except ValidationError as exc:
        raise SettingsUnavailable("Invalid API settings") from exc


def episode_detail(episode_id: int) -> dict[str, object] | None:
    """Keep private lookup fields internal to the artifact resolver."""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT e.id, e.subscription_id, e.title, e.status, e.pub_date, e.duration,
                   e.output_duration, e.processed_at, e.processed_at_is_utc, e.processing_step,
                   e.progress, e.description, e.ai_summary, e.file_size, e.listen_count,
                   e.next_retry_at, e.guid, e.transcript_path, e.report_path, e.ad_report_path,
                   s.slug AS subscription_slug, s.title AS podcast_title
            FROM episodes e JOIN subscriptions s ON s.id = e.subscription_id
            WHERE e.id = ?
            """,
            (episode_id,),
        ).fetchone()
        return dict(row) if row else None
