import logging
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.core.artifacts import artifact_path
from app.core.config import settings as runtime_settings
from app.infra.database import get_db_connection
from app.infra.repository import SubscriptionRepository
from app.web.auth_utils import (
    verify_feed_password,
)
from app.web.template_filters import format_duration

logger = logging.getLogger(__name__)

from app.core.utils import get_global_settings
from app.web.views import (
    _append_feed_access_to_enclosures,
    feed_token_repo,
    get_csp_nonce,
    sub_repo,
    templates,
)

router = APIRouter()


@router.get("/artwork/{subscription_id}.jpg")
# Feed XML cached by a client can still reference the pre-JPEG .png URL. Serving
# the current file under both paths keeps those clients from getting a 404.
@router.get("/artwork/{subscription_id}.png")
async def serve_watermarked_artwork(subscription_id: int):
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


@router.get("/episodes/{id}/transcript")
async def view_transcript(id: int, request: Request):
    import json

    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        row = conn.execute(
            """SELECT e.id, e.title, e.pub_date, e.duration, e.guid, s.slug as subscription_slug, e.transcript_path 
               FROM episodes e 
               JOIN subscriptions s ON e.subscription_id = s.id 
               WHERE e.id = ?""",
            (id,),
        ).fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Episode not found")

        transcript_path = artifact_path(dict(row), "transcript_path", "transcript.json")
        if not transcript_path or not os.path.exists(transcript_path):
            raise HTTPException(status_code=404, detail="Transcript file not found")

        try:
            with open(transcript_path, "r") as f:
                data = json.load(f)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Error reading transcript: {str(e)}")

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


@router.get("/artifacts/transcript/{id}")
async def get_transcript_json(id: int):
    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        row = conn.execute(
            """SELECT e.guid, s.slug, e.transcript_path 
               FROM episodes e 
               JOIN subscriptions s ON e.subscription_id = s.id 
               WHERE e.id = ?""",
            (id,),
        ).fetchone()

        if row:
            path = artifact_path(dict(row), "transcript_path", "transcript.json")
            if path:
                return FileResponse(path, media_type="application/json")

    raise HTTPException(status_code=404, detail="Transcript not found")


@router.get("/artifacts/report/{id}")
async def get_report(id: int):
    from app.infra.database import get_db_connection

    with get_db_connection() as conn:
        row = conn.execute(
            """SELECT e.guid, s.slug, e.report_path, e.ad_report_path 
               FROM episodes e 
               JOIN subscriptions s ON e.subscription_id = s.id 
               WHERE e.id = ?""",
            (id,),
        ).fetchone()

        if row:
            for column, name in [("report_path", "report.html"), ("ad_report_path", "report.json")]:
                path = artifact_path(dict(row), column, name)
                if path:
                    return FileResponse(path)

    raise HTTPException(status_code=404, detail="Report not found")


@router.get("/feeds/{slug}.xml")
async def get_individual_feed(slug: str, request: Request):
    """Serve individual podcast RSS feed with optional token injection for audio URLs."""
    import base64

    from fastapi.responses import FileResponse, Response

    from app.core.config import settings as app_settings
    from app.core.rss_gen import RSSGenerator

    sub_repo = SubscriptionRepository()
    sub = sub_repo.get_by_slug(slug)
    if not sub:
        raise HTTPException(status_code=404, detail="Feed not found")

    file_path = os.path.join(app_settings.FEEDS_DIR, f"{slug}.xml")
    if not os.path.exists(file_path):
        gen = RSSGenerator()
        gen.generate_feed(sub.id)

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Feed generation failed")

    # Check if we should inject auth tokens
    settings = get_global_settings()
    auth_enabled_val = settings.get("enable_feed_auth")
    is_auth_enabled = (
        str(auth_enabled_val).lower() in ("1", "true", "yes", "on")
        if auth_enabled_val is not None
        else False
    )

    # Extract credentials from request (header or legacy query param), or preferred bearer token.
    username = None
    password = None
    audio_token = None
    request_token = request.query_params.get("token")
    if request_token and feed_token_repo.validate(request_token):
        audio_token = request_token

    auth_header = request.headers.get("Authorization")
    if not audio_token and auth_header and auth_header.startswith("Basic "):
        try:
            encoded = auth_header.split(" ")[1]
            decoded = base64.b64decode(encoded).decode("utf-8")
            username, password = decoded.split(":", 1)
        except:
            pass
    elif not audio_token:
        auth_param = request.query_params.get("auth")
        if auth_param:
            try:
                decoded = base64.b64decode(auth_param).decode("utf-8")
                username, password = decoded.split(":", 1)
            except:
                pass

    # Set no-cache headers
    cache_headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }

    # If auth is enabled and we have token/credentials, inject access into audio URLs.
    if is_auth_enabled and (audio_token or (username and password)):
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                xml_content = f.read()

            if not audio_token:
                audio_token = base64.b64encode(f"{username}:{password}".encode()).decode()
                param_name = "auth"
            else:
                param_name = "token"

            xml_content = _append_feed_access_to_enclosures(xml_content, param_name, audio_token)

            return Response(
                content=xml_content, media_type="application/xml", headers=cache_headers
            )
        except Exception as e:
            logger.error(f"Error injecting auth into feed {slug}: {e}")

    return FileResponse(file_path, media_type="application/xml", headers=cache_headers)


