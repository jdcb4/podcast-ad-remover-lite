import asyncio
import logging
import os
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress

# Configure logging
from logging.handlers import RotatingFileHandler
from multiprocessing.process import BaseProcess
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api import audio_routes, subscriptions
from app.api.v2.router import router as ai_api_router
from app.core.config import is_default_session_secret, settings
from app.core.log_privacy import SafeFormatter
from app.core.scheduler import ProcessorThread
from app.core.url_utils import validate_http_url
from app.core.utils import DEFAULT_BASE_URL, get_app_base_url
from app.infra.admin_settings import initialize_public_url
from app.infra.database import init_db
from app.infra.settings_store import load_settings
from app.web import router as web_router
from app.web.auth import auth_middleware
from app.web.error_handlers import configure_error_handlers
from app.web.middleware import feed_auth_middleware
from app.web.security_headers import SecurityHeadersMiddleware

log_formatter = SafeFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
log_file = os.path.join(settings.DATA_DIR, "app.log")

file_handler = RotatingFileHandler(
    log_file, maxBytes=settings.LOG_MAX_BYTES, backupCount=settings.LOG_BACKUP_COUNT
)
file_handler.setFormatter(log_formatter)

stream_handler = logging.StreamHandler()
stream_handler.setFormatter(log_formatter)

# Root logger configuration
root_logger = logging.getLogger()
root_logger.setLevel(settings.LOG_LEVEL)
root_logger.addHandler(file_handler)
root_logger.addHandler(stream_handler)

# Capture uvicorn logs
for logger_name in ["uvicorn", "uvicorn.error", "uvicorn.access"]:
    server_logger = logging.getLogger(logger_name)
    server_logger.handlers = [file_handler, stream_handler]
    server_logger.propagate = False

logger = logging.getLogger(__name__)


def validate_startup_security_settings() -> None:
    """Fail closed when optional auth is enabled without a real session secret."""

    security_row = load_settings()
    if is_default_session_secret() and (
        security_row["auth_enabled"] or security_row["enable_feed_auth"]
    ):
        raise RuntimeError(
            "Set SESSION_SECRET_KEY before enabling dashboard or feed authentication"
        )


Worker = ProcessorThread | BaseProcess


def _spawn_worker() -> BaseProcess:
    import multiprocessing

    from app.core.scheduler import start_processor_process

    return multiprocessing.get_context("spawn").Process(
        target=start_processor_process, name="PodcastProcessor", daemon=True
    )


async def supervise_processor(app: FastAPI, factory: Callable[[], Worker]) -> None:
    """Restart a failed child with bounded backoff; the container remains observable."""
    delay = 5
    while True:
        await asyncio.sleep(delay)
        child: Worker = app.state.processor_process
        if child.is_alive():
            delay = 5
            continue
        child.join(timeout=0)
        logger.error("Processor stopped; restarting")
        replacement = factory()
        replacement.start()
        app.state.processor_process = replacement
        delay = min(60, delay * 2)


def _initialize_application() -> None:
    init_db()
    logger.info("Database initialized (%s bytes)", Path(settings.DB_PATH).stat().st_size)
    validate_startup_security_settings()
    saved = load_settings()
    if saved["app_external_url"]:
        return
    detected = get_app_base_url(saved)
    if not detected or detected == DEFAULT_BASE_URL:
        logger.info(
            "Public application URL is unset. Configure it in System Settings or set BASE_URL."
        )
        return
    validate_http_url(detected, allow_private=True)
    initialize_public_url(detected)
    logger.info("Configured public application URL")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    logger.info("Starting Podcast Ad Remover Lite...")
    await asyncio.to_thread(_initialize_application)

    from app.core.cuda_setup import startup as cuda_startup

    if not settings.CLOUD_AUDIO:
        cuda_startup()

    if settings.PROCESSOR_ENABLED:
        processor_factory: Callable[[], Worker] = (
            ProcessorThread
            if settings.PROCESSOR_IN_PROCESS and settings.CLOUD_AUDIO
            else _spawn_worker
        )
        p = processor_factory()
        p.start()
        app.state.processor_process = p
        app.state.processor_supervisor = asyncio.create_task(
            supervise_processor(app, processor_factory)
        )
        logger.info("Started background processor %s", p.name)
    else:
        logger.warning("Background processor is disabled by PROCESSOR_ENABLED=false")

    from app.core.media_storage import worker as storage_worker

    storage_task = asyncio.create_task(storage_worker())
    try:
        yield
    finally:
        storage_task.cancel()
        with suppress(asyncio.CancelledError):
            await storage_task
        # Clear lifespan-owned state so a later startup cannot inherit a dead child.
        supervisor = getattr(app.state, "processor_supervisor", None)
        if supervisor is not None:
            supervisor.cancel()
            try:
                await supervisor
            except asyncio.CancelledError:
                pass
            finally:
                del app.state.processor_supervisor
        logger.info("Shutting down...")
        child = getattr(app.state, "processor_process", None)
        if child is not None:
            logger.info("Stopping background processor...")
            if isinstance(child, ProcessorThread):
                child.request_stop()
                await asyncio.to_thread(child.join, timeout=5)
                if child.is_alive():
                    logger.warning("Worker is still draining pending I/O at shutdown")
            else:
                child.terminate()
                await asyncio.to_thread(child.join, timeout=5)
            del app.state.processor_process


app = FastAPI(
    title="Podcast Ad Remover Lite",
    lifespan=lifespan,
    debug=settings.ENVIRONMENT != "production",  # Disable debug in production
    docs_url="/api/docs"
    if settings.ENVIRONMENT != "production"
    else None,  # Hide docs in production
    redoc_url="/api/redoc"
    if settings.ENVIRONMENT != "production"
    else None,  # Hide redoc in production
)

# Add middleware (order matters - added in reverse of execution order)
# Execution order: SecurityHeadersMiddleware -> SessionMiddleware -> auth_middleware -> feed_auth_middleware
app.middleware("http")(feed_auth_middleware)
app.middleware("http")(auth_middleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SESSION_SECRET_KEY,
    max_age=30 * 24 * 60 * 60,  # 30 days in seconds
    session_cookie="session",
    same_site="lax",  # Prevents CSRF while allowing external navigation
    https_only=settings.COOKIE_SECURE,
)
app.add_middleware(SecurityHeadersMiddleware)

# Configure custom error handlers to prevent information disclosure

configure_error_handlers(app)

app.include_router(subscriptions.router, prefix="/api")
app.include_router(ai_api_router, prefix="/api/v2")
app.include_router(audio_routes.router)  # Dynamic audio serving with listen tracking
app.include_router(web_router.router)

# Mount static files
# Serve only regenerated feeds through the authenticated feed routes.
# Audio is served dynamically via audio_routes for listen tracking
# Mount general static files (css, js, images)
app.mount("/static", StaticFiles(directory="app/web/static"), name="static")


@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def crawler_policy() -> str:
    return "User-agent: Meta-WebIndexer\nDisallow: /audio/\n"


@app.get("/health")
def health() -> JSONResponse:
    """The global settings check already verifies SQLite before this handler runs."""
    from app.core.worker_health import worker_status

    try:
        worker = worker_status()
        child = getattr(app.state, "processor_process", None)
        healthy = worker["state"] == "disabled" or (
            worker["state"] == "healthy" and (child is None or child.is_alive())
        )
        return JSONResponse(
            {"status": "healthy" if healthy else "degraded"}, status_code=200 if healthy else 503
        )
    except Exception:
        logger.exception("Health check failed")
        return JSONResponse({"status": "unavailable"}, status_code=503)
