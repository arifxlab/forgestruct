import hashlib
import os
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import (
    FileAssetStatus,
    ModernizationRunStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionStrategy,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    ModernizationRun,
    ReconstructionJob,
    ReconstructionPlan,
    ReconstructionProject,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingOperationExecutor,
)
from backend.app.services.processing_operation_failure import (
    ProcessingFailureDisposition,
    ProcessingFailureLeaseLostError,
    ProcessingFailureResult,
    ProcessingFailureTransactionError,
    transition_processing_failure,
)
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


def build_settings(*, max_attempts: int = 8) -> Settings:
    test_database_url = os.environ.get("TEST_DATABASE_URL")
    test_redis_url = os.environ.get("TEST_REDIS_URL")
    test_celery_broker_url = os.environ.get("TEST_CELERY_BROKER_URL")
    test_celery_result_backend = os.environ.get("TEST_CELERY_RESULT_BACKEND")
    if not all(
        (test_database_url, test_redis_url, test_celery_broker_url, test_celery_result_backend)
    ):
        raise RuntimeError(
            "Explicit isolated TEST_DATABASE_URL and TEST_*_URL values are required."
        )

    return Settings(
        _env_file=None,
        postgres_password="isolated-test-only-password",
        database_url=test_database_url,
        redis_url=test_redis_url,
        celery_broker_url=test_celery_broker_url,
        celery_result_backend=test_celery_result_backend,
        secret_key="test-secret-key",
        processing_worker_max_attempts=max_attempts,
        processing_retry_initial_delay_seconds=5,
        processing_retry_backoff_multiplier=2.0,
        processing_retry_max_delay_seconds=900,
        processing_retry_jitter_ratio=0.0,
    )


