from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.app.api import health
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_liveness_does_not_consult_external_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_check = AsyncMock(side_effect=AssertionError("database accessed"))
    redis_ping = AsyncMock(side_effect=AssertionError("redis accessed"))
    monkeypatch.setattr(health, "_check_database", database_check)
    monkeypatch.setattr(health.redis_client, "ping", redis_ping)

    assert await health.liveness_check() == {"status": "alive"}
    database_check.assert_not_awaited()
    redis_ping.assert_not_awaited()


@pytest.mark.asyncio
async def test_readiness_checks_database_redis_and_storage_with_bounded_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_check = AsyncMock()
    redis_ping = AsyncMock(return_value=True)
    storage_check = Mock()
    settings = SimpleNamespace(health_check_timeout_seconds=0.5)
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "_check_database", database_check)
    monkeypatch.setattr(health.redis_client, "ping", redis_ping)
    monkeypatch.setattr(health, "_check_storage", storage_check)

    response = await health.readiness_check()

    assert response == {
        "status": "ready",
        "services": {
            "database": "available",
            "redis": "available",
            "storage": "available",
        },
    }
    database_check.assert_awaited_once()
    redis_ping.assert_awaited_once()
    storage_check.assert_called_once_with(settings)


@pytest.mark.asyncio
async def test_readiness_returns_safe_status_for_unavailable_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(health_check_timeout_seconds=0.5)
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "_check_database", AsyncMock(side_effect=TimeoutError))
    monkeypatch.setattr(health.redis_client, "ping", AsyncMock(return_value=True))
    monkeypatch.setattr(health, "_check_storage", Mock())

    with pytest.raises(HTTPException) as error:
        await health.readiness_check()

    assert error.value.status_code == 503
    assert error.value.detail == {
        "status": "not_ready",
        "services": {
            "database": "unavailable",
            "redis": "available",
            "storage": "available",
        },
    }
    assert "password" not in str(error.value.detail).lower()


@pytest.mark.asyncio
async def test_worker_health_reports_only_safe_availability_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SessionContext:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_args: object) -> None:
            return None

    diagnostics = {
        "by_type": {
            "registration": {"active_worker_count": 1, "stale_worker_count": 0},
            "processing": {"active_worker_count": 2, "stale_worker_count": 1},
        },
        "workers": [{"worker_id": "private-worker-id"}],
    }
    settings = SimpleNamespace(health_check_timeout_seconds=0.5, worker_stale_after_seconds=45)
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "AsyncSessionFactory", SessionContext)
    monkeypatch.setattr(health, "worker_processes_health", AsyncMock(return_value=diagnostics))

    response = await health.worker_health_check()

    assert response == {
        "status": "available",
        "workers": {
            "registration": {
                "status": "available",
                "active_worker_count": 1,
                "stale_worker_count": 0,
            },
            "processing": {
                "status": "available",
                "active_worker_count": 2,
                "stale_worker_count": 1,
            },
        },
    }
    assert "private-worker-id" not in str(response)


@pytest.mark.asyncio
async def test_worker_health_is_unavailable_when_a_worker_type_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SessionContext:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_args: object) -> None:
            return None

    diagnostics = {
        "by_type": {
            "registration": {"active_worker_count": 0, "stale_worker_count": 1},
            "processing": {"active_worker_count": 1, "stale_worker_count": 0},
        },
    }
    settings = SimpleNamespace(health_check_timeout_seconds=0.5, worker_stale_after_seconds=45)
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "AsyncSessionFactory", SessionContext)
    monkeypatch.setattr(health, "worker_processes_health", AsyncMock(return_value=diagnostics))

    with pytest.raises(HTTPException) as error:
        await health.worker_health_check()

    assert error.value.status_code == 503
    assert error.value.detail["workers"]["registration"]["status"] == "unavailable"


@pytest.mark.asyncio
async def test_worker_health_hides_dependency_failure_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SessionContext:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_args: object) -> None:
            return None

    settings = SimpleNamespace(health_check_timeout_seconds=0.5, worker_stale_after_seconds=45)
    monkeypatch.setattr(health, "get_settings", lambda: settings)
    monkeypatch.setattr(health, "AsyncSessionFactory", SessionContext)
    monkeypatch.setattr(
        health,
        "worker_processes_health",
        AsyncMock(side_effect=TimeoutError("postgres://private-password")),
    )

    with pytest.raises(HTTPException) as error:
        await health.worker_health_check()

    assert error.value.status_code == 503
    assert error.value.detail == {"status": "unavailable", "workers": "unavailable"}
    assert "private-password" not in str(error.value.detail)


def test_storage_probe_rejects_missing_configured_directory_without_creating_it(
    tmp_path,
) -> None:
    existing_parent = tmp_path / "writable-parent"
    existing_parent.mkdir()
    missing_storage = existing_parent / "expected-mount"
    existing_staging = tmp_path / "staging"
    existing_staging.mkdir()
    settings = SimpleNamespace(
        storage_backend="local",
        storage_local_path=missing_storage,
        staging_local_path=existing_staging,
    )

    with pytest.raises(OSError, match="Configured storage directory is unavailable"):
        health._check_storage(settings)

    assert existing_parent.is_dir()
    assert not missing_storage.exists()
