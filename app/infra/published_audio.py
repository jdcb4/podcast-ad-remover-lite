"""Decide which logical paths are published independently of the storage volume."""

import json
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from app.core.config import settings
from app.core.feed_privacy import is_safe_guid
from app.core.media_storage import safe_path
from app.infra.database import get_db_connection

AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
}


def valid_audio_key(key: str, *, published_guid: str | None = None) -> bool:
    """Share path rules between the RSS publisher and the audio reader."""
    path = PurePosixPath(key)
    parts = path.parts
    if path.as_posix() != key or path.is_absolute() or len(parts) not in {2, 3, 4}:
        return False
    if path.suffix.lower() not in AUDIO_TYPES or path.name.lower().startswith(
        ("original.", "working.", "source.", ".")
    ):
        return False
    # Pre-attempt paths could be derived from URLs by converting '/' to '_'.
    # Never publish a query or a source URL as part of an enclosure filename.
    if (
        published_guid
        and re.fullmatch(
            r"https?://traffic\.libsyn\.com/(?:[A-Za-z0-9_-]+/){1,2}[A-Za-z0-9_-]+\.mp3",
            published_guid,
        )
        and re.fullmatch(r"[a-zA-Z0-9_-]+", parts[0])
        and parts[1:] == (published_guid.replace("/", "_"), "processed.mp3")
    ):
        return True
    if any(
        part == ".." or re.search(r"[?#\\\x00-\x1f]|https?:(?:__|//)", unquote(part), re.I)
        for part in parts
    ):
        return False
    if len(parts) == 4:
        return bool(
            re.fullmatch(r"episode-[1-9][0-9]*", parts[1])
            and re.fullmatch(r"attempt-[\w-]+", parts[2])
            and parts[3] == "processed.mp3"
        )
    return True


def _revision_owner(path: Path) -> int | None:
    # Stage files can already be mapped to a separate volume before the DB commit.
    # Only the committed pointer or a matching publication marker proves publication.
    if path.name != "processed.mp3" or not path.parent.name.startswith("attempt-"):
        return None
    marker = path.with_name("published.json")
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 1024:
        return None
    try:
        data: object = json.loads(marker.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    match data:
        case {"episode_id": int(owner)} if not isinstance(owner, bool) and owner > 0:
            return owner if path.parent.parent.name == f"episode-{owner}" else None
        case _:
            return None


def published_episode_id(key: str) -> int | None:
    path = safe_path(settings.PODCASTS_DIR, key)
    parts = path.relative_to(Path(settings.PODCASTS_DIR).absolute()).parts
    ordinary_key = valid_audio_key(key)
    if not ordinary_key and (len(parts) != 3 or parts[-1] != "processed.mp3"):
        return None
    with get_db_connection() as conn:
        # A previously published output remains current during reprocessing. A crash
        # between commit and marker creation must not interrupt playback.
        row = conn.execute(
            """SELECT e.id,e.guid,e.published_guid,e.original_url,s.feed_url
               FROM episodes e JOIN subscriptions s ON s.id=e.subscription_id
               WHERE e.local_filename=? AND s.slug=? AND s.deletion_status IS NULL
                 AND e.status!='ignored'""",
            (str(path), parts[0]),
        ).fetchone()
        if not ordinary_key:
            if not row:
                return None
            guid = row["published_guid"] or row["guid"]
            if not valid_audio_key(key, published_guid=guid) or not is_safe_guid(
                guid, source_urls=(row["original_url"], row["feed_url"])
            ):
                return None
        if row and (len(parts) != 4 or parts[1] == f"episode-{row['id']}"):
            return int(row["id"])
        if len(parts) == 3 and parts[2] == "processed.mp3":
            # Pre-attempt output was keyed by a lossy conversion of the GUID.
            # Reject ambiguous matches, including historical collisions.
            matches = conn.execute(
                """SELECT e.id,e.status,e.local_filename
                   FROM episodes e JOIN subscriptions s ON s.id=e.subscription_id
                   WHERE s.slug=? AND s.deletion_status IS NULL
                        AND replace(replace(e.guid, '/', '_'), ' ', '_')=? LIMIT 2""",
                (parts[0], parts[1]),
            ).fetchall()
            if (
                len(matches) == 1
                and matches[0]["local_filename"]
                and matches[0]["status"] != "ignored"
            ):
                return int(matches[0]["id"])
            return None
        if len(parts) != 4:
            return None
        owner = _revision_owner(path)
        if owner is None:
            return None
        row = conn.execute(
            """SELECT e.id FROM episodes e JOIN subscriptions s ON s.id=e.subscription_id
               WHERE e.id=? AND s.slug=? AND s.deletion_status IS NULL
                 AND e.local_filename IS NOT NULL AND e.status!='ignored'""",
            (owner, parts[0]),
        ).fetchone()
        return owner if row else None