async def create_processing_operation(
    session: AsyncSession,
    *,
    operation_type: ProcessingOperationType = ProcessingOperationType.PDF_EXTRACTION,
    status: ProcessingOperationStatus = ProcessingOperationStatus.PROCESSING,
    lease_owner: str = "worker-current",
    lease_generation: int = 1,
    attempt_count: int = 1,
    lease_expires_at: datetime | None = None,
) -> ProcessingOperation:
    workspace = Workspace(name=f"Processing Failure Workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Processing Failure Project {uuid4()}")
    asset = FileAsset(
        project=project,
        original_filename="failure-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="a" * 64,
        storage_key=f"processing-failure/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    session.add_all([workspace, project, asset])
    await session.flush()

    project_id = None
    reconstruction_job_id = None
    modernization_run_id = None
    if operation_type == ProcessingOperationType.PROJECT_PURGE:
        project_id = project.id
    elif operation_type in {
        ProcessingOperationType.MODERNIZATION_ANALYSIS,
        ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        ProcessingOperationType.RECONSTRUCTION_GENERATION,
        ProcessingOperationType.RECONSTRUCTION_VALIDATION,
        ProcessingOperationType.RECONSTRUCTION_PACKAGING,
    }:
        user = User(email=f"processing-failure-{uuid4()}@example.test", password_hash="test-hash")
        session.add(user)
        await session.flush()
        reconstruction_project = ReconstructionProject(
            project_id=project.id,
            created_by_user_id=user.id,
            display_name=f"Processing failure reconstruction {uuid4()}",
        )
        session.add(reconstruction_project)
        await session.flush()
        reconstruction_job = ReconstructionJob(
            reconstruction_project_id=reconstruction_project.id,
            strategy=ReconstructionStrategy.FAITHFUL,
            reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
            source_count=1,
            manifest_sha256="c" * 64,
        )
        session.add(reconstruction_job)
        await session.flush()
        project_id = project.id
        reconstruction_job_id = reconstruction_job.id

        if operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS:
            source_manifest_sha256 = reconstruction_job.manifest_sha256
            report_id = uuid4()
            plan_id = uuid4()
            revision_id = uuid4()
            report_payload = {
                "source_manifest_sha256": source_manifest_sha256,
                "findings": [],
                "limitations": [],
            }
            report_sha256 = canonical_artifact_sha256(report_payload)
            report = AnalysisReport(
                id=report_id,
                reconstruction_job_id=reconstruction_job.id,
                revision=1,
                source_manifest_sha256=source_manifest_sha256,
                payload=report_payload,
                content_sha256=report_sha256,
                payload_schema_version=1,
                canonicalization_version=1,
            )
            plan_payload = {
                "lineage": {
                    "job_id": str(reconstruction_job.id),
                    "source_manifest_sha256": source_manifest_sha256,
                    "analysis_report_id": str(report.id),
                    "analysis_report_revision": report.revision,
                    "analysis_report_sha256": report_sha256,
                    "strategy": ReconstructionStrategy.FAITHFUL.value,
                },
                "pages": [],
                "limitations": [],
                "unknowns": [],
            }
            plan_sha256 = canonical_artifact_sha256(plan_payload)
            plan = ReconstructionPlan(
                id=plan_id,
                reconstruction_job_id=reconstruction_job.id,
                analysis_report_id=report.id,
                analysis_report_revision=report.revision,
                analysis_report_sha256=report_sha256,
                revision=1,
                source_manifest_sha256=source_manifest_sha256,
                payload=plan_payload,
                content_sha256=plan_sha256,
                payload_schema_version=1,
                canonicalization_version=1,
                strategy=ReconstructionStrategy.FAITHFUL,
            )
            archive_bytes = b"synthetic modernization archive"
            archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
            file_manifest_bytes = b'{"files":[]}'
            file_manifest_sha256 = hashlib.sha256(file_manifest_bytes).hexdigest()
            now = datetime.now(UTC)
            archive_intent = StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=f"processing-failure/{uuid4()}/revision.zip",
                project_id=project.id,
                reconstruction_job_id=reconstruction_job.id,
                state=StorageWriteIntentState.PUBLISHED,
                published_at=now,
            )
            manifest_intent = StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=f"processing-failure/{uuid4()}/manifest.json",
                project_id=project.id,
                reconstruction_job_id=reconstruction_job.id,
                state=StorageWriteIntentState.PUBLISHED,
                published_at=now,
            )
            session.add_all([report, plan, archive_intent, manifest_intent])
            await session.flush()
            revision = GeneratedProjectRevision(
                id=revision_id,
                parent_project_id=project.id,
                reconstruction_job_id=reconstruction_job.id,
                revision_number=1,
                generation_attempt_number=1,
                repair_attempt_number=None,
                supersedes_revision_id=None,
                source_manifest_sha256=source_manifest_sha256,
                analysis_report_id=report.id,
                analysis_report_revision=report.revision,
                analysis_report_sha256=report_sha256,
                reconstruction_plan_id=plan.id,
                reconstruction_plan_revision=plan.revision,
                reconstruction_plan_sha256=plan_sha256,
                generator_version="test-fixture-v1",
                toolchain_metadata={"fixture": True},
                file_manifest={"files": []},
                file_manifest_sha256=file_manifest_sha256,
                archive_sha256=archive_sha256,
                archive_size_bytes=len(archive_bytes),
                manifest_size_bytes=len(file_manifest_bytes),
                archive_write_intent_id=archive_intent.id,
                manifest_write_intent_id=manifest_intent.id,
                outcome=ReconstructionOutcome.SUCCESS,
                limitation_codes=[],
            )
            session.add(revision)
            await session.flush()
            modernization_run = ModernizationRun(
                parent_project_id=project.id,
                reconstruction_project_id=reconstruction_project.id,
                reconstruction_job_id=reconstruction_job.id,
                created_by_user_id=user.id,
                input_revision_id=revision.id,
                input_archive_sha256=archive_sha256,
                input_file_manifest_sha256=file_manifest_sha256,
                source_manifest_sha256=source_manifest_sha256,
                analysis_report_id=report.id,
                analysis_report_revision=report.revision,
                analysis_report_sha256=report_sha256,
                reconstruction_plan_id=plan.id,
                reconstruction_plan_revision=plan.revision,
                reconstruction_plan_sha256=plan_sha256,
                input_outcome=ReconstructionOutcome.SUCCESS.value,
                partial_baseline_acknowledged=False,
                acknowledged_limitation_codes=[],
                status=ModernizationRunStatus.RUNNING,
                outcome=None,
                attempt_count=attempt_count,
            )
            session.add(modernization_run)
            await session.flush()
            modernization_run_id = modernization_run.id

    if status == ProcessingOperationStatus.PROCESSING and lease_expires_at is None:
        lease_expires_at = datetime.now(UTC) + timedelta(minutes=2)

    operation = ProcessingOperation(
        file_asset=asset if project_id is None else None,
        project_id=project_id,
        reconstruction_job_id=reconstruction_job_id,
        modernization_run_id=modernization_run_id,
        operation_type=operation_type,
        status=status,
        attempt_count=attempt_count,
        lease_generation=lease_generation,
        lease_owner=lease_owner if status == ProcessingOperationStatus.PROCESSING else None,
        lease_expires_at=(
            lease_expires_at if status == ProcessingOperationStatus.PROCESSING else None
        ),
    )
    session.add(operation)
    await session.flush()
    await session.commit()
    return operation


