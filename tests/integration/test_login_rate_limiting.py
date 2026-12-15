from collections.abc import AsyncGenerator
from unittest.mock import Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.api import auth as auth_api
from backend.app.core.auth import get_settings as get_settings_dependency
from backend.app.core.auth import hash_password
from backend.app.core.config import get_settings
from backend.app.core.redis import redis_client
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.main import app
from backend.app.models.user import User
from fastapi_limiter import FastAPILimiter
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await redis_client.connection_pool.disconnect()
    FastAPILimiter.redis = None
    FastAPILimiter.lua_sha = None
    await dispose_database_engine()


@pytest.mark.parametrize(
    ("known_account", "rate_dimension"),
    [(False, "account"), (True, "account"), (False, "source")],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_login_account_throttle_skips_password_verification(
    known_account: bool,
    rate_dimension: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = f"rate-limit-{uuid4()}@example.test"
    user_id = uuid4()
    if known_account:
        async with AsyncSessionFactory() as session, session.begin():
            session.add(
                User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password("known account password"),
                )
            )

    settings = get_settings().model_copy(
        update={
            "auth_login_ip_limit_per_minute": 1 if rate_dimension == "source" else 50,
            "auth_login_account_limit_per_minute": 50 if rate_dimension == "source" else 1,
        }
    )
    previous_override = app.dependency_overrides.get(get_settings_dependency)
    app.dependency_overrides[get_settings_dependency] = lambda: settings
    verifier = Mock(return_value=False)
    monkeypatch.setattr(auth_api, "verify_password", verifier)
    source_octets = uuid4().int.to_bytes(16, "big")
    source_ip = f"10.{source_octets[-3]}.{source_octets[-2]}.{1 + source_octets[-1] % 254}"
    try:
        transport = ASGITransport(app=app, client=(source_ip, 6123))
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.post(
                "/auth/login",
                json={"email": email, "password": "wrong password"},
            )
            assert first.status_code == 401, [
                getattr(record, "exception_type", None)
                for record in caplog.records
                if record.name == "forgestruct.requests"
            ]
            assert verifier.call_count == 1

            throttled = await client.post(
                "/auth/login",
                json={
                    "email": f"other-{uuid4()}@example.test"
                    if rate_dimension == "source"
                    else email,
                    "password": "wrong password",
                },
            )

        assert throttled.status_code == 429
        assert verifier.call_count == 1
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_settings_dependency, None)
        else:
            app.dependency_overrides[get_settings_dependency] = previous_override
        if known_account:
            async with AsyncSessionFactory() as session, session.begin():
                await session.execute(delete(User).where(User.id == user_id))
