"""Shared, permission-checked web/API transport for reviewed podcast actions."""

import asyncio
from collections.abc import Callable
from typing import Annotated, Literal, ParamSpec, TypeVar

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.v2.dependencies import ScopeCheck
from app.api.v2.schemas import ApiInput, ApiPrincipal, Projection
from app.core import podcast_operations as service
from app.core.models import User
from app.core.permissions import can_manage_subscription
from app.infra.repository import SubscriptionRepository
from app.web.auth import require_auth
from app.web.podcast_import import require_import_origin


class PreviewRequest(ApiInput):
    kind: Literal["feed", "archive"]
    url: str | None = Field(default=None, max_length=4096)


class ConfirmRequest(ApiInput):
    preview_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    choices: dict[str, Annotated[int, Field(gt=0, le=2**63 - 1)] | None] = Field(
        default_factory=dict, max_length=10000
    )


class BatchRequest(ApiInput):
    action: Literal["pause", "resume", "cancel"]


class EntrySummary(Projection):
    title: str
    pub_date: str | None
    duration: int
    file_size: int


class PreviewItem(BaseModel):
    reference: str
    entry: EntrySummary
    episode_id: int | None
    status: Literal["eligible", "completed", "active", "excluded"]
    candidates: list[int]


class Candidate(Projection):
    id: int
    title: str
    pub_date: str | None


class PublicPreview(BaseModel):
    preview_id: str
    kind: str
    items: list[PreviewItem]
    total: int
    counts: dict[str, int]
    existing_episodes: list[Candidate]


class ArchiveBatch(Projection):
    id: int
    subscription_id: int
    status: Literal["completed", "cancelled", "active", "paused"]
    created_at: str
    counts: dict[str, int]


class Action(BaseModel):
    status: Literal["ok"]


def authorize(subscription_id: int, user: User | ApiPrincipal) -> None:
    sub = SubscriptionRepository().get_by_id(subscription_id)
    if not sub:
        raise HTTPException(404, "Podcast not found")
    permitted = can_manage_subscription(user, sub)
    if isinstance(user, ApiPrincipal):
        permitted = user.is_admin or user.user_id is None or sub.owner_user_id == user.user_id
    if not permitted:
        raise HTTPException(403, "Only the owner or an administrator can manage this podcast.")


P = ParamSpec("P")
T = TypeVar("T")


async def call(function: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def routes(api: bool = False, router: APIRouter | None = None) -> APIRouter:
    router = (
        router
        if router is not None
        else APIRouter(dependencies=[] if api else [Depends(require_import_origin)])
    )
    auth = ScopeCheck(["write"]) if api else require_auth

    @router.post(
        "/subscriptions/{subscription_id}/operations/preview",
        response_model=PublicPreview if api else service.Preview,
    )
    async def preview(
        subscription_id: int,
        payload: PreviewRequest,
        user: Annotated[User | ApiPrincipal, Depends(auth)],
    ) -> service.Preview | PublicPreview:
        authorize(subscription_id, user)
        result = await call(service.preview, subscription_id, payload.kind, payload.url)
        if not api:
            return result
        return PublicPreview(
            preview_id=result["preview_id"],
            kind=result["kind"],
            total=result["total"],
            counts=result["counts"],
            items=[
                PreviewItem(
                    reference=str(index),
                    entry=EntrySummary.model_validate(item["entry"]),
                    episode_id=item["episode_id"],
                    status=item["status"],
                    candidates=item["candidates"],
                )
                for index, item in enumerate(result["items"])
            ],
            existing_episodes=[
                Candidate.model_validate(row) for row in result["existing_episodes"]
            ],
        )

    @router.post("/subscriptions/{subscription_id}/operations/confirm")
    async def confirm(
        subscription_id: int,
        payload: ConfirmRequest,
        user: Annotated[User | ApiPrincipal, Depends(auth)],
    ) -> service.Confirmation:
        authorize(subscription_id, user)
        return await call(
            service.confirm, subscription_id, payload.preview_id, payload.choices, by_index=api
        )

    @router.get("/subscriptions/{subscription_id}/archive-batches")
    async def batches(
        subscription_id: int, user: Annotated[User | ApiPrincipal, Depends(auth)]
    ) -> list[ArchiveBatch]:
        authorize(subscription_id, user)
        return [
            ArchiveBatch.model_validate(row) for row in await call(service.batches, subscription_id)
        ]

    @router.post("/subscriptions/{subscription_id}/archive-batches/{batch_id}")
    async def control(
        subscription_id: int,
        batch_id: int,
        payload: BatchRequest,
        user: Annotated[User | ApiPrincipal, Depends(auth)],
    ) -> Action:
        authorize(subscription_id, user)
        return Action.model_validate(
            await call(service.control, subscription_id, batch_id, payload.action)
        )

    return router


router = routes()