@router.get("/feed/users/{user_id}/unified.xml")
@router.get("/feed/unified")
@router.get("/feed/unified.xml")
async def get_unified_feed(request: Request, user_id: int | None = None):
    """Serve the unified RSS feed with optional authentication."""
    # Check Auth if enabled
    settings = get_global_settings()
    auth_enabled_val = settings.get("enable_feed_auth")
    is_auth_enabled = (
        str(auth_enabled_val).lower() in ("1", "true", "yes", "on")
        if auth_enabled_val is not None
        else False
    )

    if user_id is not None:
        with get_db_connection() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise HTTPException(404, "Feed not found")
    if is_auth_enabled:
        # Check preferred bearer token, Basic Auth header, or legacy auth query param.
        import base64

        auth_header = request.headers.get("Authorization")
        auth_token = request.query_params.get("auth")
        feed_token = request.query_params.get("token")
        authorized = False
        username = None
        password = None
        audio_token = None
        authenticated_user_id = None

        if feed_token and feed_token_repo.validate(feed_token):
            authorized = True
            audio_token = feed_token
            with get_db_connection() as conn:
                authenticated_user_id = conn.execute(
                    "SELECT user_id FROM feed_tokens WHERE token_hash=? AND revoked_at IS NULL",
                    (feed_token_repo.hash_token(feed_token),),
                ).fetchone()[0]

        encoded_creds = None
        if not authorized and auth_header and auth_header.startswith("Basic "):
            encoded_creds = auth_header.split(" ")[1]
        elif not authorized and auth_token:
            encoded_creds = auth_token

        if encoded_creds:
            try:
                decoded_creds = base64.b64decode(encoded_creds).decode("utf-8")
                username, password = decoded_creds.split(":", 1)

                if settings.get("auth_enabled"):
                    # Validate against app users
                    from app.web.auth_utils import verify_password

                    with get_db_connection() as conn:
                        user_row = conn.execute(
                            "SELECT id, password_hash FROM users WHERE username = ?", (username,)
                        ).fetchone()
                        if user_row and verify_password(password, user_row["password_hash"]):
                            authorized = True
                            authenticated_user_id = user_row["id"]
                else:
                    # Validate against standalone settings
                    expected_user = settings.get("feed_auth_username")
                    expected_pass = settings.get("feed_auth_password")
                    if username == expected_user and verify_feed_password(password, expected_pass):
                        authorized = True
            except Exception:
                pass

        if user_id is not None and authenticated_user_id != user_id:
            authorized = False
        if not authorized:
            headers = {"WWW-Authenticate": 'Basic realm="Podcast Ad Remover"'}
            raise HTTPException(status_code=401, detail="Unauthorized", headers=headers)

    from fastapi.responses import FileResponse

    from app.core.config import settings as app_settings

    file_path = os.path.join(
        app_settings.FEEDS_DIR, "unified.xml" if user_id is None else f"unified-user-{user_id}.xml"
    )
    if user_id is not None or not os.path.exists(file_path):
        # Generate on demand if missing
        from app.core.rss_gen import RSSGenerator

        gen = RSSGenerator()
        gen.generate_unified_feed(user_id=user_id)

    # Set no-cache headers
    cache_headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, proxy-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }

    # If auth is enabled, inject credentials into the XML on the fly
    if is_auth_enabled and authorized:
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                xml_content = f.read()

            # Inject feed access into enclosure URLs so podcast clients can download audio.
            if audio_token or (username and password):
                if audio_token:
                    token_param = "token"
                    token_value = audio_token
                else:
                    token_param = "auth"
                    token_value = base64.b64encode(f"{username}:{password}".encode()).decode()

                xml_content = _append_feed_access_to_enclosures(
                    xml_content, token_param, token_value
                )

            return Response(
                content=xml_content, media_type="application/xml", headers=cache_headers
            )
        except Exception as e:
            logger.error(f"Error injecting credentials into unified feed: {e}")
            # Fallback to static file if injection fails

    return FileResponse(file_path, media_type="application/xml", headers=cache_headers)
