import asyncio
import json
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from app.api.v2.dependencies import Admin, Operator, Reader, Writer, ensure_ai_api_enabled
from app.api.v2.errors import PREFIX, error_docs
from app.api.v2.schemas import (
    ActionResponse,
    ApiPrincipal,
    ApiStatus,
    CapabilityResponse,
    EpisodeDetail,
    EpisodeSummary,
    LegacySummary,
    PaginatedEpisodes,
    Podcast,
    PodcastImportItem,
    PodcastImportRequest,
    PodcastImportResponse,
    QueueResponse,
    RemovalReport,
    ReportResponse,
    SearchRequest,
    SearchResult,
    SubscriptionCreateRequest,
    SubscriptionSettingsUpdate,
    SystemStatus,
    Transcript,
    TranscriptResponse,
)
from app.api.v2.transport import JsonRoute
from app.core.artifacts import artifact_path as _artifact_path
from app.core.models import Subscription, SubscriptionCreate
from app.core.notifications import EVENT_NEW_PODCAST, send_notification_async
from app.core.processing_contracts import validated_transcript
from app.core.processor import Processor
from app.core.queue_status import get_queue_payload
from app.core.search import PodcastSearcher
from app.core.sources import resolve_source
from app.core.subscription_settings import GROUP_FIELDS
from app.core.system_status import get_operation_status
from app.infra.api_queries import ApiSettings, episode_detail, get_api_settings
from app.infra.repository import EpisodeRepository, SubscriptionRepository
from app.web.podcast_operations import routes as podcast_operation_routes

router = APIRouter(tags=["AI API v2"], route_class=JsonRoute, responses=error_docs())
sub_repo = SubscriptionRepository()
ep_repo = EpisodeRepository()


def _processor() -> Processor:
    return Processor()


def _token_has_global_access(principal: ApiPrincipal) -> bool:
    return principal.is_admin or principal.user_id is None


def _require_admin_user(principal: ApiPrincipal) -> None:
    if principal.user_id is not None and not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="API token is not linked to an admin user"
        )


def _can_manage_subscription(principal: ApiPrincipal, sub: Subscription) -> bool:
    if _token_has_global_access(principal):
        return True
    return sub.owner_user_id == principal.user_id


def _require_manage_subscription(principal: ApiPrincipal, sub: Subscription, detail: str) -> None:
    if not _can_manage_subscription(principal, sub):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _get_episode_row(episode_id: int) -> dict[str, object]:
    row = episode_detail(episode_id)
    if row is None:
        raise HTTPException(404)
    return row


