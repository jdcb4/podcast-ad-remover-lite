"""Authenticate podcast clients separately from browser sessions."""

import asyncio
import base64
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from fastapi import Request
from fastapi.responses import Response

from app.infra.accounts import credentials as account_credentials
from app.infra.tokens import FeedTokenRepository
from app.web.auth_utils import verify_feed_password, verify_password


@dataclass(frozen=True)
class PodcastAccess:
    user_id: int | None = None
    parameter: Literal["token", "auth"] | None = None
    credential: str = field(default="", repr=False)


def _credentials(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("Authorization", "")
    method, _, encoded = header.partition(" ")
    if method.lower() != "basic":
        encoded = request.query_params.get("auth", "")
    if not encoded:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True).decode("utf-8")
    except ValueError:
        return None
    username, separator, password = raw.partition(":")
    if not username or not separator or not password:
        return None
    return username, password


def authenticate_feed(request: Request) -> PodcastAccess | None:
    from app.core.utils import get_global_settings

    settings = get_global_settings()
    if not settings.get("enable_feed_auth"):
        return PodcastAccess()

    token = request.query_params.get("token")
    if token:
        principal = FeedTokenRepository().authenticate(token)
        if principal:
            return PodcastAccess(principal.user_id, "token", token)

    credentials = _credentials(request)
    if credentials is None:
        return None
    username, password = credentials
    user_id = None
    if settings.get("auth_enabled"):
        account = account_credentials(username)
        if account is None or not verify_password(password, account.password_hash):
            return None
        user_id = account.id
    elif username != settings.get("feed_auth_username") or not verify_feed_password(
        password, settings.get("feed_auth_password")
    ):
        return None
    encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
    return PodcastAccess(user_id, "auth", encoded)


def feed_challenge() -> Response:
    return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Podcast Feeds"'})


async def feed_auth_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if request.url.path.startswith(("/feeds/", "/audio/")):
        access = await asyncio.to_thread(authenticate_feed, request)
        if access is None:
            return feed_challenge()
        request.state.podcast_access = access
    return await call_next(request)
