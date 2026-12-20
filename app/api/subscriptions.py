import asyncio
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import TypedDict

from app.api.v2.schemas import Podcast, SearchResult
from app.core.models import Subscription, SubscriptionCreate, User
from app.core.notifications import EVENT_NEW_PODCAST, send_notification_async
from app.core.permissions import can_manage_subscription
from app.core.processor import Processor
from app.core.search import PodcastSearcher
from app.core.sources import resolve_source
from app.infra.repository import EpisodeRepository, SubscriptionRepository
from app.web.auth import require_auth
from app.web.permissions import require_episode_management

router = APIRouter()
repo = SubscriptionRepository()


class ManagementResult(TypedDict):
    status: str


class ListenResult(ManagementResult):
    episode_id: int


def _real_user_id(user: User) -> int | None:
    user_id = getattr(user, "id", None)
    return user_id if user_id and user_id > 0 else None


# Helper to get processor (in a real app, use dependency injection)
def get_processor() -> Processor:
    return Processor()


@router.get("/subscriptions", response_model=list[Podcast])
async def list_subscriptions(user: Annotated[User, Depends(require_auth)]) -> list[Subscription]:
    return repo.get_all(user_id=_real_user_id(user), only_user=True)


@router.post("/subscriptions", response_model=Podcast)
async def create_subscription(
    sub: SubscriptionCreate, initial_count: int = 5, *, user: Annotated[User, Depends(require_auth)]
) -> Subscription:
    try:
        if not 0 <= initial_count <= 2_147_483_647:
            raise ValueError("Initial episode count must be non-negative")
        source = await asyncio.to_thread(resolve_source, sub.feed_url)
        existing = repo.get_by_source_identity(
            source.source_type, source.external_id
        ) or repo.get_by_url(source.canonical_url)
        if existing:
            added = repo.add_to_user_library(_real_user_id(user), existing.id)
            if added:
                return existing
            raise ValueError("Subscription already exists in your podcasts")
        slug = repo.available_slug(source.slug, source.external_id)
        new_sub = repo.create(
            SubscriptionCreate(feed_url=source.canonical_url),
            source.title,
            slug,
            image_url=source.image_url,
            description=source.description,
            owner_user_id=_real_user_id(user),
            source_type=source.source_type,
            source_external_id=source.external_id,
            retention_limit=initial_count,
            inherit_retention=False,
        )
        await send_notification_async(
            EVENT_NEW_PODCAST,
            "Podcast added",
            f"{source.title} was added to the global podcast library.",
            severity="success",
        )

        # Trigger initial check
        proc = get_processor()
        await proc.check_feeds(subscription_id=new_sub.id, limit=initial_count)

        # Processor loop will pick up 'pending' items automatically

        return new_sub
    except ValueError as exc:
        raise HTTPException(400, "Check the feed URL and initial episode count.") from exc


@router.delete("/subscriptions/{subscription_id}")
async def delete_subscription(
    subscription_id: int, user: Annotated[User, Depends(require_auth)]
) -> ManagementResult:
    """Delete a subscription and remove local files for its episodes."""
    sub = repo.get_by_id(subscription_id)

    if sub:
        if not getattr(user, "is_admin", False):
            removed = repo.remove_from_user_library(_real_user_id(user), subscription_id)
            return {"status": "removed_from_my_podcasts" if removed else "not_in_my_podcasts"}

        proc = get_processor()
        status = await proc.delete_subscription(subscription_id)
        return {"status": status}

    # Repeated deletion is intentionally idempotent.
    return {"status": "deleted"}


@router.delete("/episodes/{episode_id}")
async def delete_episode(
    episode_id: int, user: Annotated[User, Depends(require_auth)]
) -> ManagementResult:
    require_episode_management(user, episode_id)
    """Ignore a specific episode and remove its local files."""
    proc = get_processor()
    success = await proc.delete_episode(episode_id)
    if not success:
        raise HTTPException(status_code=404, detail="Episode not found")
    return {"status": "deleted"}


@router.post("/subscriptions/{subscription_id}/check")
async def check_subscription_updates(
    subscription_id: int,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(require_auth)],
) -> ManagementResult:
    """Trigger a check for new episodes."""
    sub = repo.get_by_id(subscription_id)
    if sub is None:
        raise HTTPException(404, "Podcast not found")
    if not can_manage_subscription(user, sub):
        raise HTTPException(403, "Only the podcast owner or an administrator can check a feed")
    # We allow running check_feeds in background task because it's I/O bound (network)
    # and doesn't use heavy CPU. The background loop will then pick up any new pending episodes.
    proc = get_processor()
    background_tasks.add_task(proc.check_feeds, subscription_id=subscription_id)
    return {"status": "check_triggered"}


@router.post("/episodes/{episode_id}/process")
async def process_episode(
    episode_id: int,
    skip_transcription: bool = False,
    *,
    user: Annotated[User, Depends(require_auth)],
) -> ManagementResult:
    require_episode_management(user, episode_id)
    """Manually trigger processing for an episode."""
    ep_repo = EpisodeRepository()

    import json

    flags = {"skip_transcription": skip_transcription}
    flags_json = json.dumps(flags)

    # Using reset_status to ensure clean state but with flags
    ep_repo.reset_status(episode_id, processing_flags=flags_json)
    ep_repo.update_status(episode_id, "pending")

    # Background processor (polling) will pick this up
    return {"status": "processing_triggered"}


@router.post("/episodes/{episode_id}/cancel")
async def cancel_episode(
    episode_id: int, user: Annotated[User, Depends(require_auth)]
) -> ManagementResult:
    require_episode_management(user, episode_id)
    # Match queue/v2 cancellation: preserve published audio and keep a live lease
    # until the worker acknowledges. Ignore/remove files is a separate action.
    EpisodeRepository().reset_status(episode_id)
    return {"status": "cancelled"}


class SearchQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    query: str = Field(min_length=1, max_length=4096)


@router.post("/search")
async def search_podcasts(
    q: SearchQuery, _user: Annotated[User, Depends(require_auth)]
) -> list[SearchResult]:
    try:
        return [SearchResult.model_validate(row) for row in await PodcastSearcher.search(q.query)]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Podcast search failed") from exc


@router.post("/episodes/{episode_id}/track-listen")
async def track_listen(
    episode_id: int, _user: Annotated[User, Depends(require_auth)]
) -> ListenResult:
    """Increment listen count for an episode."""
    ep_repo = EpisodeRepository()
    ep = ep_repo.get_by_id(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")

    ep_repo.increment_listen_count(episode_id)
    return {"status": "tracked", "episode_id": episode_id}
