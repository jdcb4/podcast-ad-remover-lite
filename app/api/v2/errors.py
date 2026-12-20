"""Machine-readable public errors. Never reflect input, validator messages or SDK errors."""

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

PREFIX = "/api/v2"


class InvalidField(BaseModel):
    field: str
    code: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: list[InvalidField] = Field(default_factory=list[InvalidField])


class ApiError(BaseModel):
    error: ErrorDetail


_ERRORS = {
    400: ("bad_request", "Invalid input or unavailable source."),
    401: ("unauthenticated", "Provide a valid bearer token."),
    403: ("forbidden", "Insufficient permissions for this action."),
    404: ("not_found", "The API is disabled or the resource was not found."),
    405: ("method_not_allowed", "The method is not supported."),
    409: ("conflict", "The resource is unavailable for this action. Refresh and try again."),
    413: ("body_too_large", "Request body exceeds the permitted size."),
    415: ("unsupported_content_type", "Use application/json."),
    422: ("invalid_request", "Check the request against the API schema."),
    429: ("rate_limited", "Request limit exceeded. Observe the Retry-After header."),
    500: ("internal_error", "The request could not be completed."),
    503: ("unavailable", "The service or its storage is unavailable."),
}


def api_error(
    status_code: int,
    headers: Mapping[str, str] | None = None,
    fields: list[InvalidField] | None = None,
) -> JSONResponse:
    code, message = _ERRORS.get(status_code, _ERRORS[500])
    header_values = dict(headers or {})
    if status_code == 401:
        header_values.setdefault("WWW-Authenticate", "Bearer")
    payload = ApiError(error=ErrorDetail(code=code, message=message, fields=fields or []))
    return JSONResponse(payload.model_dump(), status_code=status_code, headers=header_values)


def validation_fields(errors: Sequence[Mapping[str, Any]]) -> list[InvalidField]:
    result: list[InvalidField] = []
    for e in errors[:20]:
        loc = e.get("loc", ())
        code = str(e.get("type", "invalid"))
        # Nested map keys and JSON syntax diagnostics may contain arbitrary user data.
        field = str(loc[1]) if len(loc) > 1 and isinstance(loc[1], str) else "request"
        if code == "extra_forbidden" or not field.isidentifier() or len(field) > 64:
            field = "request"
        result.append(
            InvalidField(field=field, code="unknown_field" if code == "extra_forbidden" else code)
        )
    return result


def error_docs() -> dict[int | str, dict[str, object]]:
    docs: dict[int | str, dict[str, object]] = {
        code: {"model": ApiError, "description": message} for code, (_, message) in _ERRORS.items()
    }
    docs[429]["headers"] = {
        "Retry-After": {
            "description": "Seconds until another attempt is allowed.",
            "schema": {"type": "integer"},
        }
    }
    return docs
