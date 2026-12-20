"""
Dynamic audio serving routes with listen tracking.
Replaces static file serving to track downloads from podcast apps.
"""

import hashlib
import logging
import re
import sqlite3
import time
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.infra.published_audio import AUDIO_TYPES, published_episode_id
from app.infra.repository import EpisodeRepository
from app.web.auth_utils import get_client_ip

router = APIRouter()
logger = logging.getLogger(__name__)

# In-memory cache for deduplication (IP+episode -> last_access_time)
# Key: hash(IP + episode_id), Value: timestamp
_listen_lock = Lock()
_listen_cache: dict[str, float] = {}
DEDUPE_WINDOW_SECONDS = 2 * 60 * 60  # 2 hours


def _get_cache_key(ip: str, episode_id: int) -> str:
    """Generate a cache key for deduplication."""
    return hashlib.md5(f"{ip}:{episode_id}".encode()).hexdigest()


def _should_count_listen(ip: str, episode_id: int) -> bool:
    """Check if this request should count as a new listen (deduplication)."""
    with _listen_lock:
        cache_key = _get_cache_key(ip, episode_id)
        now = time.time()

        # Clean old entries (prevent memory leak)
        expired = [k for k, v in _listen_cache.items() if now - v > DEDUPE_WINDOW_SECONDS]
        for k in expired:
            del _listen_cache[k]

        # Check if already counted recently
        if cache_key in _listen_cache:
            last_access = _listen_cache[cache_key]
            if now - last_access < DEDUPE_WINDOW_SECONDS:
                return False

        _listen_cache[cache_key] = now
        return True


def _is_first_byte_request(request: Request) -> bool:
    """Check if this is the first request for the file (not a mid-stream Range request)."""
    range_header = request.headers.get("Range", "")
    if not range_header:
        return True  # No Range header = full file request

    # Invalid/suffix/multipart ranges are left to FileResponse's HTTP parser.
    match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header.strip())
    if not match:
        return False
    start = match.group(1)
    return not start.strip("0")


def _resolve_audio_file_path(path: str) -> Path:
    """Resolve an audio request path and require it to stay inside PODCASTS_DIR."""
    from app.core.media_storage import StorageUnavailable, resolve

    try:
        file_path = resolve(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Access denied") from exc
    except (OSError, StorageUnavailable, sqlite3.Error) as exc:
        raise HTTPException(
            status_code=503, detail="Media storage unavailable; check the configured mount"
        ) from exc

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Not a file")

    return file_path


@router.get("/audio/{path:path}")
def serve_audio(path: str, request: Request, download: bool = False) -> FileResponse:
    """Serve only committed audio, including previously published immutable revisions."""
    try:
        episode_id = published_episode_id(path)
    except ValueError as exc:
        raise HTTPException(403, "Access denied") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "Publication status unavailable") from exc
    if episode_id is None:
        raise HTTPException(404, "Published audio not found")
    file_path = _resolve_audio_file_path(path)
    if _is_first_byte_request(request) and _should_count_listen(get_client_ip(request), episode_id):
        try:
            EpisodeRepository().increment_listen_count(episode_id)
        except sqlite3.Error:
            logger.warning("Listen tracking unavailable for episode %d", episode_id)
    media_type = AUDIO_TYPES[file_path.suffix.lower()]
    # Use FileResponse which handles Range requests automatically
    return FileResponse(
        path=file_path,
        media_type=media_type,
        filename=file_path.name,
        content_disposition_type="attachment" if download else "inline",
    )