async def create_committed_pending_operation() -> tuple[UUID, UUID, UUID, UUID]:
    workspace = Workspace(name=f"Processing Failure Recovery Workspace {uuid4()}")
    project = Project(
        workspace=workspace,
        name=f"Processing Failure Recovery Project {uuid4()}",
    )
    asset = FileAsset(
        project=project,
        original_filename="recovery-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="b" * 64,
        storage_key=f"processing-failure-recovery/{uuid4()}.pdf",
        status=FileAssetStatus.AVAILABLE,
    )
    operation = ProcessingOperation(
        file_asset=asset,
        operation_type=ProcessingOperationType.PDF_EXTRACTION,
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
        lease_generation=0,
    )

    async with AsyncSessionFactory() as session:
        session.add(operation)
        await session.flush()
        ids = workspace.id, project.id, asset.id, operation.id
        await session.commit()
    return ids


async def cleanup_committed_operation(
    workspace_id: UUID,
    project_id: UUID,
    file_asset_id: UUID,
    operation_id: UUID,
) -> None:
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            delete(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
        )
        await session.execute(
            delete(ProcessingOperation).where(ProcessingOperation.id == operation_id)
        )
        await session.execute(delete(FileAsset).where(FileAsset.id == file_asset_id))
        await session.execute(delete(Project).where(Project.id == project_id))
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


async def claim_committed_operation(worker_id: str) -> ProcessingClaim | None:
    async with AsyncSessionFactory() as session:
        return await claim_next_processing_operation(
            session,
            worker_id=worker_id,
            lease_seconds=60,
            settings=build_settings(),
        )


def make_claim(
    operation: ProcessingOperation,
    *,
    operation_id: UUID | None = None,
    lease_owner: str | None = None,
    lease_generation: int | None = None,
) -> ProcessingClaim:
    claim_owner = operation.lease_owner if lease_owner is None else lease_owner
    claim_expiry = operation.lease_expires_at
    assert claim_owner is not None
    assert claim_expiry is not None

    return ProcessingClaim(
        operation_id=operation.id if operation_id is None else operation_id,
        file_asset_id=operation.file_asset_id,
        project_id=operation.project_id,
        reconstruction_job_id=operation.reconstruction_job_id,
        modernization_run_id=operation.modernization_run_id,
        operation_type=operation.operation_type.value,
        attempt_count=operation.attempt_count,
        lease_generation=(
            operation.lease_generation if lease_generation is None else lease_generation
        ),
        lease_owner=claim_owner,
        lease_expires_at=claim_expiry,
    )


async def apply_failure(
    session: AsyncSession,
    claim: ProcessingClaim,
    disposition: ProcessingFailureDisposition,
    *,
    settings: Settings | None = None,
) -> ProcessingFailureResult:
    return await transition_processing_failure(
        session,
        claim,
        disposition=disposition,
        error_code="TEST_FAILURE",
        error_message="Controlled processing failure.",
        settings=build_settings() if settings is None else settings,
    )


