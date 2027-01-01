import asyncio
import hashlib
import hmac
from collections.abc import Awaitable, Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi_limiter import FastAPILimiter
from fastapi_limiter.depends import RateLimiter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import (
    create_access_token,
    get_auth_db_session,
    get_current_user,
    normalize_email,
    verify_password,
)
from backend.app.core.config import Settings, get_settings
from backend.app.core.redis import redis_client
from backend.app.core.request_context import set_log_context
from backend.app.models.user import User

router = APIRouter(tags=["Authentication"])


class _ConcreteRouteRequest:
    """Adapt current FastAPI route containers for fastapi-limiter 0.1.x."""

    def __init__(self, request: Request) -> None:
        self._request = request
        concrete_routes = [
            route
            for route in request.app.routes
            if hasattr(route, "path") and hasattr(route, "methods")
        ]
        self.app = SimpleNamespace(routes=concrete_routes)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._request, name)


async def _source_identifier(request: Request) -> str:
    client = request.client
    return client.host if client is not None else "unknown-source"


async def _account_identifier(request: Request) -> str:
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            email = normalize_email(payload.get("email", ""))
        else:
            email = "invalid"
    except (ValueError, TypeError):
        email = "invalid"
    key = get_settings().secret_key.get_secret_value().encode("utf-8")
    account_digest = hmac.new(key, email.encode("utf-8"), hashlib.sha256).hexdigest()
    # Shows in the log that failed logins aim at one account, without naming it.
    set_log_context(account_digest=account_digest[:16])
    return f"account:{account_digest}"


async def _enforce_login_limit(
    request: Request,
    response: Response,
    *,
    identifier: Callable[[Request], Awaitable[str]],
    attempts_per_minute: int,
) -> None:
    try:
        if FastAPILimiter.redis is not redis_client or FastAPILimiter.lua_sha is None:
            await FastAPILimiter.init(redis_client, prefix="forgestruct:login")
        limiter = RateLimiter(
            times=attempts_per_minute,
            minutes=1,
            identifier=identifier,
        )
        await limiter(cast(Request, _ConcreteRouteRequest(request)), response)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Login protection is temporarily unavailable.",
        ) from None


async def _check_source_login_limit(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    await _enforce_login_limit(
        request,
        response,
        identifier=_source_identifier,
        attempts_per_minute=settings.auth_login_ip_limit_per_minute,
    )


async def _check_account_login_limit(
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    await _enforce_login_limit(
        request,
        response,
        identifier=_account_identifier,
        attempts_per_minute=settings.auth_login_account_limit_per_minute,
    )


async def _verify_password_bounded(
    request: Request,
    password: str,
    encoded_hash: str | None,
    settings: Settings,
) -> bool:
    semaphore = getattr(request.app.state, "login_verification_semaphore", None)
    semaphore_limit = getattr(request.app.state, "login_verification_semaphore_limit", None)
    if semaphore is None or semaphore_limit != settings.auth_login_max_concurrent_verifications:
        semaphore = asyncio.Semaphore(settings.auth_login_max_concurrent_verifications)
        request.app.state.login_verification_semaphore = semaphore
        request.app.state.login_verification_semaphore_limit = (
            settings.auth_login_max_concurrent_verifications
        )

    try:
        await asyncio.wait_for(
            semaphore.acquire(),
            timeout=settings.auth_login_verification_wait_seconds,
        )
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Login service is temporarily busy.",
        ) from None

    verification = asyncio.create_task(
        asyncio.to_thread(
            verify_password,
            password,
            encoded_hash,
        )
    )
    try:
        return await asyncio.shield(verification)
    except asyncio.CancelledError:
        try:
            await asyncio.shield(verification)
        finally:
            raise
    finally:
        semaphore.release()


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def normalize_login_email(cls, value: str) -> str:
        return normalize_email(value)


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthenticatedUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    created_at: datetime
    is_platform_operator: bool


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    dependencies=[Depends(_check_source_login_limit), Depends(_check_account_login_limit)],
)
async def login(
    request: LoginRequest,
    http_request: Request,
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AccessTokenResponse:
    user = await session.scalar(select(User).where(func.lower(User.email) == request.email))
    password_matches = await _verify_password_bounded(
        http_request,
        request.password,
        user.password_hash if user is not None else None,
        settings,
    )
    if user is None or not user.is_active or not password_matches:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return AccessTokenResponse(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=AuthenticatedUserResponse)
async def get_authenticated_user(
    user: Annotated[User, Depends(get_current_user)],
) -> AuthenticatedUserResponse:
    return AuthenticatedUserResponse.model_validate(user)
