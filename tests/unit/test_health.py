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
        storage_min_free_bytes=0,
        temporary_min_free_bytes=0,
    )

    with pytest.raises(OSError, match="Configured storage directory is unavailable"):
        health._check_storage(settings)

    assert existing_parent.is_dir()
    assert not missing_storage.exists()


def test_prometheus_metrics_renderer_emits_bounded_rolling_series() -> None:
    snapshot = {
        "window_days": 30,
        "registration_operations": {
            "by_status": {"pending": 2, "completed": 4},
            "retry_count": 1,
            "oldest_pending_age_seconds": 6.5,
            "last_attempt_duration": {"sample_count": 3, "average_seconds": 2.0},
        },
        "processing_operations": {
            "by_status": {"pending": 1, "failed": 1},
            "retry_count": 2,
            "oldest_pending_age_seconds": None,
            "last_attempt_duration": {"sample_count": 0, "average_seconds": None},
        },
        "operation_backlog": {
            "registration": {
                "active_by_status": {"pending": 2, "processing": 0, "retry_wait": 0},
                "oldest_pending_age_seconds": 6.5,
                "oldest_claimable_age_seconds": 6.5,
                "due_retry_count": 0,
                "oldest_due_retry_age_seconds": None,
                "oldest_active_attempt_age_seconds": None,
                "expired_lease_count": 0,
                "attempts_without_live_worker_count": 0,
                "needs_attention_count": 0,
                "exhausted_count": 0,
                "newest_exhausted_age_seconds": None,
            },
            "processing": {
                "active_by_status": {"pending": 1, "processing": 3, "retry_wait": 4},
                "oldest_pending_age_seconds": 7776000.5,
                "oldest_claimable_age_seconds": 5184000.5,
                "due_retry_count": 2,
                "oldest_due_retry_age_seconds": 5184000.5,
                "oldest_active_attempt_age_seconds": 4000.0,
                "expired_lease_count": 1,
                "attempts_without_live_worker_count": 1,
                "needs_attention_count": 6,
                "exhausted_count": 5,
                "newest_exhausted_age_seconds": 30.0,
            },
        },
        "expired_processing_leases": 1,
        "registration_staging_cleanup": {
            "pending_count": 3,
            "oldest_pending_age_seconds": 712.5,
        },
        "discarded_registration_objects": 5,
        "volumes": {"storage": {"total_bytes": 1000, "free_bytes": 400, "reserve_bytes": 100}},
        "transfers": {
            "upload": {"active": 1, "limit": 12},
            "download": {"active": 3, "limit": 12},
        },
        "storage_reconciliation": {
            "last_run_age_seconds": 60.5,
            "open_findings": {"missing_object": 2, "cleanup_failed": 0},
        },
        "worker_processes": {
            "by_type": {
                "registration": {
                    "active_worker_count": 1,
                    "stale_worker_count": 0,
                    "state_counts": {"ready": 1, "stopped": 0},
                },
                "processing": {
                    "active_worker_count": 2,
                    "stale_worker_count": 1,
                    "state_counts": {"ready": 2, "stopped": 1},
                },
            },
            "workers": [{"worker_id": "private-worker-id"}],
        },
    }

    text = health._prometheus_metrics_text(snapshot)

    type_declarations = [line for line in text.splitlines() if line.startswith("# TYPE ")]
    assert len(type_declarations) == len(set(type_declarations))
    assert text.count("# TYPE forgestruct_operations_created_30d gauge") == 1
    assert (
        'forgestruct_operations_created_30d{operation_type="registration",status="pending"} 2'
        in text
    )
    assert 'forgestruct_worker_processes_active{worker_type="processing"} 2' in text
    lines = text.splitlines()
    for sample in (
        'forgestruct_operations_active{operation_type="processing",status="pending"} 1',
        'forgestruct_operations_active{operation_type="processing",status="processing"} 3',
        'forgestruct_operations_active{operation_type="processing",status="retry_wait"} 4',
        'forgestruct_operations_active{operation_type="registration",status="retry_wait"} 0',
        'forgestruct_oldest_pending_operation_age_seconds{operation_type="processing"} 7776000.5',
        'forgestruct_oldest_claimable_operation_age_seconds{operation_type="processing"} 5184000.5',
        'forgestruct_operation_retries_due{operation_type="processing"} 2',
        'forgestruct_oldest_due_retry_age_seconds{operation_type="processing"} 5184000.5',
        'forgestruct_oldest_active_attempt_age_seconds{operation_type="processing"} 4000.0',
        'forgestruct_operation_expired_leases{operation_type="processing"} 1',
        'forgestruct_operation_expired_leases{operation_type="registration"} 0',
        'forgestruct_active_attempts_without_live_worker{operation_type="processing"} 1',
        'forgestruct_operations_needs_attention{operation_type="processing"} 6',
        'forgestruct_operations_exhausted{operation_type="processing"} 5',
        'forgestruct_newest_exhausted_operation_age_seconds{operation_type="processing"} 30.0',
    ):
        assert sample in lines
    # An age is absent, not zero, when no operation is in that state.
    assert 'forgestruct_oldest_due_retry_age_seconds{operation_type="registration"}' not in text
    # Expired leases are no longer limited to operations created in the last 30 days.
    assert "forgestruct_processing_expired_leases_30d" not in text
    assert "forgestruct_registration_staging_cleanup_pending 3" in text
    assert "forgestruct_registration_staging_cleanup_oldest_age_seconds 712.5" in text
    assert "forgestruct_discarded_registration_objects_pending 5" in text
    assert 'forgestruct_volume_total_bytes{volume="storage"} 1000' in text
    assert 'forgestruct_volume_free_bytes{volume="storage"} 400' in text
    assert 'forgestruct_volume_reserve_bytes{volume="storage"} 100' in text
    assert 'forgestruct_transfers_active{direction="download"} 3' in text
    assert 'forgestruct_transfers_limit{direction="download"} 12' in text
    assert "forgestruct_storage_reconciliation_last_run_age_seconds 60.5" in text
    assert 'forgestruct_storage_findings_open{kind="missing_object"} 2' in text
    assert "private-worker-id" not in text
    assert health._escape_prometheus_label('quote" newline\n slash\\') == (
        'quote\\" newline\\n slash\\\\'
    )


@pytest.mark.asyncio
async def test_prometheus_metrics_endpoint_uses_operator_scoped_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operator = SimpleNamespace()
    snapshot = {"window_days": 30}
    metrics_snapshot = AsyncMock(return_value=snapshot)
    metrics_text = Mock(return_value="# HELP forgestruct_example Example metric.\n")
    monkeypatch.setattr(health, "metrics_snapshot", metrics_snapshot)
    monkeypatch.setattr(health, "_prometheus_metrics_text", metrics_text)

    request = SimpleNamespace()
    response = await health.prometheus_metrics_snapshot(request, operator)

    assert response.media_type == "text/plain; version=0.0.4"
    assert response.body.decode("utf-8") == "# HELP forgestruct_example Example metric.\n"
    metrics_snapshot.assert_awaited_once_with(request, operator)
    metrics_text.assert_called_once_with(snapshot)