async def load_operation_in_fresh_session(
    session: AsyncSession,
    operation_id: UUID,
) -> ProcessingOperation | None:
    async with AsyncSessionFactory(bind=session.bind) as verification_session:
        return await verification_session.get(ProcessingOperation, operation_id)


@pytest.mark.parametrize("operation_type", list(ProcessingOperationType))
@pytest.mark.asyncio
async def test_retryable_failure_schedules_retry_and_preserves_attempt_count(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    operation_type: ProcessingOperationType,
) -> None:
    operation = await create_processing_operation(db_session, operation_type=operation_type)
    original_attempt_count = operation.attempt_count
    monkeypatch.setattr(
        "backend.app.services.processing_operation_failure.random.random",
        lambda: 0.5,
    )

    result = await apply_failure(
        db_session,
        make_claim(operation),
        ProcessingFailureDisposition.RETRYABLE,
    )

    await db_session.refresh(operation)
    assert result.status == ProcessingOperationStatus.RETRY_WAIT
    assert result.next_attempt_at is not None
    assert operation.status == ProcessingOperationStatus.RETRY_WAIT
    assert operation.next_attempt_at == result.next_attempt_at
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.attempt_count == original_attempt_count
    assert operation.last_error_code == "TEST_FAILURE"
    assert operation.last_error == "Controlled processing failure."


@pytest.mark.parametrize(
    ("operation_type", "disposition", "attempt_count", "expected_status"),
    [
        (operation_type, disposition, attempt_count, expected_status)
        for operation_type in ProcessingOperationType
        for disposition, attempt_count, expected_status in (
            (
                ProcessingFailureDisposition.PERMANENT,
                1,
                ProcessingOperationStatus.FAILED,
            ),
            (
                ProcessingFailureDisposition.INTEGRITY,
                1,
                ProcessingOperationStatus.NEEDS_ATTENTION,
            ),
            (
                ProcessingFailureDisposition.RETRYABLE,
                8,
                ProcessingOperationStatus.NEEDS_ATTENTION,
            ),
        )
    ],
)
@pytest.mark.asyncio
async def test_non_retry_failure_transitions_clear_lease_and_schedule(
    db_session: AsyncSession,
    operation_type: ProcessingOperationType,
    disposition: ProcessingFailureDisposition,
    attempt_count: int,
    expected_status: ProcessingOperationStatus,
) -> None:
    operation = await create_processing_operation(
        db_session,
        operation_type=operation_type,
        attempt_count=attempt_count,
    )

    result = await apply_failure(db_session, make_claim(operation), disposition)

    await db_session.refresh(operation)
    assert result.status == expected_status
    assert result.next_attempt_at is None
    assert operation.status == expected_status
    assert operation.next_attempt_at is None
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.attempt_count == attempt_count
    assert operation.last_error_code == "TEST_FAILURE"
    assert operation.last_error == "Controlled processing failure."


@pytest.mark.parametrize(
    ("operation_type", "lease_owner", "lease_generation", "expired"),
    [
        (operation_type, lease_owner, lease_generation, expired)
        for operation_type in ProcessingOperationType
        for lease_owner, lease_generation, expired in (
            ("previous-worker", 1, False),
            ("worker-current", 0, False),
            ("worker-current", 1, True),
        )
    ],
)
@pytest.mark.asyncio
async def test_stale_or_expired_lease_cannot_transition_failure(
    db_session: AsyncSession,
    operation_type: ProcessingOperationType,
    lease_owner: str,
    lease_generation: int,
    expired: bool,
) -> None:
    lease_expiry = datetime.now(UTC) - timedelta(seconds=10) if expired else None
    operation = await create_processing_operation(
        db_session,
        operation_type=operation_type,
        lease_expires_at=lease_expiry,
    )
    stale_claim = make_claim(
        operation,
        lease_owner=lease_owner,
        lease_generation=lease_generation,
    )

    with pytest.raises(ProcessingFailureLeaseLostError):
        await apply_failure(db_session, stale_claim, ProcessingFailureDisposition.RETRYABLE)

    await db_session.refresh(operation)
    assert operation.status == ProcessingOperationStatus.PROCESSING
    assert operation.lease_owner == "worker-current"
    assert operation.lease_generation == 1
    persisted_operation = await load_operation_in_fresh_session(db_session, operation.id)
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == "worker-current"
    assert persisted_operation.lease_generation == 1


