"""
Custom error handlers to prevent information disclosure.
Provides generic error pages without exposing system details.
"""

import logging
import os

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from starlette.responses import Response

from app.api.v2.errors import PREFIX, api_error, validation_fields
from app.core.queue_status import QueueUnavailable
from app.infra.settings_store import SettingsUnavailable
from app.web.static_assets import configure_static_asset_versioning

logger = logging.getLogger(__name__)

# Templates for error pages
TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates")
templates = Jinja2Templates(directory=TEMPLATE_DIR)
configure_static_asset_versioning(templates)


async def generic_error_handler(request: Request, exc: Exception) -> Response:
    """
    Generic error handler that prevents information disclosure.

    - Logs detailed error server-side
    - Returns user-friendly error page without system details
    - Does not expose stack traces or file paths
    """
    # Validation and provider errors may contain credentials, even in tracebacks.
    logger.error("Unhandled %s during %s request", type(exc).__name__, request.method)
    if request.url.path.startswith(PREFIX + "/"):
        return api_error(500)

    # Return generic error page to user
    # Accept both HTML and JSON requests
    accept_header = request.headers.get("accept", "")

    if "application/json" in accept_header:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": "Internal Server Error",
                "message": "An unexpected error occurred. Please try again later.",
            },
        )

    # Return HTML error page
    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "status_code": 500,
            "title": "Internal Server Error",
            "message": "An unexpected error occurred. Please try again later.",
        },
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


async def not_found_handler(request: Request, _exc: Exception) -> Response:
    """Handle 404 Not Found errors with custom page."""
    logger.warning(f"404 Not Found: {request.url.path}")

    accept_header = request.headers.get("accept", "")

    if "application/json" in accept_header:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": "Not Found", "message": "The requested resource was not found."},
        )

    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "status_code": 404,
            "title": "Page Not Found",
            "message": "The page you're looking for doesn't exist.",
        },
        status_code=status.HTTP_404_NOT_FOUND,
    )


async def forbidden_handler(request: Request, _exc: Exception) -> Response:
    """Handle 403 Forbidden errors."""
    logger.warning(
        f"403 Forbidden: {request.url.path} from {request.client.host if request.client else 'unknown'}"
    )

    accept_header = request.headers.get("accept", "")

    if "application/json" in accept_header:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={
                "error": "Forbidden",
                "message": "You don't have permission to access this resource.",
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "status_code": 403,
            "title": "Access Denied",
            "message": "You don't have permission to access this resource.",
        },
        status_code=status.HTTP_403_FORBIDDEN,
    )


async def unauthorized_handler(request: Request, _exc: Exception) -> Response:
    """Handle 401 Unauthorized errors."""
    logger.warning(
        f"401 Unauthorized: {request.url.path} from {request.client.host if request.client else 'unknown'}"
    )

    accept_header = request.headers.get("accept", "")

    if "application/json" in accept_header:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={
                "error": "Unauthorized",
                "message": "Authentication is required to access this resource.",
            },
        )

    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={
            "status_code": 401,
            "title": "Authentication Required",
            "message": "Please log in to access this resource.",
        },
        status_code=status.HTTP_401_UNAUTHORIZED,
    )


def configure_error_handlers(app: FastAPI) -> None:
    """
    Configure custom error handlers for the FastAPI application.

    This prevents information disclosure by:
    - Hiding stack traces from users
    - Providing generic error messages
    - Logging detailed errors server-side only
    - Not exposing framework/library versions
    """
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(QueueUnavailable)
    async def queue_unavailable(request: Request, _exc: QueueUnavailable) -> Response:
        if request.url.path.startswith(PREFIX + "/"):
            return api_error(503)
        return JSONResponse({"message": "Queue unavailable."}, status_code=503)

    @app.exception_handler(SettingsUnavailable)
    async def unavailable(request: Request, _exc: SettingsUnavailable) -> Response:
        if request.url.path.startswith(PREFIX + "/"):
            return api_error(503)
        return JSONResponse({"message": "Settings unavailable."}, status_code=503)

    # Handle validation errors (400)
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> Response:
        logger.warning("Validation error during %s request", request.method)
        if request.url.path.startswith(PREFIX + "/"):
            return api_error(422, fields=validation_fields(exc.errors()))
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": "Bad Request", "message": "The request data is invalid."},
        )

    # Handle HTTP exceptions
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
        if request.url.path.startswith(PREFIX + "/"):
            return api_error(exc.status_code, exc.headers)
        if exc.status_code == 404:
            return await not_found_handler(request, exc)
        if exc.status_code == 403:
            return await forbidden_handler(request, exc)
        if exc.status_code == 401:
            return await unauthorized_handler(request, exc)

        # Generic handler for other HTTP errors
        accept_header = request.headers.get("accept", "")

        if "application/json" in accept_header:
            return JSONResponse(
                status_code=exc.status_code,
                content={
                    "error": exc.detail,
                    "message": exc.detail,
                },
            )

        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={
                "status_code": exc.status_code,
                "title": f"Error {exc.status_code}",
                "message": exc.detail,
            },
            status_code=exc.status_code,
        )

    # Handle all other exceptions
    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> Response:
        return await generic_error_handler(request, exc)
