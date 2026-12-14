import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import create_access_token, get_auth_db_session, hash_password
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.csv_extraction import CsvExtractionResult
from backend.app.services.csv_extraction_admission import (
    CsvExtractionAlreadyExistsError,
    admit_csv_extraction,
)
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionLeaseLostError,
    complete_processing_operation,
)
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.storage.local import LocalStorageBackend
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def create_worker_session_factory(
    session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


async def create_csv_asset(
    db_session: AsyncSession,
    settings: Settings,
    tmp_path: Path,
    content: bytes,
) -> tuple[UUID, LocalStorageBackend, Path, str, UUID]:
    storage_root = Path(settings.storage_local_path)
    storage = LocalStorageBackend(storage_root)
    storage_key = str(uuid4())
    staged_asset = tmp_path / f"{storage_key}.csv"
    staged_asset.write_bytes(content)
    await storage.store(staged_asset, storage_key)

    workspace = Workspace(name=f"CSV extraction workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"CSV extraction project {uuid4()}")
    file_asset = FileAsset(
        project=project,
        original_filename="report.csv",
        original_extension=".csv",
        declared_media_type="text/csv",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(file_asset)
    await db_session.flush()
    return file_asset.id, storage, staged_asset, storage_key, workspace.id


@pytest.mark.asyncio
async def test_csv_operation_is_dispatched_and_results_commit_atomically(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    content = b'name,formula\r\n"A, B","=SUM(1,2)"\r\n\r\n'
    file_asset_id, storage, staged_asset, storage_key, _ = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        content,
    )
    session_factory = create_worker_session_factory(db_session)

    async with session_factory() as session:
        operation = await admit_csv_extraction(session, file_asset_id)
        operation_id = operation.id

    worker = ProcessingOperationWorker(session_factory, settings, "csv-integration-worker")
    execution = await worker.run_once()

    assert execution is not None
    assert execution.operation_id == operation_id
    assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        extraction = await session.scalar(
            select(CsvExtraction).where(CsvExtraction.file_asset_id == file_asset_id)
        )
        assert operation is not None
        assert extraction is not None
        rows = list(
            await session.scalars(
                select(CsvExtractionRow)
                .where(CsvExtractionRow.extraction_id == extraction.id)
                .order_by(CsvExtractionRow.sequence_number)
            )
        )
        assert operation.operation_type == ProcessingOperationType.CSV_EXTRACTION
        assert operation.status == ProcessingOperationStatus.COMPLETED
        assert extraction.processing_operation_id == operation_id
        assert extraction.source_sha256 == hashlib.sha256(content).hexdigest()
        assert extraction.extractor_version == "1.0"
        assert extraction.encoding == "utf-8"
        assert extraction.delimiter == ","
        assert extraction.row_count == 3
        assert extraction.column_count == 2
        assert [(row.sequence_number, row.cells) for row in rows] == [
            (1, ["name", "formula"]),
            (2, ["A, B", "=SUM(1,2)"]),
            (3, []),
        ]

    with pytest.raises(CsvExtractionAlreadyExistsError):
        async with session_factory() as session:
            await admit_csv_extraction(session, file_asset_id)

    stored = await storage.inspect(storage_key)
    assert stored.size_bytes == len(content)
    assert stored.sha256 == hashlib.sha256(content).hexdigest()
    assert staged_asset.read_bytes() == content


@pytest.mark.asyncio
async def test_malformed_csv_fails_safely_without_persisting_partial_results(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    file_asset_id, _, _, _, _ = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        b'valid,row\n"broken quote',
    )
    session_factory = create_worker_session_factory(db_session)
    async with session_factory() as session:
        operation = await admit_csv_extraction(session, file_asset_id)
        operation_id = operation.id

    worker = ProcessingOperationWorker(session_factory, settings, "csv-invalid-integration-worker")
    execution = await worker.run_once()

    assert execution is not None
    assert execution.operation_id == operation_id
    assert execution.outcome == ProcessingExecutionOutcome.FAILED

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        extraction = await session.scalar(
            select(CsvExtraction.id).where(CsvExtraction.file_asset_id == file_asset_id)
        )
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.FAILED
        assert operation.last_error_code == "CSV_MALFORMED"
        assert "broken quote" not in (operation.last_error or "")
        assert extraction is None


@pytest.mark.parametrize(
    ("content", "settings_override", "expected_error_code"),
    [
        (b"\xff\n", {}, "CSV_UNSUPPORTED_ENCODING"),
        (
            b"input too large",
            {"processing_csv_max_input_bytes": 4},
            "CSV_INPUT_LIMIT_EXCEEDED",
        ),
    ],
)
@pytest.mark.asyncio
async def test_unsupported_or_oversized_csv_fails_with_safe_code_and_no_results(
    db_session: AsyncSession,
    tmp_path: Path,
    content: bytes,
    settings_override: dict[str, int],
    expected_error_code: str,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
            **settings_override,
        }
    )
    file_asset_id, _, _, _, _ = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        content,
    )
    session_factory = create_worker_session_factory(db_session)
    async with session_factory() as session:
        operation = await admit_csv_extraction(session, file_asset_id)
        operation_id = operation.id

    worker = ProcessingOperationWorker(session_factory, settings, "csv-invalid-input-worker")
    execution = await worker.run_once()

    assert execution is not None
    assert execution.operation_id == operation_id
    assert execution.outcome == ProcessingExecutionOutcome.FAILED

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        extraction_id = await session.scalar(
            select(CsvExtraction.id).where(CsvExtraction.file_asset_id == file_asset_id)
        )
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.FAILED
        assert operation.last_error_code == expected_error_code
        assert extraction_id is None


@pytest.mark.asyncio
async def test_storage_failure_is_retryable_for_csv_operation(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    file_asset_id, storage, _, storage_key, _ = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        b"value\n1\n",
    )
    session_factory = create_worker_session_factory(db_session)
    async with session_factory() as session:
        operation = await admit_csv_extraction(session, file_asset_id)
        operation_id = operation.id
    await storage.delete(storage_key)

    worker = ProcessingOperationWorker(session_factory, settings, "csv-storage-integration-worker")
    execution = await worker.run_once()

    assert execution is not None
    assert execution.operation_id == operation_id
    assert execution.outcome == ProcessingExecutionOutcome.RETRY_WAIT

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.RETRY_WAIT
        assert operation.last_error_code == "CSV_EXTRACTION_FAILED"


@pytest.mark.asyncio
async def test_csv_extraction_api_authorization_and_result_pagination(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    file_asset_id, _, _, _, workspace_id = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        b"header\nfirst\nsecond\nthird\n",
    )
    owner_id = uuid4()
    viewer_id = uuid4()
    outsider_id = uuid4()
    password_hash = hash_password("CSV extraction API integration password")
    db_session.add_all(
        [
            User(
                id=owner_id,
                email=f"csv-owner-{owner_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=viewer_id,
                email=f"csv-viewer-{viewer_id}@example.test",
                password_hash=password_hash,
            ),
            User(
                id=outsider_id,
                email=f"csv-outsider-{outsider_id}@example.test",
                password_hash=password_hash,
            ),
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=owner_id,
                role=WorkspaceRole.OWNER,
            ),
            WorkspaceMembership(
                workspace_id=workspace_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
            ),
        ]
    )
    await db_session.flush()
    session_factory = create_worker_session_factory(db_session)

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            try:
                yield session
            finally:
                if session.in_transaction():
                    await session.commit()

    async def override_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_auth_db_session] = override_auth_db_session
    app.dependency_overrides[get_db_session] = override_db_session
    owner_headers = {"Authorization": f"Bearer {create_access_token(owner_id)}"}
    viewer_headers = {"Authorization": f"Bearer {create_access_token(viewer_id)}"}
    outsider_headers = {"Authorization": f"Bearer {create_access_token(outsider_id)}"}
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            admitted = await client.post(
                f"/files/{file_asset_id}/csv-extraction",
                headers=owner_headers,
            )
            assert admitted.status_code == 202
            operation = admitted.json()
            operation_id = UUID(operation["id"])
            assert operation["file_asset_id"] == str(file_asset_id)
            assert operation["operation_type"] == "csv_extraction"
            assert operation["status"] == "pending"
            assert set(operation) == {
                "id",
                "file_asset_id",
                "operation_type",
                "status",
                "attempt_count",
                "last_error_code",
                "created_at",
                "updated_at",
            }

            viewer_write = await client.post(
                f"/files/{file_asset_id}/csv-extraction",
                headers=viewer_headers,
            )
            pending_results = await client.get(
                f"/files/{file_asset_id}/csv-extraction",
                headers=viewer_headers,
            )
            outsider_results = await client.get(
                f"/files/{file_asset_id}/csv-extraction",
                headers=outsider_headers,
            )
            missing_results = await client.get(
                f"/files/{uuid4()}/csv-extraction",
                headers=owner_headers,
            )
            oversized_page = await client.get(
                f"/files/{file_asset_id}/csv-extraction?limit=501",
                headers=owner_headers,
            )
            assert viewer_write.status_code == 403
            assert pending_results.status_code == 409
            assert pending_results.json()["error"]["code"] == "conflict"
            assert pending_results.json()["error"]["message"] == "Conflict"
            assert outsider_results.status_code == missing_results.status_code == 404
            assert outsider_results.json()["error"]["code"] == "resource_not_found"
            assert outsider_results.json()["error"]["message"] == "Not Found"
            assert missing_results.json()["error"]["code"] == "resource_not_found"
            assert missing_results.json()["error"]["message"] == "Not Found"
            assert oversized_page.status_code == 422

        worker = ProcessingOperationWorker(session_factory, settings, "csv-api-integration-worker")
        execution = await worker.run_once()
        assert execution is not None
        assert execution.operation_id == operation_id
        assert execution.outcome == ProcessingExecutionOutcome.COMPLETED

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            first_page = await client.get(
                f"/files/{file_asset_id}/csv-extraction?limit=2",
                headers=viewer_headers,
            )
            second_page = await client.get(
                f"/files/{file_asset_id}/csv-extraction?limit=2&after_sequence=2",
                headers=owner_headers,
            )
            empty_page = await client.get(
                f"/files/{file_asset_id}/csv-extraction?after_sequence=99",
                headers=owner_headers,
            )
            duplicate_admission = await client.post(
                f"/files/{file_asset_id}/csv-extraction",
                headers=owner_headers,
            )

        assert first_page.status_code == second_page.status_code == 200
        assert first_page.json()["row_count"] == 4
        assert first_page.json()["column_count"] == 1
        assert first_page.json()["processing_operation_id"] == str(operation_id)
        assert (
            first_page.json()["source_sha256"]
            == hashlib.sha256(b"header\nfirst\nsecond\nthird\n").hexdigest()
        )
        assert first_page.json()["extractor_version"] == "1.0"
        assert [item["sequence_number"] for item in first_page.json()["items"]] == [1, 2]
        assert first_page.json()["next_after_sequence"] == 2
        assert [item["sequence_number"] for item in second_page.json()["items"]] == [3, 4]
        assert second_page.json()["next_after_sequence"] is None
        assert empty_page.json()["items"] == []
        assert empty_page.json()["next_after_sequence"] is None
        assert duplicate_admission.status_code == 409
    finally:
        app.dependency_overrides.pop(get_auth_db_session, None)
        app.dependency_overrides.pop(get_db_session, None)