@pytest.mark.parametrize(
    ("operation_type", "error_code"),
    [
        (ProcessingOperationType.DOCX_EXTRACTION, "DOCX_INVALID"),
        (ProcessingOperationType.XLSX_EXTRACTION, "XLSX_UNSUPPORTED_FORMAT"),
    ],
)
@pytest.mark.asyncio
async def test_executor_persists_invalid_non_matching_asset_failure(
    db_session: AsyncSession,
    tmp_path: Path,
    operation_type: ProcessingOperationType,
    error_code: str,
) -> None:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_renewal_seconds": 3600,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    invalid_document = b"%PDF-1.7\nnot a DOCX or XLSX package"
    operation = await create_processing_operation(db_session, operation_type=operation_type)
    storage_key = str(uuid4())
    operation.file_asset.storage_key = storage_key
    operation.file_asset.size_bytes = len(invalid_document)
    await db_session.flush()
    source = tmp_path / "source.pdf"
    source.write_bytes(invalid_document)
    await storage.store(source, storage_key)

    claim = make_claim(operation)
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    executor = ProcessingOperationExecutor(session_factory, settings)

    result = await executor.process_claim(claim)

    await db_session.refresh(operation)
    assert result.outcome == ProcessingExecutionOutcome.FAILED
    assert operation.status == ProcessingOperationStatus.FAILED
    assert operation.last_error_code == error_code
    assert operation.attempt_count == 1
    assert operation.lease_generation == claim.lease_generation
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.next_attempt_at is None
    assert operation.last_attempt_finished_at is not None
    assert (Path(settings.storage_local_path) / storage_key).read_bytes() == invalid_document


@pytest.mark.asyncio
async def test_wrong_file_asset_id_cannot_transition_failure(
    db_session: AsyncSession,
) -> None:
    operation = await create_processing_operation(db_session)
    operation_id = operation.id
    claim = replace(make_claim(operation), file_asset_id=uuid4())

    with pytest.raises(ProcessingFailureLeaseLostError):
        await apply_failure(db_session, claim, ProcessingFailureDisposition.PERMANENT)

    persisted_operation = await load_operation_in_fresh_session(db_session, operation_id)
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == "worker-current"
    assert persisted_operation.lease_generation == 1
    assert persisted_operation.last_error_code is None
    assert persisted_operation.last_error is None


@pytest.mark.asyncio
async def test_wrong_operation_type_cannot_transition_failure(
    db_session: AsyncSession,
) -> None:
    operation = await create_processing_operation(db_session)
    operation_id = operation.id
    claim = replace(make_claim(operation), operation_type="unsupported_operation")

    with pytest.raises(ProcessingFailureLeaseLostError):
        await apply_failure(db_session, claim, ProcessingFailureDisposition.PERMANENT)

    persisted_operation = await load_operation_in_fresh_session(db_session, operation_id)
    assert persisted_operation is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == "worker-current"
    assert persisted_operation.lease_generation == 1
    assert persisted_operation.last_error_code is None
    assert persisted_operation.last_error is None


@pytest.mark.asyncio
async def test_missing_operation_matches_no_row_and_raises_lease_lost(
    db_session: AsyncSession,
) -> None:
    operation = await create_processing_operation(db_session)
    missing_claim = make_claim(operation, operation_id=uuid4())

    with pytest.raises(ProcessingFailureLeaseLostError):
        await apply_failure(db_session, missing_claim, ProcessingFailureDisposition.PERMANENT)


