"""Guard and remove podcast storage paths for processor maintenance."""

import logging
import os
import shutil
from pathlib import Path
from sqlite3 import Connection
from time import time

from app.core.config import settings

logger = logging.getLogger(__name__)


def remove_episode_directory(episode_dir: str, action: str, conn: Connection | None = None) -> bool:
    """Remove an episode directory only if it is contained by PODCASTS_DIR."""
    requested = Path(episode_dir).absolute()
    target = requested.resolve()
    podcasts_root = Path(settings.PODCASTS_DIR).resolve()

    try:
        relative = target.relative_to(podcasts_root)
    except ValueError:
        logger.error(f"Refusing to {action} outside podcast storage: {target}")
        return False

    if len(relative.parts) != 2 or requested != target:
        logger.error("Refusing to %s an aliased or non-episode path: %s", action, requested)
        return False

    from app.core.media_storage import delete_media

    if conn is None:
        from app.infra.database import get_db_connection

        with get_db_connection() as db:
            db.execute("BEGIN IMMEDIATE")
            delete_media(relative.as_posix(), db)
            db.commit()
    else:
        delete_media(relative.as_posix(), conn)
    if not target.exists():
        return True
    if not target.is_dir():
        logger.warning(f"Refusing to {action} non-directory episode path: {target}")
        return False

    shutil.rmtree(target)
    logger.info(f"{action.capitalize()} episode directory: {target}")
    return True


def remove_subscription_directory(subscription_slug: str) -> bool:
    """Idempotently remove one subscription directory within podcast storage."""
    podcasts_root = Path(settings.PODCASTS_DIR).resolve()
    target = (podcasts_root / subscription_slug).resolve()
    try:
        relative = target.relative_to(podcasts_root)
    except ValueError:
        logger.error(f"Refusing to delete subscription outside podcast storage: {target}")
        return False
    if len(relative.parts) != 1 or (podcasts_root / subscription_slug).absolute() != target:
        logger.error(f"Refusing to delete podcast storage root: {target}")
        return False
    from app.core.media_storage import delete_media
    from app.infra.database import get_db_connection

    with get_db_connection() as db:
        db.execute("BEGIN IMMEDIATE")
        delete_media(relative.as_posix(), db)
        db.commit()
    if not target.exists():
        return True
    if not target.is_dir():
        logger.warning(f"Refusing to delete non-directory subscription path: {target}")
        return False
    shutil.rmtree(target)
    logger.info(f"Deleted subscription directory: {target}")
    return True


def cleanup_stale_temporary_files(max_age_hours: int = 24) -> int:
    """Remove stale processor temp files that are safe to recreate."""
    podcasts_root = Path(settings.PODCASTS_DIR).resolve()
    if not podcasts_root.exists():
        return 0

    cutoff = time() - (max_age_hours * 60 * 60)
    removed = 0
    for path in podcasts_root.rglob("*"):
        if not path.is_file():
            continue
        if not (path.name.endswith(".part") or path.name.endswith(".tmp.mp3")):
            continue
        try:
            path.relative_to(podcasts_root)
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            removed += 1
        except OSError as e:
            logger.warning(f"Failed to remove stale temporary file {path}: {e}")
        except ValueError:
            logger.warning(f"Refusing to remove temporary file outside podcast storage: {path}")
    return removed


def remove_file_if_exists(path: str, action: str) -> None:
    """Remove a single file and log failures without masking the original error."""
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError as e:
        logger.warning(f"Failed to remove {action} file {path}: {e}")
