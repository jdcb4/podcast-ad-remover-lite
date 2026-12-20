"""Restrict feed network access independently of provider connections.

A user may initiate private discovery only as an administrator. Scheduled downloads
also need a stored subscription grant. Worker tasks must not inherit administrative
privileges from the request that happened to wake the scheduler.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import settings

_actor = ContextVar[bool | None]("feed_actor_admin", default=None)


@contextmanager
def private_access(administrator: bool) -> Generator[None]:
    token = _actor.set(administrator is True)
    try:
        yield
    finally:
        _actor.reset(token)


def private_allowed() -> bool:
    return settings.ALLOW_PRIVATE_FEEDS and _actor.get() is True


@contextmanager
def subscription_access(trusted: bool) -> Generator[None]:
    """A user request can narrow, never widen, the stored network grant."""
    with private_access(trusted is True and _actor.get() is not False):
        yield
