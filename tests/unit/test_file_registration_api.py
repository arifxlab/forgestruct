import hashlib
import logging
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.authorization import require_project_writer
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import FileRegistrationStatus
from backend.app.services.file_registration import ProjectNotFoundError
from backend.app.services.project_storage_quota import ProjectStorageQuotaExceededError
from backend.app.staging.exceptions import StagingUploadTooLargeError
from backend.app.staging.types import StagedObject, StagingObjectMetadata
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def registration_client(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock], None]:
    staging = SimpleNamespace(
        stage=AsyncMock(),
        inspect_with_intent=AsyncMock(),
        delete_ready=AsyncMock(),
        delete_incoming=AsyncMock(),
    )
    staged_objects: list[StagedObject] = []
    admit_mock = AsyncMock()

    async def stage_upload(chunks, staging_key: str, max_size_bytes: int) -> StagedObject:
        content = b"".join([chunk async for chunk in chunks])
        staged_object = StagedObject(
            staging_key=staging_key,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
        )
        staged_objects.append(staged_object)
        return staged_object

    staging.stage.side_effect = stage_upload

    async def inspect_staged_object(staging_key: str, *, after_inspect) -> None:
        staged_object = next(item for item in staged_objects if item.staging_key == staging_key)
        await after_inspect(
            StagingObjectMetadata(
                staging_key=staging_key,
                size_bytes=staged_object.size_bytes,
                sha256=staged_object.sha256,
            )
        )

    staging.inspect_with_intent.side_effect = inspect_staged_object

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield AsyncMock(spec=AsyncSession)

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[require_project_writer] = lambda: None
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        max_upload_size_bytes=1024,
        storage_project_quota_bytes=10737418240,
        storage_total_quota_bytes=1099511627776,
        staging_total_quota_bytes=2147483648,
        batch_max_files=1000,
        batch_max_total_bytes=5368709120,
        storage_backend="local",
    )
    app.dependency_overrides[get_staging_backend] = lambda: staging
    monkeypatch.setattr(
        "backend.app.api.file_registration.admit_file_registration",
        admit_mock,
    )
    for service_name in (
        "reserve_registration_staging_intents",
        "mark_registration_staging_writing",
        "mark_registration_staging_published",
        "settle_registration_staging_cleanup",
    ):
        monkeypatch.setattr(
            f"backend.app.api.file_registration.{service_name}",
            AsyncMock(),
        )

    try:
        with TestClient(app) as client:
            yield client, staging, staged_objects, admit_mock
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(require_project_writer, None)
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_staging_backend, None)


def make_operation(project_id: UUID, staging_key: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        project_id=project_id,
        ingestion_batch_id=None,
        relative_path=None,
        status=FileRegistrationStatus.PENDING,
        idempotency_key="request-key",
        original_filename="report.txt",
        original_extension=".txt",
        declared_media_type="text/plain",
        size_bytes=7,
        sha256=hashlib.sha256(b"payload").hexdigest(),
        storage_backend="local",
        attempt_count=0,
        staging_key=staging_key,
    )


def test_file_registration_preserves_staging_owned_by_new_operation(
    registration_client: tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock],
) -> None:
    client, staging, staged_objects, admit_mock = registration_client
    project_id = uuid4()
    operations: list[SimpleNamespace] = []

    async def admit_staged_file(*args, **kwargs) -> SimpleNamespace:
        operation = make_operation(project_id, kwargs["staged_object"].staging_key)
        operations.append(operation)
        return operation

    admit_mock.side_effect = admit_staged_file

    response = client.post(
        f"/projects/{project_id}/files",
        files={"upload": ("report.txt", b"payload", "text/plain")},
        headers={"Idempotency-Key": "request-key"},
    )

    assert response.status_code == 202
    assert response.json()["id"] == str(operations[0].id)
    assert len(staged_objects) == 1
    staging.delete_ready.assert_not_awaited()
    staging.delete_incoming.assert_not_awaited()


def test_file_registration_cleans_new_staging_on_idempotency_replay(
    registration_client: tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock],
) -> None:
    client, staging, staged_objects, admit_mock = registration_client
    project_id = uuid4()
    admit_mock.return_value = make_operation(project_id, "original-staging-key")

    response = client.post(
        f"/projects/{project_id}/files",
        files={"upload": ("report.txt", b"payload", "text/plain")},
        headers={"Idempotency-Key": "request-key"},
    )

    assert response.status_code == 202
    assert len(staged_objects) == 1
    staging.delete_ready.assert_awaited_once_with(staged_objects[0].staging_key)
    staging.delete_incoming.assert_awaited_once_with(staged_objects[0].staging_key)
    assert staged_objects[0].staging_key != "original-staging-key"


def test_file_registration_cleans_staging_when_admission_fails(
    registration_client: tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock],
) -> None:
    client, staging, staged_objects, admit_mock = registration_client
    project_id = uuid4()
    admit_mock.side_effect = ProjectNotFoundError("missing")

    response = client.post(
        f"/projects/{project_id}/files",
        files={"upload": ("report.txt", b"payload", "text/plain")},
        headers={"Idempotency-Key": "request-key"},
    )

    assert response.status_code == 404
    assert len(staged_objects) == 1
    staging.delete_ready.assert_awaited_once_with(staged_objects[0].staging_key)
    staging.delete_incoming.assert_awaited_once_with(staged_objects[0].staging_key)


def test_file_registration_logs_quota_error_category_without_exposing_details(
    registration_client: tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, staging, staged_objects, admit_mock = registration_client
    admit_mock.side_effect = ProjectStorageQuotaExceededError("limit reached")

    with caplog.at_level(logging.WARNING, logger="backend.app.api.file_registration"):
        response = client.post(
            f"/projects/{uuid4()}/files",
            files={"upload": ("report.txt", b"payload", "text/plain")},
            headers={"Idempotency-Key": "quota-error-key"},
        )

    assert response.status_code == 507
    quota_records = [
        record
        for record in caplog.records
        if record.getMessage() == "File registration rejected by storage quota"
    ]
    assert len(quota_records) == 1
    assert quota_records[0].quota_error_type == "ProjectStorageQuotaExceededError"
    assert len(staged_objects) == 1
    staging.delete_ready.assert_awaited_once_with(staged_objects[0].staging_key)
    staging.delete_incoming.assert_awaited_once_with(staged_objects[0].staging_key)


def test_file_registration_maps_oversized_upload_to_payload_too_large(
    registration_client: tuple[TestClient, AsyncMock, list[StagedObject], AsyncMock],
) -> None:
    client, staging, staged_objects, admit_mock = registration_client
    staging.stage.side_effect = StagingUploadTooLargeError

    response = client.post(
        f"/projects/{uuid4()}/files",
        files={"upload": ("report.txt", b"payload", "text/plain")},
        headers={"Idempotency-Key": "request-key"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert staged_objects == []
    admit_mock.assert_not_awaited()
    staging.delete_ready.assert_awaited_once()
    staging.delete_incoming.assert_awaited_once()
