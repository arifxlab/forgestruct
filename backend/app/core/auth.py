import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.models.user import User

password_hash = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH = password_hash.hash("dummy credential verification only")
_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z"
)
bearer_scheme = HTTPBearer(auto_error=False)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if len(normalized) > 320 or not _EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("A valid email address is required.")
    return normalized


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 1024:
        raise ValueError("Password must contain between 12 and 1024 characters.")
    return password_hash.hash(password)


def verify_password(password: str, encoded_hash: str | None) -> bool:
    candidate_hash = encoded_hash or _DUMMY_PASSWORD_HASH
    try:
        verified = password_hash.verify(password, candidate_hash)
        return bool(encoded_hash) and verified
    except Exception:
        return False


def _signing_key(settings: Settings) -> str:
    key = settings.jwt_signing_key or settings.secret_key
    return key.get_secret_value()


def create_access_token(user_id: UUID, settings: Settings | None = None) -> str:
    effective_settings = settings or get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=effective_settings.access_token_expire_minutes)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": effective_settings.auth_token_issuer,
            "iat": now,
            "exp": expires_at,
            "token_type": "access",
        },
        _signing_key(effective_settings),
        algorithm="HS256",
    )


def decode_access_token(token: str, settings: Settings | None = None) -> UUID | None:
    effective_settings = settings or get_settings()
    if not token or len(token) > 8192:
        return None
    try:
        claims = jwt.decode(
            token,
            _signing_key(effective_settings),
            algorithms=["HS256"],
            issuer=effective_settings.auth_token_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "token_type"]},
        )
        if claims.get("token_type") != "access":
            return None
        return UUID(str(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        return None


async def get_auth_db_session() -> AsyncIterator[AsyncSession]:
    """Use a separate read session so auth checks do not start service transactions."""

    async with AsyncSessionFactory() as session:
        yield session


async def release_auth_connection(session: AsyncSession) -> None:
    """Return an auth check's connection to the pool as soon as its read is finished.

    FastAPI keeps this session open until the request ends. Holding its connection while
    the handler waits for a second one lets concurrent requests exhaust the pool and block
    each other. The session stays usable, and auth checks only read, so nothing is written.
    """

    await session.commit()


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if credentials is None:
        raise _unauthorized()
    user_id = decode_access_token(credentials.credentials, settings)
    if user_id is None:
        raise _unauthorized()
    user = await session.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    await release_auth_connection(session)
    if user is None:
        raise _unauthorized()
    return user