@pytest.mark.asyncio
async def test_csv_completion_rejects_stale_fence_without_persisting_rows(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = get_settings().model_copy(update={"storage_local_path": str(tmp_path / "storage")})
    file_asset_id, _, _, _, _ = await create_csv_asset(
        db_session,
        settings,
        tmp_path,
        b"name\nvalue\n",
    )
    session_factory = create_worker_session_factory(db_session)

    async with session_factory() as session:
        operation = await admit_csv_extraction(session, file_asset_id)
        operation_id = operation.id

    async with session_factory() as session:
        worker_a_claim = await claim_next_processing_operation(
            session,
            worker_id="csv-stale-worker-a",
            lease_seconds=3600,
            settings=settings,
        )

    assert worker_a_claim is not None
    assert worker_a_claim.operation_id == operation_id

    async with session_factory() as session:
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation_id)
            .values(lease_expires_at=func.clock_timestamp())
        )
        await session.commit()

    async with session_factory() as session:
        worker_b_claim = await claim_next_processing_operation(
            session,
            worker_id="csv-stale-worker-b",
            lease_seconds=3600,
            settings=settings,
        )

    assert worker_b_claim is not None
    assert worker_b_claim.operation_id == operation_id
    assert worker_b_claim.lease_generation > worker_a_claim.lease_generation

    result = CsvExtractionResult(
        encoding="utf-8",
        delimiter=",",
        rows=(("name",), ("stale-result",)),
        row_count=2,
        column_count=1,
    )
    async with session_factory() as session:
        with pytest.raises(ProcessingCompletionLeaseLostError):
            await complete_processing_operation(session, worker_a_claim, result)

    async with session_factory() as session:
        operation = await session.get(ProcessingOperation, operation_id)
        extraction = await session.scalar(
            select(CsvExtraction).where(CsvExtraction.processing_operation_id == operation_id)
        )
        row_id = await session.scalar(
            select(CsvExtractionRow.id)
            .join(CsvExtraction, CsvExtractionRow.extraction_id == CsvExtraction.id)
            .where(CsvExtraction.processing_operation_id == operation_id)
        )

    assert operation is not None
    assert operation.status == ProcessingOperationStatus.PROCESSING
    assert operation.lease_owner == worker_b_claim.lease_owner
    assert operation.lease_generation == worker_b_claim.lease_generation
    assert extraction is None
    assert row_id is None
