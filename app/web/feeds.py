import asyncio
import logging
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.core.artifacts import artifact_path
from app.core.attempt_cache import read_transcript
from app.core.config import settings as runtime_settings
from app.core.provider_errors import PermanentProviderError
from app.core.reports import render_saved_report
from app.core.rss_gen import FeedSnapshot, MissingFeed, RSSGenerator, UnsafeFeed
from app.infra.accounts import user_exists
from app.infra.api_queries import episode_detail
from app.web.middleware import PodcastAccess, authenticate_feed, feed_challenge
from app.web.template_filters import format_duration
from app.web.views import (
    append_feed_access_to_enclosures,
    get_csp_nonce,
    sub_repo,
    templates,
)

logger = logging.getLogger(__name__)


router = APIRouter()


@router.get("/artwork/{subscription_id}.jpg")
# Feed XML cached by a client can still reference the pre-JPEG .png URL. Serving
# the current file under both paths keeps those clients from getting a 404.
@router.get("/artwork/{subscription_id}.png")
async def serve_watermarked_artwork(subscription_id: int) -> FileResponse:
    return await asyncio.to_thread(_artwork, subscription_id)


def _artwork(subscription_id: int) -> FileResponse:
    sub = sub_repo.get_by_id(subscription_id)
    if not sub or not sub.watermark_artwork or not sub.watermarked_image_path:
        raise HTTPException(status_code=404, detail="Artwork not found")

    path = Path(sub.watermarked_image_path).resolve()
    root = Path(runtime_settings.ARTWORK_DIR).resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(status_code=404, detail="Artwork not found")

    return FileResponse(
        path,
        media_type="image/jpeg" if path.suffix == ".jpg" else "image/png",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/episodes/{episode_id}/transcript")
def view_transcript(episode_id: int, request: Request) -> Response:
    row = episode_detail(episode_id)
    if row is None:
        raise HTTPException(404, "Episode not found")
    transcript_path = artifact_path(row, "transcript_path", "transcript.json")
    if not transcript_path:
        raise HTTPException(404, "Transcript file not found")
    try:
        data = read_transcript(Path(transcript_path))
    except PermanentProviderError:
        raise HTTPException(500, "Transcript unavailable") from None

    return templates.TemplateResponse(
        request=request,
        name="transcript.html",
        context={
            "csp_nonce": get_csp_nonce(request),
            "episode": row,
            "transcript_data": data,
            "format_duration": format_duration,
        },
    )


@router.get("/artifacts/transcript/{episode_id}")
def get_transcript_json(episode_id: int) -> FileResponse:

    row = episode_detail(episode_id)
    if row:
        path = artifact_path(row, "transcript_path", "transcript.json")
        if path:
            return FileResponse(path, media_type="application/json")

    raise HTTPException(404, "Transcript not found")


@router.get("/artifacts/report/{episode_id}")
def get_report(episode_id: int) -> Response:
    row = episode_detail(episode_id)
    if row:
        page = artifact_path(row, "report_path", "report.html")
        data = artifact_path(row, "ad_report_path", "report.json")
        if page and data and Path(page).parent == Path(data).parent:
            try:
                return HTMLResponse(
                    render_saved_report(episode_id, str(row["title"]), Path(data).read_bytes())
                )
            except (OSError, ValueError):
                logger.info("Serving archived HTML for episode %d", episode_id)
        if path := page or data:
            return FileResponse(path)

    raise HTTPException(404, "Report not found")


def _render(snapshot: FeedSnapshot, access: PodcastAccess) -> Response:
    xml = snapshot.xml
    if access.parameter:
        xml = append_feed_access_to_enclosures(xml, access.parameter, access.credential)
    return Response(
        content=xml,
        media_type="application/xml",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


def _unavailable(exc: Exception) -> HTTPException:
    # Never log raw metadata, credentials, SQL values or upstream URLs.
    reason = str(exc) if isinstance(exc, UnsafeFeed) else type(exc).__name__
    logger.error("RSS unavailable (%s)", reason)
    return HTTPException(503, "RSS publication unavailable")


@router.get("/feeds/{slug}.xml")
def get_individual_feed(slug: str, request: Request) -> Response:
    """Read a fresh snapshot, never cached XML from a previous publication policy."""
    access = getattr(request.state, "podcast_access", None)
    if not isinstance(access, PodcastAccess):
        access = authenticate_feed(request)
    if access is None:
        return feed_challenge()
    try:
        sub = sub_repo.get_by_slug(slug)
        if sub is None:
            raise HTTPException(404, "Feed not found")
        snapshot = RSSGenerator().individual_snapshot(sub.id)
        if snapshot is None:
            raise HTTPException(404, "Feed not found")
        return _render(snapshot, access)
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise _unavailable(exc) from None


@router.get("/feed/users/{user_id}/unified.xml")
@router.get("/feed/unified")
@router.get("/feed/unified.xml")
def get_unified_feed(request: Request, user_id: int | None = None) -> Response:
    if user_id is not None and not user_exists(user_id):
        raise HTTPException(404, "Feed not found")
    access = authenticate_feed(request)
    if access is None or (user_id is not None and access.parameter and access.user_id != user_id):
        return feed_challenge()
    try:
        snapshot = RSSGenerator().unified_snapshot(user_id)
        return _render(snapshot, access)
    except MissingFeed:
        raise HTTPException(404, "Feed not found") from None
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise _unavailable(exc) from None
