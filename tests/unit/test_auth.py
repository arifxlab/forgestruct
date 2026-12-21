import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import jwt
import pytest
from backend.app.api import auth as auth_api
from backend.app.core.auth import (
    create_access_token,
    decode_access_token,
    hash_password,
    normalize_email,
    verify_password,
)
from backend.app.core.config import Settings
from fastapi import HTTPException
from pydantic import SecretStr
from redis.exceptions import RedisError
from starlette.responses import Response


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "postgres_password": "test-postgres-password",
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/1",
        "celery_result_backend": "redis://localhost:6379/2",
        "jwt_signing_key": None,
        "secret_key": SecretStr("test-secret-key-for-jwt-signing-with-32-bytes"),
    }
    values.update(overrides)
    return Settings(**values)


def test_password_hash_uses_non_reversible_argon2id_format() -> None:
    password = "correct horse battery staple"

    encoded = hash_password(password)

    assert encoded.startswith("$argon2id$")
    assert encoded != password
    assert verify_password(password, encoded)
    assert not verify_password("incorrect password", encoded)


def test_invalid_or_missing_hash_never_authenticates() -> None:
    assert not verify_password("some candidate password", None)
    assert not verify_password("some candidate password", "malformed hash")


def test_normalizes_email_case_and_whitespace() -> None:
    assert normalize_email("  User@Example.Test ") == "user@example.test"


@pytest.mark.parametrize("email", ["", "not-an-email", "x" * 321])
def test_rejects_invalid_email(email: str) -> None:
    with pytest.raises(ValueError):
        normalize_email(email)


def test_access_token_has_signature_and_expected_subject() -> None:
    settings = make_settings()
    user_id = uuid4()

    token = create_access_token(user_id, settings)

    assert decode_access_token(token, settings) == user_id
    assert (
        decode_access_token(
            token,
            make_settings(secret_key="a-different-signing-key-with-32-bytes"),
        )
        is None
    )


def test_expired_or_wrong_issuer_token_is_rejected() -> None:
    settings = make_settings()
    user_id = uuid4()
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(user_id),
            "iss": settings.auth_token_issuer,
            "iat": now - timedelta(minutes=2),
            "exp": now - timedelta(minutes=1),
            "token_type": "access",
        },
        settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )
    wrong_issuer = jwt.encode(
        {
            "sub": str(user_id),
            "iss": "untrusted-issuer",
            "iat": now,
            "exp": now + timedelta(minutes=1),
            "token_type": "access",
        },
        settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )

    assert decode_access_token(expired, settings) is None
    assert decode_access_token(wrong_issuer, settings) is None
    assert decode_access_token("not.a.token", settings) is None


@pytest.mark.asyncio
async def test_login_verification_semaphore_rejects_saturation_before_hashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    semaphore = asyncio.Semaphore(1)
    await semaphore.acquire()
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                login_verification_semaphore=semaphore,
                login_verification_semaphore_limit=1,
            )
        )
    )
    verifier = Mock(return_value=False)
    monkeypatch.setattr(auth_api, "verify_password", verifier)
    settings = make_settings(
        auth_login_max_concurrent_verifications=1,
        auth_login_verification_wait_seconds=0.01,
    )

    with pytest.raises(HTTPException) as error:
        await auth_api._verify_password_bounded(request, "candidate", None, settings)

    assert error.value.status_code == 503
    verifier.assert_not_called()
    semaphore.release()


@pytest.mark.asyncio
async def test_login_rate_limit_fails_closed_when_redis_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_api.FastAPILimiter, "redis", None)
    monkeypatch.setattr(auth_api.FastAPILimiter, "lua_sha", None)
    initialize_limiter = Mock(side_effect=RedisError("connection details"))
    monkeypatch.setattr(auth_api.FastAPILimiter, "init", initialize_limiter)

    with pytest.raises(HTTPException) as error:
        await auth_api._enforce_login_limit(
            SimpleNamespace(),
            Response(),
            identifier=auth_api._source_identifier,
            attempts_per_minute=1,
        )

    assert error.value.status_code == 503
    assert "connection details" not in str(error.value.detail)
    initialize_limiter.assert_called_once()
