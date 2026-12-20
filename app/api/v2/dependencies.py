import logging
from collections.abc import AsyncIterator, Iterable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.api.v2.schemas import ApiPrincipal
from app.infra.api_queries import ApiSettings, get_api_settings
from app.infra.repository import ApiRateLimitRepository, ApiTokenRepository
from app.web.auth_utils import get_client_ip

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(auto_error=False)
token_repo = ApiTokenRepository()
rate_repo = ApiRateLimitRepository()


class TokenRow(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    id: int
    token_prefix: str
    name: str
    scopes: str
    user_id: int | None
    username: str | None
    is_admin: int = Field(ge=0, le=1)
    requests_per_minute: int | None = Field(gt=0)
    requests_per_day: int | None = Field(gt=0)


def ensure_ai_api_enabled() -> ApiSettings:
    settings = get_api_settings()
    if not settings.ai_api_enabled:
        raise HTTPException(404)
    return settings


def _rate_limit(bucket_key: str, limit: int, window_seconds: int, window_name: str) -> None:
    allowed, retry_after = rate_repo.check_and_increment(
        bucket_key, limit, window_seconds, window_name
    )
    if allowed:
        return

    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Rate limit exceeded",
        headers={"Retry-After": str(max(1, retry_after))},
    )


def check_unauthenticated_rate_limit(request: Request, settings: ApiSettings) -> None:
    client_ip = get_client_ip(request)
    limit = settings.ai_api_unauth_requests_per_minute
    _rate_limit(f"ip:{client_ip}", limit, 60, "minute")


def get_api_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> ApiPrincipal:
    settings = ensure_ai_api_enabled()

    if not credentials or credentials.scheme.lower() != "bearer":
        check_unauthenticated_rate_limit(request, settings)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

    token = token_repo.validate(credentials.credentials)
    if not token:
        check_unauthenticated_rate_limit(request, settings)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")

    record = TokenRow.model_validate(token)
    principal = ApiPrincipal(
        token_id=record.id,
        token_prefix=record.token_prefix,
        name=record.name,
        scopes={scope.strip() for scope in record.scopes.split(",") if scope.strip()},
        user_id=record.user_id,
        username=record.username,
        is_admin=bool(record.is_admin),
        requests_per_minute=record.requests_per_minute,
        requests_per_day=record.requests_per_day,
    )

    minute_limit = int(principal.requests_per_minute or settings.ai_api_default_requests_per_minute)
    day_limit = int(principal.requests_per_day or settings.ai_api_default_requests_per_day)
    _rate_limit(f"token:{principal.token_id}", minute_limit, 60, "minute")
    _rate_limit(f"token:{principal.token_id}", day_limit, 24 * 60 * 60, "day")
    return principal


class ScopeCheck:
    def __init__(self, scopes: Iterable[str]) -> None:
        self.required_scopes = frozenset(scopes)

    async def __call__(
        self, principal: Annotated[ApiPrincipal, Depends(get_api_principal)]
    ) -> AsyncIterator[ApiPrincipal]:
        from app.core.network_policy import private_access

        if not self.required_scopes.issubset(principal.scopes):
            logger.warning("API scope denied for token id %d", principal.token_id)
            raise HTTPException(status_code=403)
        with private_access(principal.is_admin):
            yield principal


Reader = Annotated[ApiPrincipal, Depends(ScopeCheck(["read"]))]
Writer = Annotated[ApiPrincipal, Depends(ScopeCheck(["write"]))]
Operator = Annotated[ApiPrincipal, Depends(ScopeCheck(["process"]))]
Admin = Annotated[ApiPrincipal, Depends(ScopeCheck(["admin"]))]