def _subscription_or_404(subscription_id: int) -> Subscription:
    sub = sub_repo.get_by_id(subscription_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return sub


def _subscription_manage_or_403(principal: ApiPrincipal, subscription_id: int) -> Subscription:
    sub = _subscription_or_404(subscription_id)
    _require_manage_subscription(
        principal,
        sub,
        "Only admins and the podcast owner can manage this podcast",
    )
    return sub


def _episode_manage_or_403(principal: ApiPrincipal, episode_id: int) -> None:
    episode = EpisodeDetail.model_validate(_get_episode_row(episode_id))
    sub = _subscription_or_404(episode.subscription_id)
    _require_manage_subscription(
        principal,
        sub,
        "Only admins and the podcast owner can manage this episode",
    )


@router.get("/health", response_model=ApiStatus)
async def api_health() -> ApiStatus:
    return ApiStatus(status="healthy", enabled=bool(get_api_settings().ai_api_enabled))


@router.get("/capabilities")
async def api_capabilities(
    api_settings: Annotated[ApiSettings, Depends(ensure_ai_api_enabled)],
) -> CapabilityResponse:
    return CapabilityResponse(
        scopes=["read", "write", "process", "admin"],
        rate_limits={
            "default_requests_per_minute": api_settings.ai_api_default_requests_per_minute,
            "default_requests_per_day": api_settings.ai_api_default_requests_per_day,
            "unauth_requests_per_minute": api_settings.ai_api_unauth_requests_per_minute,
        },
    )


@router.get("/openapi.json")
async def api_openapi(
    _api_settings: Annotated[ApiSettings, Depends(ensure_ai_api_enabled)],
) -> dict[str, Any]:
    schema = get_openapi(
        title="Podcast Ad Remover API",
        version="v2",
        description="Opt-in REST API for agents and automation.",
        routes=router.routes,
    )
    paths: dict[str, dict[str, dict[str, Any]]] = schema["paths"]
    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        scopes = sorted(
            {
                str(scope)
                for dep in route.dependant.dependencies
                for scope in getattr(dep.call, "required_scopes", [])
            }
        )
        for method in route.methods or ():
            paths[route.path][method.lower()]["x-required-scopes"] = scopes
    schema["paths"] = {PREFIX + path: value for path, value in paths.items()}
    return schema


@router.get("/system/status")
async def system_status(principal: Admin) -> SystemStatus:
    _require_admin_user(principal)
    return SystemStatus.model_validate(get_operation_status())


@router.get("/queue")
async def queue_status(_principal: Reader) -> QueueResponse:
    return QueueResponse.model_validate(get_queue_payload())


@router.get("/subscriptions")
async def list_subscriptions(_principal: Reader) -> list[Podcast]:
    return [Podcast.model_validate(sub) for sub in sub_repo.get_all()]


@router.post("/subscriptions/import", response_model=PodcastImportResponse)
async def import_subscriptions(
    payload: PodcastImportRequest, principal: Writer
) -> PodcastImportResponse:
    """Preview or import OPML/feed lists. Reuses library entries; never overwrites their settings or owners."""
    from app.core.podcast_import import import_feed, preview_import

    try:
        items = await asyncio.to_thread(preview_import, payload.content, principal.user_id)
    except (ValueError, httpx.HTTPError, OSError) as exc:
        raise HTTPException(400) from exc
    if not payload.dry_run:
        for index, item in enumerate(items):
            if item["status"] in {"ready", "join"}:
                try:
                    items[index] = await asyncio.to_thread(
                        import_feed, item["url"], principal.user_id
                    )
                except ValueError:
                    items[index] = {
                        **item,
                        "status": "error",
                        "detail": "Could not import this feed.",
                    }
    return PodcastImportResponse(
        dry_run=payload.dry_run, items=[PodcastImportItem.model_validate(item) for item in items]
    )


@router.get("/subscriptions/{subscription_id}")
async def get_subscription(subscription_id: int, _principal: Reader) -> Podcast:
    return Podcast.model_validate(_subscription_or_404(subscription_id))


@router.get("/subscriptions/{subscription_id}/episodes")
async def list_subscription_episodes(
    subscription_id: int,
    _principal: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    search: Annotated[str | None, Query(max_length=200)] = None,
) -> PaginatedEpisodes:
    _subscription_or_404(subscription_id)
    episodes = [
        EpisodeSummary.model_validate(dict(row))
        for row in ep_repo.get_by_subscription_paginated(subscription_id, limit, offset, search)
    ]
    total = ep_repo.count_by_subscription(subscription_id, search)
    return PaginatedEpisodes(
        episodes=episodes,
        total=total,
        offset=offset,
        limit=limit,
        search=search,
        has_more=offset + len(episodes) < total,
    )


@router.get("/episodes/{episode_id}")
def get_episode(episode_id: int, _principal: Reader) -> EpisodeDetail:
    return EpisodeDetail.model_validate(_get_episode_row(episode_id))


def _read_artifact(path: str | None) -> str:
    if not path:
        raise HTTPException(404)
    try:
        limit = 64 * 1024 * 1024
        with Path(path).open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(503)
        return data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise HTTPException(503) from exc


@router.get("/episodes/{episode_id}/transcript")
def get_episode_transcript(episode_id: int, _principal: Reader) -> TranscriptResponse:
    row = _get_episode_row(episode_id)
    path = _artifact_path(row, "transcript_path", "transcript.json")
    try:
        return TranscriptResponse(
            episode_id=episode_id,
            transcript=Transcript.model_validate(
                validated_transcript(json.loads(_read_artifact(path)))
            ),
        )
    except (ValueError, RecursionError) as exc:
        raise HTTPException(503) from exc


@router.get("/episodes/{episode_id}/report")
def get_episode_report(episode_id: int, _principal: Reader) -> ReportResponse:
    row = _get_episode_row(episode_id)
    path = (
        _artifact_path(row, "ad_report_path", "report.json")
        or _artifact_path(row, "report_path", "report.json")
        or _artifact_path(row, "report_path", "report.html")
    )
    if path and path.endswith(".html"):
        # Old HTML embeds publisher GUIDs, which can be signed media URLs. Never relay it.
        episode = EpisodeDetail.model_validate(row)
        return ReportResponse(
            episode_id=episode_id,
            report=LegacySummary(
                title=episode.title,
                summary=episode.ai_summary,
                duration=episode.duration,
                output_duration=episode.output_duration,
            ),
        )
    if not path or not path.endswith(".json"):
        raise HTTPException(404)
    try:
        raw: object = json.loads(_read_artifact(path))
        report = RemovalReport.model_validate({"segments": raw} if isinstance(raw, list) else raw)
        return ReportResponse(episode_id=episode_id, report=report)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(503) from exc


@router.post("/search")
async def search_podcasts(request_body: SearchRequest, _principal: Reader) -> list[SearchResult]:
    try:
        return [
            SearchResult.model_validate(item)
            for item in await PodcastSearcher.search(request_body.query)
        ]
    except (ValueError, httpx.HTTPError, OSError) as exc:
        raise HTTPException(400) from exc


@router.post("/subscriptions", response_model=Podcast)
async def create_subscription(
    request_body: SubscriptionCreateRequest,
    principal: Writer,
) -> Podcast:
    try:
        source = await asyncio.to_thread(resolve_source, request_body.feed_url)
        existing = sub_repo.get_by_source_identity(
            source.source_type, source.external_id
        ) or sub_repo.get_by_url(source.canonical_url)
        if existing:
            if principal.user_id:
                sub_repo.add_to_user_library(principal.user_id, existing.id)
            return Podcast.model_validate(existing)
        slug = sub_repo.available_slug(source.slug, source.external_id)
        new_sub = sub_repo.create(
            sub=SubscriptionCreate(feed_url=source.canonical_url),
            title=source.title,
            slug=slug,
            image_url=source.image_url,
            description=source.description,
            owner_user_id=principal.user_id,
            source_type=source.source_type,
            source_external_id=source.external_id,
            retention_limit=request_body.initial_count,
            inherit_retention=False,
        )
        await send_notification_async(
            EVENT_NEW_PODCAST,
            "Podcast added",
            f"{source.title} was added to the global podcast library.",
            severity="success",
        )
        await _processor().check_feeds(subscription_id=new_sub.id, limit=request_body.initial_count)
        return Podcast.model_validate(new_sub)
    except (ValueError, httpx.HTTPError, OSError) as exc:
        raise HTTPException(400) from exc


class StoredOverrides(BaseModel):
    """Revalidate raw overrides after applying a partial request. Preserve zero retention."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)
    remove_ads: bool
    remove_promos: bool
    remove_intros: bool
    remove_outros: bool
    append_summary: bool
    append_title_intro: bool
    ai_rewrite_description: bool
    ai_audio_summary: bool
    watermark_artwork: bool
    custom_instructions: str | None
    retention_days: int = Field(ge=0)
    manual_retention_days: int = Field(ge=0)
    retention_limit: int = Field(ge=0)


@router.patch("/subscriptions/{subscription_id}/settings", response_model=ActionResponse)
async def update_subscription_settings(
    subscription_id: int,
    request_body: SubscriptionSettingsUpdate,
    background_tasks: BackgroundTasks,
    principal: Writer,
) -> ActionResponse:
    sub = _subscription_or_404(subscription_id)
    _require_manage_subscription(
        principal,
        sub,
        "Only admins and the podcast owner can change podcast settings",
    )
    updates = request_body.model_dump(exclude_unset=True, exclude_none=True)
    if "custom_instructions" in request_body.model_fields_set:
        updates["custom_instructions"] = request_body.custom_instructions
    if not updates:
        return ActionResponse(status="unchanged", id=subscription_id)
    overrides = StoredOverrides.model_validate({**sub.setting_overrides, **updates})

    def inherit(group: str, was_inherited: bool) -> bool:
        if "inherit_" + group in updates:
            return bool(updates["inherit_" + group])
        return was_inherited and not set(GROUP_FIELDS[group]).intersection(updates)

    sub_repo.update_settings(
        subscription_id,
        remove_ads=overrides.remove_ads,
        remove_promos=overrides.remove_promos,
        remove_intros=overrides.remove_intros,
        remove_outros=overrides.remove_outros,
        custom_instructions=overrides.custom_instructions,
        append_summary=overrides.append_summary,
        append_title_intro=overrides.append_title_intro,
        ai_rewrite_description=overrides.ai_rewrite_description,
        ai_audio_summary=overrides.ai_audio_summary,
        watermark_artwork=overrides.watermark_artwork,
        retention_days=overrides.retention_days,
        manual_retention_days=overrides.manual_retention_days,
        retention_limit=overrides.retention_limit,
        inherit_content_removal=inherit("content_removal", sub.inherit_content_removal),
        inherit_retention=inherit("retention", sub.inherit_retention),
        inherit_default_features=inherit("default_features", sub.inherit_default_features),
        inherit_custom_instructions=False,
        processing_workflow=request_body.processing_workflow,
        inherit_processing_workflow=inherit("processing_workflow", sub.inherit_processing_workflow),
        remove_editorial_non_speech=request_body.remove_editorial_non_speech,
        remove_non_editorial_non_speech=request_body.remove_non_editorial_non_speech,
        minimum_retained_seconds=request_body.minimum_retained_seconds,
        keep_whole_show=request_body.keep_whole_show,
    )
    proc = _processor()

    async def post_update_tasks(sub_id: int) -> None:
        await proc.cleanup_old_episodes()
        await proc.check_feeds(sub_id)

    background_tasks.add_task(post_update_tasks, subscription_id)
    return ActionResponse(status="updated", id=subscription_id)


@router.post("/subscriptions/{subscription_id}/check", response_model=ActionResponse)
async def check_subscription(
    subscription_id: int,
    background_tasks: BackgroundTasks,
    principal: Operator,
) -> ActionResponse:
    _subscription_manage_or_403(principal, subscription_id)
    background_tasks.add_task(_processor().check_feeds, subscription_id=subscription_id)
    return ActionResponse(status="check_triggered", id=subscription_id)


@router.post("/episodes/{episode_id}/download", response_model=ActionResponse)
async def download_episode(episode_id: int, principal: Operator) -> ActionResponse:
    _episode_manage_or_403(principal, episode_id)
    if not ep_repo.queue_manual(episode_id):
        raise HTTPException(409)
    return ActionResponse(status="download_queued", id=episode_id)


@router.post("/episodes/{episode_id}/reprocess", response_model=ActionResponse)
async def reprocess_episode(
    episode_id: int,
    principal: Operator,
    skip_transcription: bool = False,
) -> ActionResponse:
    _episode_manage_or_403(principal, episode_id)
    current_status = ep_repo.get_status(episode_id)
    if current_status == "processing":
        return ActionResponse(status="ignored", id=episode_id, detail="already_processing")

    proc = _processor()
    await proc.version_episode(episode_id)
    ep_repo.reset_status(
        episode_id, processing_flags=json.dumps({"skip_transcription": skip_transcription})
    )
    ep_repo.update_status(episode_id, "pending")
    return ActionResponse(status="reprocess_queued", id=episode_id)


@router.post("/episodes/{episode_id}/cancel", response_model=ActionResponse)
async def cancel_episode(episode_id: int, principal: Operator) -> ActionResponse:
    _episode_manage_or_403(principal, episode_id)
    ep_repo.reset_status(episode_id)
    return ActionResponse(status="cancelled", id=episode_id)


@router.post("/episodes/{episode_id}/ignore", response_model=ActionResponse)
async def ignore_episode(episode_id: int, principal: Operator) -> ActionResponse:
    _episode_manage_or_403(principal, episode_id)
    await _processor().delete_episode(episode_id)
    return ActionResponse(status="ignored", id=episode_id)


podcast_operation_routes(api=True, router=router)
