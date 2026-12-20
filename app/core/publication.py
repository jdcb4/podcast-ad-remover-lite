"""Serialize feed snapshots across processes and replace complete XML atomically."""

import os
import tempfile
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import ParamSpec, TypeVar

from filelock import FileLock

from app.core.config import settings

Params = ParamSpec("Params")
Result = TypeVar("Result")


def serialized_feed(function: Callable[Params, Result]) -> Callable[Params, Result]:
    @wraps(function)
    def generate(*args: Params.args, **kwargs: Params.kwargs) -> Result:
        with FileLock(str(Path(settings.FEEDS_DIR) / ".publication.lock"), timeout=30):
            return function(*args, **kwargs)

    return generate


@serialized_feed
def remove_personal_feed(user_id: int) -> None:
    (Path(settings.FEEDS_DIR) / f"unified-user-{user_id}.xml").unlink(missing_ok=True)


def atomic_write(path: str, content: str) -> None:
    destination = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".feed-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