@pytest.mark.asyncio
async def test_non_processing_status_cannot_transition_failure(
    db_session: AsyncSession,
) -> None:
    operation = await create_processing_operation(db_session)
    claim = make_claim(operation)
    await db_session.execute(
        update(ProcessingOperation)
        .where(ProcessingOperation.id == operation.id)
        .values(
            status=ProcessingOperationStatus.FAILED,
            lease_owner=None,
            lease_expires_at=None,
        )
    )
    await db_session.commit()

    with pytest.raises(ProcessingFailureLeaseLostError):
        await apply_failure(db_session, claim, ProcessingFailureDisposition.PERMANENT)

    await db_session.refresh(operation)
    assert operation.status == ProcessingOperationStatus.FAILED


@pytest.mark.asyncio
async def test_service_rejects_a_caller_owned_transaction(db_session: AsyncSession) -> None:
    operation = await create_processing_operation(db_session)

    async with db_session.begin():
        with pytest.raises(ProcessingFailureTransactionError):
            await apply_failure(
                db_session,
                make_claim(operation),
                ProcessingFailureDisposition.RETRYABLE,
            )


@pytest.mark.asyncio
async def test_claim_and_failure_share_the_processing_attempt_limit(
    db_session: AsyncSession,
) -> None:
    settings = build_settings(max_attempts=1)
    operation = await create_processing_operation(
        db_session,
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
    )

    claim = await claim_next_processing_operation(
        db_session,
        worker_id="shared-limit-worker",
        lease_seconds=60,
        settings=settings,
    )
    assert claim is not None
    assert claim.attempt_count == 1

    result = await apply_failure(
        db_session,
        claim,
        ProcessingFailureDisposition.RETRYABLE,
        settings=settings,
    )

    await db_session.refresh(operation)
    assert result.status == ProcessingOperationStatus.NEEDS_ATTENTION
    assert result.next_attempt_at is None
    assert operation.attempt_count == 1


@pytest.mark.asyncio(loop_scope="module")
async def test_reclaimed_lease_rejects_stale_worker_failure_without_side_effects() -> None:
    ids = await create_committed_pending_operation()
    _, _, file_asset_id, operation_id = ids
    try:
        worker_a_claim = await claim_committed_operation("failure-worker-a")
        assert worker_a_claim is not None
        assert worker_a_claim.operation_id == operation_id

        expired_at = datetime.now(UTC) - timedelta(minutes=1)
        async with AsyncSessionFactory() as session, session.begin():
            await session.execute(
                update(ProcessingOperation)
                .where(ProcessingOperation.id == operation_id)
                .values(lease_expires_at=expired_at)
            )

        worker_b_claim = await claim_committed_operation("failure-worker-b")
        assert worker_b_claim is not None
        assert worker_b_claim.operation_id == worker_a_claim.operation_id
        assert worker_b_claim.attempt_count > worker_a_claim.attempt_count
        assert worker_b_claim.lease_generation > worker_a_claim.lease_generation
        assert worker_b_claim.lease_owner == "failure-worker-b"
        assert worker_b_claim.lease_expires_at > datetime.now(UTC)

        with pytest.raises(ProcessingFailureLeaseLostError):
            async with AsyncSessionFactory() as session:
                await apply_failure(
                    session,
                    worker_a_claim,
                    ProcessingFailureDisposition.RETRYABLE,
                )

        async with AsyncSessionFactory() as session:
            persisted_operation = await session.scalar(
                select(ProcessingOperation).where(ProcessingOperation.id == operation_id)
            )
            extraction = await session.scalar(
                select(PdfExtraction).where(PdfExtraction.file_asset_id == file_asset_id)
            )

        assert persisted_operation is not None
        assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
        assert persisted_operation.lease_owner == worker_b_claim.lease_owner
        assert persisted_operation.lease_generation == worker_b_claim.lease_generation
        assert persisted_operation.attempt_count == worker_b_claim.attempt_count
        assert persisted_operation.lease_expires_at == worker_b_claim.lease_expires_at
        assert persisted_operation.last_error_code is None
        assert persisted_operation.last_error is None
        assert extraction is None
    finally:
        await cleanup_committed_operation(*ids)
