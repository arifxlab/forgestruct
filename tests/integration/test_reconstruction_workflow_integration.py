import asyncio
import hashlib
import importlib.util
import json
from collections.abc import AsyncGenerator
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import ModuleType
from uuid import UUID, uuid4
from zipfile import ZipFile

import backend.app.services.project_inventory_admission as project_inventory_admission
import backend.app.services.reconstruction_behavior_analysis as reconstruction_behavior_analysis
import backend.app.services.reconstruction_source_analysis as reconstruction_source_analysis
import backend.app.services.reconstruction_validation as reconstruction_validation
import backend.app.services.reconstruction_workflow as reconstruction_workflow
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ModernizationOutcome,
    ModernizationRunStatus,
    ProcessingOperationEventAction,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionStage,
    ReconstructionStrategy,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_operation_event import ProcessingOperationEvent
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ModernizationPlan,
    ModernizationRun,
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionPlan,
    ReconstructionProject,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.file_purge import FilePurgeError, _finalize_project_purge
from backend.app.services.modernization_execution import (
    ModernizationAnalysisOutput,
    complete_modernization_analysis,
)
from backend.app.services.modernization_workflow import (
    ModernizationRunNotCancelableError,
    admit_modernization_run,
    cancel_modernization_run,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_completion import ProcessingCompletionLeaseLostError
from backend.app.services.processing_operation_executor import (
    ProcessingExecutionOutcome,
    ProcessingExecutionResult,
    ProcessingOperationExecutor,
)
from backend.app.services.processing_operation_failure import (
    ProcessingFailureDisposition,
    ProcessingFailureLeaseLostError,
    transition_processing_failure,
)
from backend.app.services.project_deletion import request_project_deletion
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryInputError,
    ReconstructionInventoryIntegrityError,
    ReconstructionInventoryLimitError,
    ReconstructionInventoryPathConflictError,
    coordinate_reconstruction_inventory,
)
from backend.app.services.reconstruction_source_analysis import (
    analyze_reconstruction_behavior_ui,
    analyze_reconstruction_sources,
    canonical_report_sha256,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionAnalysisArtifactError,
    ReconstructionJobTransitionError,
    ReconstructionSourceAssetNotFoundError,
    ReconstructionSourceSpec,
    ReconstructionStageTransitionError,
    ReconstructionValidationExecutionError,
    admit_reconstruction_job,
    begin_reconstruction_stage,
    cancel_reconstruction_job,
    complete_analysis_only_job,
    complete_reconstruction_stage,
    create_reconstruction_project,
    fail_reconstruction_job,
    fail_reconstruction_stage,
    get_analysis_report_revision,
    persist_analysis_report_and_plan,
    persist_analysis_report_only,
    persist_enriched_analysis_report,
    persist_reconstruction_plan,
    recover_reconstruction_job,
    run_reconstruction_planning,
    run_reconstruction_validation,
    start_reconstruction_job,
)
from backend.app.validation.contracts import (
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

CURRENT_SCHEMA_HEAD = "e8b47d2c6a19"


def load_reconstruction_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "a82d10f44c6e_add_reconstruction_workflow_records.py"
    )
    spec = importlib.util.spec_from_file_location("reconstruction_migration_integration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_reconstruction_evidence_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "c7f5a1d9e204_add_reconstruction_evidence_lineage.py"
    )
    spec = importlib.util.spec_from_file_location("reconstruction_evidence_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_artifact_lifecycle_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "f4a2d8e617bc_add_reconstruction_artifact_lifecycle.py"
    )
    spec = importlib.util.spec_from_file_location("artifact_lifecycle_migration_integration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_modernization_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "d7b1c9a4f263_add_modernization_analysis.py"
    )
    spec = importlib.util.spec_from_file_location("modernization_migration_integration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_reconstruction_analysis_operation_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "e9c2a3715f04_add_reconstruction_analysis_operation.py"
    )
    spec = importlib.util.spec_from_file_location(
        "reconstruction_analysis_migration_integration", path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_generated_revision_timestamp_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "f0b64a179c32_add_generated_revision_timestamp_defaults.py"
    )
    spec = importlib.util.spec_from_file_location("generated_revision_timestamp_integration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run_reconstruction_evidence_migration(session: AsyncSession, direction: str) -> None:
    engine = session.bind
    assert engine is not None
    if direction == "downgrade":
        await session.execute(
            text(
                "DELETE FROM processing_operations WHERE operation_type = 'reconstruction_analysis'"
            )
        )
        await session.commit()
    migration = load_reconstruction_evidence_migration()
    artifact_migration = load_artifact_lifecycle_migration()
    modernization_migration = load_modernization_migration()
    analysis_operation_migration = load_reconstruction_analysis_operation_migration()
    timestamp_migration = load_generated_revision_timestamp_migration()
    async with engine.begin() as connection:

        def run(sync_connection: Connection) -> None:
            with Operations.context(
                MigrationContext.configure(sync_connection, opts={"target_metadata": Base.metadata})
            ):
                if direction == "downgrade":
                    timestamp_migration.downgrade()
                    analysis_operation_migration.downgrade()
                    modernization_migration.downgrade()
                    artifact_migration.downgrade()
                    migration.downgrade()
                else:
                    migration.upgrade()
                    artifact_migration.upgrade()
                    modernization_migration.upgrade()
                    analysis_operation_migration.upgrade()
                    timestamp_migration.upgrade()

        await connection.run_sync(run)


@pytest_asyncio.fixture
async def reconstruction_session() -> AsyncGenerator[AsyncSession, None]:
    from backend.app.core.config import get_settings

    schema = f"test_reconstruction_{uuid4().hex}"
    engine = create_async_engine(
        get_settings().database_url.get_secret_value(),
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

            def create_schema(sync_connection: Connection) -> None:
                config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
                config.attributes["connection"] = sync_connection
                command.upgrade(config, CURRENT_SCHEMA_HEAD)

            await connection.run_sync(create_schema)
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session:
            yield session
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


@pytest_asyncio.fixture
async def modernization_session() -> AsyncGenerator[AsyncSession, None]:
    schema = f"test_modernization_{uuid4().hex}"
    settings = get_settings()
    database_url = make_url(settings.database_url.get_secret_value())
    if (
        settings.app_env != "testing"
        or database_url.drivername != "postgresql+asyncpg"
        or "test" not in (database_url.username or "").casefold()
        or database_url.host not in {"127.0.0.1", "localhost", "::1"}
        or "test" not in (database_url.database or "").casefold()
    ):
        pytest.fail("Modernization PostgreSQL integration tests require a loopback test database.")
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

            def create_schema(sync_connection: Connection) -> None:
                config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
                config.attributes["connection"] = sync_connection
                command.upgrade(config, CURRENT_SCHEMA_HEAD)

            await connection.run_sync(create_schema)
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session:
            yield session
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


@pytest.mark.asyncio
async def test_modernization_migration_downgrade_and_reupgrade(
    modernization_session: AsyncSession,
) -> None:
    engine = modernization_session.bind
    assert engine is not None
    async with engine.begin() as connection:

        def downgrade_and_reupgrade(sync_connection: Connection) -> None:
            config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
            config.attributes["connection"] = sync_connection
            command.downgrade(config, "f4a2d8e617bc")
            command.upgrade(config, "f0b64a179c32")

        await connection.run_sync(downgrade_and_reupgrade)
        version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
        modernization_table = await connection.scalar(
            text("SELECT to_regclass('modernization_runs') IS NOT NULL")
        )
    assert version == "f0b64a179c32"
    assert modernization_table is True


async def make_job(
    session: AsyncSession, *, mode: ReconstructionMode = ReconstructionMode.RECONSTRUCTION
):
    workspace = Workspace(name=f"Reconstruction {uuid4()}")
    user = User(email=f"reconstruction-{uuid4()}@example.com", password_hash="test-hash")
    session.add_all([workspace, user])
    await session.flush()
    project = Project(workspace_id=workspace.id, name=f"Project {uuid4()}")
    session.add_all(
        [
            project,
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
            ),
        ]
    )
    await session.flush()
    asset = FileAsset(
        project_id=project.id,
        original_filename="source.html",
        original_extension="html",
        declared_media_type="text/html",
        size_bytes=100,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=f"reconstruction/{uuid4()}/source.html",
        status=FileAssetStatus.AVAILABLE,
    )
    session.add(asset)
    await session.commit()
    reconstruction_project = await create_reconstruction_project(
        session, project_id=project.id, created_by_user_id=user.id, display_name="Test session"
    )
    job = await admit_reconstruction_job(
        session,
        project_id=project.id,
        reconstruction_project_id=reconstruction_project.id,
        strategy=ReconstructionStrategy.FAITHFUL,
        reconstruction_mode=mode,
        sources=[ReconstructionSourceSpec(asset.id, "index.html", "primary")],
    )
    return job, reconstruction_project, asset


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_before_failure", [False, True])
async def test_exhausted_analysis_recovery_fails_job_and_operation_atomically(
    modernization_session: AsyncSession,
    cancel_before_failure: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _, _ = await make_job(modernization_session)
    settings = get_settings().model_copy(update={"processing_worker_lease_renewal_seconds": 3600})
    initial_claim = await claim_next_processing_operation(
        modernization_session,
        worker_id="analysis-initial-worker",
        lease_seconds=60,
        settings=settings,
    )
    assert initial_claim is not None
    assert initial_claim.operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value

    await start_reconstruction_job(modernization_session, job.id)
    checkpoint = await begin_reconstruction_stage(
        modernization_session,
        job_id=job.id,
        stage=ReconstructionStage.CLASSIFICATION,
        max_attempts=1,
    )
    await reconstruction_workflow.bind_reconstruction_analysis_processing_claim(
        modernization_session,
        job_id=job.id,
        stage=ReconstructionStage.CLASSIFICATION,
        claim=initial_claim,
    )
    await modernization_session.execute(
        update(ProcessingOperation)
        .where(ProcessingOperation.id == initial_claim.operation_id)
        .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
    )
    await modernization_session.commit()

    recovery_claim = await claim_next_processing_operation(
        modernization_session,
        worker_id="analysis-recovery-worker",
        lease_seconds=60,
        settings=settings,
    )
    assert recovery_claim is not None
    assert recovery_claim.operation_id == initial_claim.operation_id
    assert recovery_claim.lease_generation > initial_claim.lease_generation
    assert recovery_claim.attempt_count > initial_claim.attempt_count

    session_factory = async_sessionmaker(
        bind=modernization_session.bind,
        expire_on_commit=False,
        autoflush=False,
    )
    executor = ProcessingOperationExecutor(session_factory, settings)
    if cancel_before_failure:
        transition_failure = executor._transition_failure

        async def cancel_before_failure_transition(
            claim: ProcessingClaim,
            error: Exception,
            lease_lost: asyncio.Event,
        ) -> ProcessingExecutionResult:
            async with session_factory() as session:
                await cancel_reconstruction_job(session, job.id)
            return await transition_failure(claim, error, lease_lost)

        monkeypatch.setattr(executor, "_transition_failure", cancel_before_failure_transition)
    result = await executor.process_claim(recovery_claim)
    if cancel_before_failure:
        monkeypatch.setattr(executor, "_transition_failure", transition_failure)

    await modernization_session.refresh(job)
    operation = await modernization_session.get(ProcessingOperation, recovery_claim.operation_id)
    assert operation is not None
    await modernization_session.refresh(operation)
    assert job.current_stage is None
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    await modernization_session.refresh(checkpoint)
    if cancel_before_failure:
        assert result.outcome == ProcessingExecutionOutcome.LEASE_LOST
        assert job.status == ReconstructionJobStatus.CANCELED
        assert job.outcome == ReconstructionOutcome.CANCELED
        assert operation.status == ProcessingOperationStatus.CANCELLED
        assert operation.last_error_code == "RECONSTRUCTION_JOB_CANCELED"
        assert checkpoint.status == ReconstructionCheckpointStatus.SKIPPED
    else:
        assert result.outcome == ProcessingExecutionOutcome.FAILED
        assert job.status == ReconstructionJobStatus.FAILED
        assert job.outcome == ReconstructionOutcome.FAILURE
        assert operation.status == ProcessingOperationStatus.FAILED
        assert operation.last_error_code == "RECONSTRUCTION_ANALYSIS_LIMIT_OR_STATE_ERROR"
        assert checkpoint.status == ReconstructionCheckpointStatus.FAILED
    assert await modernization_session.scalar(
        select(func.count(ReconstructionStageAttempt.id)).where(
            ReconstructionStageAttempt.reconstruction_job_id == job.id,
            ReconstructionStageAttempt.stage == ReconstructionStage.CLASSIFICATION,
        )
    ) == (0 if cancel_before_failure else 1)

    await modernization_session.commit()
    assert (
        await claim_next_processing_operation(
            modernization_session,
            worker_id="analysis-after-failure-worker",
            lease_seconds=60,
            settings=settings,
        )
    ) is None

    with pytest.raises(ProcessingFailureLeaseLostError):
        await transition_processing_failure(
            modernization_session,
            recovery_claim,
            disposition=ProcessingFailureDisposition.PERMANENT,
            error_code="REPLAYED_ANALYSIS_FAILURE",
            error_message="A replayed failure must not change a terminal operation.",
            settings=settings,
        )

    stale_result = await executor.process_claim(initial_claim)
    assert stale_result.outcome == ProcessingExecutionOutcome.LEASE_LOST
    await modernization_session.refresh(job)
    await modernization_session.refresh(operation)
    if cancel_before_failure:
        assert job.status == ReconstructionJobStatus.CANCELED
        assert operation.status == ProcessingOperationStatus.CANCELLED
        assert operation.last_error_code == "RECONSTRUCTION_JOB_CANCELED"
    else:
        assert job.status == ReconstructionJobStatus.FAILED
        assert operation.status == ProcessingOperationStatus.FAILED
        assert operation.last_error_code == "RECONSTRUCTION_ANALYSIS_LIMIT_OR_STATE_ERROR"
    assert await modernization_session.scalar(
        select(func.count(ReconstructionStageAttempt.id)).where(
            ReconstructionStageAttempt.reconstruction_job_id == job.id,
            ReconstructionStageAttempt.stage == ReconstructionStage.CLASSIFICATION,
        )
    ) == (0 if cancel_before_failure else 1)


async def make_planning_ready_job(
    session: AsyncSession,
    *,
    mode: ReconstructionMode = ReconstructionMode.RECONSTRUCTION,
):
    job, _, _ = await make_job(session, mode=mode)
    await start_reconstruction_job(session, job.id)
    for stage in (
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ):
        checkpoint = await begin_reconstruction_stage(session, job_id=job.id, stage=stage)
        await complete_reconstruction_stage(
            session,
            job_id=job.id,
            stage=stage,
            attempt_number=checkpoint.attempt_count,
        )
    source_payload: dict[str, object] = {
        "schema_version": 1,
        "manifest_sha256": job.manifest_sha256,
        "classification": {},
        "entries": [],
        "references": [],
        "dependencies": [],
        "limitations": [],
        "findings": [],
    }
    source_report = await persist_analysis_report_only(
        session,
        job_id=job.id,
        report_payload=source_payload,
    )
    behavior_checkpoint = await begin_reconstruction_stage(
        session,
        job_id=job.id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    enriched_report = await persist_enriched_analysis_report(
        session,
        job_id=job.id,
        parent_report_id=source_report.id,
        parent_report_sha256=source_report.content_sha256,
        report_payload={
            **source_payload,
            "behavior_ui": {
                "schema_version": 1,
                "analyzer_version": "test-analyzer",
                "source_manifest_sha256": job.manifest_sha256,
                "evidence": [],
                "limitations": [],
            },
        },
        attempt_number=behavior_checkpoint.attempt_count,
    )
    return job, enriched_report


async def make_validation_ready_job(session: AsyncSession):
    job, enriched_report = await make_planning_ready_job(session)
    await run_reconstruction_planning(session, job_id=job.id)
    generation_checkpoint = await begin_reconstruction_stage(
        session,
        job_id=job.id,
        stage=ReconstructionStage.GENERATION,
    )
    await complete_reconstruction_stage(
        session,
        job_id=job.id,
        stage=ReconstructionStage.GENERATION,
        attempt_number=generation_checkpoint.attempt_count,
    )
    return job, enriched_report


def make_validation_result(
    job: ReconstructionJob,
    profile: ValidationProfile,
    *,
    status: ValidationExecutionStatus = ValidationExecutionStatus.SUCCEEDED,
    exit_code: int | None = 0,
    cleanup_succeeded: bool = True,
    diagnostics: tuple[str, ...] = (),
) -> ValidationExecutionResult:
    return ValidationExecutionResult(
        execution_id=uuid4(),
        profile=profile,
        status=status,
        exit_code=exit_code,
        input_sha256="d" * 64,
        source_manifest_sha256=job.manifest_sha256,
        profile_version="fixed-static-profile-v1",
        runtime_version="docker-runtime-test-v1",
        diagnostics=diagnostics,
        cleanup_succeeded=cleanup_succeeded,
    )


async def make_behavior_job(session: AsyncSession, archive_bytes: bytes):
    workspace = Workspace(name=f"Behavior reconstruction {uuid4()}")
    user = User(email=f"behavior-{uuid4()}@example.com", password_hash="test-hash")
    session.add_all([workspace, user])
    await session.flush()
    project = Project(workspace_id=workspace.id, name=f"Behavior project {uuid4()}")
    session.add_all(
        [
            project,
            WorkspaceMembership(
                workspace_id=workspace.id,
                user_id=user.id,
                role=WorkspaceRole.OWNER,
            ),
        ]
    )
    await session.flush()
    asset = FileAsset(
        project_id=project.id,
        original_filename="source.zip",
        original_extension="zip",
        declared_media_type="application/zip",
        size_bytes=len(archive_bytes),
        sha256=hashlib.sha256(archive_bytes).hexdigest(),
        storage_backend="local",
        storage_key=f"reconstruction/{uuid4()}/source.zip",
        status=FileAssetStatus.AVAILABLE,
    )
    session.add(asset)
    await session.commit()
    reconstruction_project = await create_reconstruction_project(
        session,
        project_id=project.id,
        created_by_user_id=user.id,
        display_name="Behavior test session",
    )
    job = await admit_reconstruction_job(
        session,
        project_id=project.id,
        reconstruction_project_id=reconstruction_project.id,
        strategy=ReconstructionStrategy.FAITHFUL,
        reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
        sources=[ReconstructionSourceSpec(asset.id, "source.zip", "primary")],
    )
    return job, asset


def make_behavior_archive() -> bytes:
    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w") as archive:
        archive.writestr(
            "index.html",
            """<!doctype html><html><head><title>Catalog</title></head>
            <body><main><h1>Items</h1><a href='about.html'>About</a>
            <form><input name='query'><button>Search</button></form></main></body></html>""",
        )
        archive.writestr("about.html", "<main><h1>About</h1></main>")
        archive.writestr("styles.css", ".layout { display: grid; gap: 1rem; }")
        archive.writestr(
            "src/main.tsx",
            """import { View } from './view';
            const [value, setValue] = useState('');
            export const App = () => <form onSubmit={submit}>
              <button onClick={save}>Save</button>
            </form>;
            navigate('/about.html'); fetch('/api/items');""",
        )
        archive.writestr("src/view.tsx", "export const View = () => null;")
    return archive_buffer.getvalue()


class _MemoryStorageBackend:
    def __init__(self, content: bytes) -> None:
        self.content = content

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        destination.write_bytes(self.content)


@pytest.mark.asyncio
async def test_order_and_analysis_only_invariants(reconstruction_session: AsyncSession) -> None:
    job, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    with pytest.raises(ReconstructionStageTransitionError, match="Planning requires"):
        await begin_reconstruction_stage(
            reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
        )
    for prohibited in (
        ReconstructionStage.GENERATION,
        ReconstructionStage.VALIDATION,
        ReconstructionStage.REPAIR,
        ReconstructionStage.PACKAGING,
    ):
        with pytest.raises(ReconstructionStageTransitionError, match="Analysis-only"):
            await begin_reconstruction_stage(
                reconstruction_session, job_id=job_id, stage=prohibited
            )
    for stage in (
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ):
        checkpoint = await begin_reconstruction_stage(
            reconstruction_session, job_id=job_id, stage=stage
        )
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=stage,
            attempt_number=checkpoint.attempt_count,
        )
    source_report = await persist_analysis_report_only(
        reconstruction_session,
        job_id=job_id,
        report_payload={"source": {"manifest_sha256": job.manifest_sha256}},
    )
    behavior_checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    enriched_report = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=source_report.id,
        parent_report_sha256=source_report.content_sha256,
        report_payload={**source_report.payload, "behavior_ui": {"evidence": []}},
        attempt_number=behavior_checkpoint.attempt_count,
    )
    planning_checkpoint = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
    )
    await persist_reconstruction_plan(
        reconstruction_session,
        job_id=job_id,
        analysis_report_id=enriched_report.id,
        analysis_report_sha256=enriched_report.content_sha256,
        plan_payload={"tasks": []},
        attempt_number=planning_checkpoint.attempt_count,
    )
    completed = await complete_analysis_only_job(reconstruction_session, job_id)
    assert completed.status == ReconstructionJobStatus.SUCCEEDED
    assert completed.outcome == ReconstructionOutcome.ANALYSIS_ONLY


@pytest.mark.asyncio
async def test_planning_runner_persists_exact_report_lineage_and_replays_idempotently(
    reconstruction_session: AsyncSession,
) -> None:
    job, enriched_report = await make_planning_ready_job(
        reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY
    )

    plan = await run_reconstruction_planning(reconstruction_session, job_id=job.id)
    replayed = await run_reconstruction_planning(reconstruction_session, job_id=job.id)

    assert plan.id == replayed.id
    assert plan.revision == replayed.revision == 1
    assert plan.analysis_report_id == enriched_report.id
    assert plan.analysis_report_revision == enriched_report.revision == 2
    assert plan.analysis_report_sha256 == enriched_report.content_sha256
    assert plan.payload["lineage"]["analysis_report_id"] == str(enriched_report.id)
    assert plan.payload["lineage"]["analysis_report_revision"] == 2
    assert plan.payload["lineage"]["analysis_report_sha256"] == enriched_report.content_sha256
    assert plan.payload["lineage"]["source_manifest_sha256"] == job.manifest_sha256
    assert plan.payload["lineage"]["strategy"] == job.strategy.value

    persisted_plans = (
        await reconstruction_session.scalars(
            select(ReconstructionPlan).where(ReconstructionPlan.reconstruction_job_id == job.id)
        )
    ).all()
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job.id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.PLANNING,
        )
    )
    assert len(persisted_plans) == 1
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 1
    assert checkpoint.checkpoint_data["analysis_report_id"] == str(enriched_report.id)
    assert checkpoint.checkpoint_data["content_sha256"] == plan.content_sha256
    await reconstruction_session.commit()
    completed = await complete_analysis_only_job(reconstruction_session, job.id)
    assert completed.status == ReconstructionJobStatus.SUCCEEDED
    assert completed.outcome == ReconstructionOutcome.ANALYSIS_ONLY


@pytest.mark.asyncio
async def test_planning_failure_is_recorded_and_retry_reuses_pinned_report(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, enriched_report = await make_planning_ready_job(reconstruction_session)
    original_planner = reconstruction_workflow.build_reconstruction_plan

    def fail_planning(*args, **kwargs):
        raise RuntimeError("deterministic planner failure")

    monkeypatch.setattr(reconstruction_workflow, "build_reconstruction_plan", fail_planning)
    with pytest.raises(RuntimeError, match="deterministic planner failure"):
        await run_reconstruction_planning(reconstruction_session, job_id=job.id)

    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job.id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.PLANNING,
        )
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.FAILED
    assert checkpoint.attempt_count == 1
    assert checkpoint.last_error_code == "planning_attempt_failed"
    assert checkpoint.checkpoint_data["analysis_report_id"] == str(enriched_report.id)
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionPlan.id).where(ReconstructionPlan.reconstruction_job_id == job.id)
        )
        is None
    )
    await reconstruction_session.commit()

    monkeypatch.setattr(reconstruction_workflow, "build_reconstruction_plan", original_planner)
    plan = await run_reconstruction_planning(reconstruction_session, job_id=job.id)
    assert plan.analysis_report_id == enriched_report.id
    assert plan.revision == 1
    retry_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job.id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.PLANNING,
        )
    )
    assert retry_checkpoint is not None
    assert retry_checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert retry_checkpoint.attempt_count == 2
    attempts = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt)
            .where(ReconstructionStageAttempt.reconstruction_job_id == job.id)
            .order_by(ReconstructionStageAttempt.attempt_number)
        )
    ).all()
    assert len(attempts) == 1
    assert attempts[0].stage == ReconstructionStage.PLANNING
    assert attempts[0].error_code == "planning_attempt_failed"


@pytest.mark.asyncio
async def test_recovered_planning_attempt_fences_stale_worker(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _ = await make_planning_ready_job(reconstruction_session)
    job_id = job.id
    await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.PLANNING,
    )
    entered_persist = asyncio.Event()
    release_persist = asyncio.Event()
    original_persist = reconstruction_workflow.persist_reconstruction_plan

    async def delayed_persist(*args, **kwargs):
        entered_persist.set()
        await release_persist.wait()
        return await original_persist(*args, **kwargs)

    monkeypatch.setattr(reconstruction_workflow, "persist_reconstruction_plan", delayed_persist)
    stale_worker = asyncio.create_task(
        run_reconstruction_planning(reconstruction_session, job_id=job_id)
    )
    await asyncio.wait_for(entered_persist.wait(), timeout=10)
    factory = async_sessionmaker(
        bind=reconstruction_session.bind,
        expire_on_commit=False,
        autoflush=False,
    )
    async with factory() as recovery_session:
        recovered = await recover_reconstruction_job(recovery_session, job_id)
        assert recovered.attempt_count == 2

    release_persist.set()
    with pytest.raises(ReconstructionStageTransitionError, match="stale"):
        await stale_worker
    monkeypatch.setattr(reconstruction_workflow, "persist_reconstruction_plan", original_persist)
    plan = await run_reconstruction_planning(reconstruction_session, job_id=job_id)
    assert plan.revision == 1
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.PLANNING,
        )
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 2
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionPlan.id).where(ReconstructionPlan.reconstruction_job_id == job_id)
        )
        == plan.id
    )


@pytest.mark.asyncio
async def test_planning_rejects_a_missing_pinned_report_without_fallback(
    reconstruction_session: AsyncSession,
) -> None:
    job, _ = await make_planning_ready_job(reconstruction_session)
    job_id = job.id
    await reconstruction_session.execute(
        update(ReconstructionJob)
        .where(ReconstructionJob.id == job_id)
        .values(analysis_report_id=None)
    )
    await reconstruction_session.commit()

    with pytest.raises(
        ReconstructionStageTransitionError, match="successfully finalized enriched report"
    ):
        await run_reconstruction_planning(reconstruction_session, job_id=job_id)
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionPlan.id).where(ReconstructionPlan.reconstruction_job_id == job_id)
        )
        is None
    )
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionStageCheckpoint.id).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.PLANNING,
            )
        )
        is None
    )


@pytest.mark.asyncio
async def test_validation_runner_persists_bounded_lineage_and_replays_idempotently(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, enriched_report = await make_validation_ready_job(reconstruction_session)
    calls = 0

    async def execute_validation(session, *, job_id, profile):
        nonlocal calls
        calls += 1
        assert job_id == job.id
        return make_validation_result(job, profile)

    monkeypatch.setattr(
        reconstruction_validation,
        "execute_reconstruction_validation",
        execute_validation,
    )
    result = await run_reconstruction_validation(
        reconstruction_session,
        job_id=job.id,
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
    )
    replayed = await run_reconstruction_validation(
        reconstruction_session,
        job_id=job.id,
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
    )

    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job.id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
        )
    )
    assert result == replayed
    assert calls == 1
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 1
    assert checkpoint.checkpoint_data["source_kind"] == "registered_uploads"
    assert checkpoint.checkpoint_data["profile"] == ValidationProfile.JAVASCRIPT_SYNTAX.value
    assert checkpoint.checkpoint_data["source_manifest_sha256"] == job.manifest_sha256
    assert (
        checkpoint.checkpoint_data["source_manifest_sha256"]
        == enriched_report.source_manifest_sha256
    )
    assert checkpoint.checkpoint_data["input_sha256"] == "d" * 64
    assert checkpoint.checkpoint_data["execution_id"] == str(result.execution_id)
    assert checkpoint.checkpoint_data["cleanup_succeeded"] is True


@pytest.mark.asyncio
async def test_validation_failure_retry_pins_profile_and_preserves_prior_artifacts(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, enriched_report = await make_validation_ready_job(reconstruction_session)
    job_id = job.id
    enriched_report_id = enriched_report.id
    initial_plan_id = job.reconstruction_plan_id
    calls = 0

    async def execute_validation(session, *, job_id, profile):
        nonlocal calls
        calls += 1
        if calls == 1:
            return make_validation_result(
                job,
                profile,
                status=ValidationExecutionStatus.FAILED,
                exit_code=1,
                diagnostics=("syntax error",),
            )
        return make_validation_result(job, profile)

    monkeypatch.setattr(
        reconstruction_validation,
        "execute_reconstruction_validation",
        execute_validation,
    )
    with pytest.raises(ReconstructionValidationExecutionError, match="did not complete"):
        await run_reconstruction_validation(
            reconstruction_session,
            job_id=job_id,
            profile=ValidationProfile.JAVASCRIPT_SYNTAX,
        )

    failed_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
        )
    )
    assert failed_checkpoint is not None
    assert failed_checkpoint.status == ReconstructionCheckpointStatus.FAILED
    assert failed_checkpoint.attempt_count == 1
    assert failed_checkpoint.checkpoint_data["status"] == ValidationExecutionStatus.FAILED.value
    assert failed_checkpoint.checkpoint_data["source_manifest_sha256"] == job.manifest_sha256
    assert failed_checkpoint.checkpoint_data["diagnostics"] == ["syntax error"]
    await reconstruction_session.commit()

    with pytest.raises(ReconstructionStageTransitionError, match="originally pinned"):
        await run_reconstruction_validation(
            reconstruction_session,
            job_id=job_id,
            profile=ValidationProfile.TYPESCRIPT_SYNTAX,
        )
    assert calls == 1

    result = await run_reconstruction_validation(
        reconstruction_session,
        job_id=job_id,
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
    )
    assert result.status == ValidationExecutionStatus.SUCCEEDED
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
        )
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 2
    assert job.reconstruction_plan_id == initial_plan_id
    assert job.analysis_report_id == enriched_report_id
    assert calls == 2


@pytest.mark.asyncio
async def test_recovered_validation_attempt_fences_stale_worker(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _ = await make_validation_ready_job(reconstruction_session)
    job_id = job.id
    source_manifest_sha256 = job.manifest_sha256
    entered_runtime = asyncio.Event()
    release_runtime = asyncio.Event()
    calls = 0

    async def delayed_validation(session, *, job_id, profile):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered_runtime.set()
            await release_runtime.wait()
        return ValidationExecutionResult(
            execution_id=uuid4(),
            profile=profile,
            status=ValidationExecutionStatus.SUCCEEDED,
            exit_code=0,
            input_sha256="d" * 64,
            source_manifest_sha256=source_manifest_sha256,
            profile_version="fixed-static-profile-v1",
            runtime_version="docker-runtime-test-v1",
            diagnostics=(),
            cleanup_succeeded=True,
        )

    monkeypatch.setattr(
        reconstruction_validation,
        "execute_reconstruction_validation",
        delayed_validation,
    )
    stale_worker = asyncio.create_task(
        run_reconstruction_validation(
            reconstruction_session,
            job_id=job_id,
            profile=ValidationProfile.TYPESCRIPT_SYNTAX,
        )
    )
    await asyncio.wait_for(entered_runtime.wait(), timeout=10)
    factory = async_sessionmaker(
        bind=reconstruction_session.bind,
        expire_on_commit=False,
        autoflush=False,
    )
    async with factory() as recovery_session:
        recovered = await recover_reconstruction_job(recovery_session, job_id)
        assert recovered.attempt_count == 2

    release_runtime.set()
    with pytest.raises(ReconstructionStageTransitionError, match="stale"):
        await stale_worker
    result = await run_reconstruction_validation(
        reconstruction_session,
        job_id=job_id,
        profile=ValidationProfile.TYPESCRIPT_SYNTAX,
    )
    assert result.status == ValidationExecutionStatus.SUCCEEDED
    assert calls == 2
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
        )
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 2


@pytest.mark.asyncio
async def test_validation_runner_does_not_change_analysis_only_restrictions(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _, _ = await make_job(
        reconstruction_session,
        mode=ReconstructionMode.ANALYSIS_ONLY,
    )
    job_id = job.id

    async def unexpected_validation(*args, **kwargs):
        raise AssertionError("Analysis-only jobs must not invoke the validation broker.")

    monkeypatch.setattr(
        reconstruction_validation,
        "execute_reconstruction_validation",
        unexpected_validation,
    )
    with pytest.raises(ReconstructionStageTransitionError):
        await run_reconstruction_validation(
            reconstruction_session,
            job_id=job_id,
            profile=ValidationProfile.JAVASCRIPT_SYNTAX,
        )
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionStageCheckpoint.id).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
            )
        )
        is None
    )


@pytest.mark.asyncio
async def test_reconstruction_stages_follow_the_defined_order(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    for stage in (
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ):
        checkpoint = await begin_reconstruction_stage(
            reconstruction_session, job_id=job_id, stage=stage
        )
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=checkpoint.stage,
            attempt_number=checkpoint.attempt_count,
        )
    source_report = await persist_analysis_report_only(
        reconstruction_session,
        job_id=job_id,
        report_payload={"source": {"manifest_sha256": job.manifest_sha256}},
    )
    behavior_checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    enriched_report = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=source_report.id,
        parent_report_sha256=source_report.content_sha256,
        report_payload={**source_report.payload, "behavior_ui": {"evidence": []}},
        attempt_number=behavior_checkpoint.attempt_count,
    )
    planning_checkpoint = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
    )
    await persist_reconstruction_plan(
        reconstruction_session,
        job_id=job_id,
        analysis_report_id=enriched_report.id,
        analysis_report_sha256=enriched_report.content_sha256,
        plan_payload={"tasks": []},
        attempt_number=planning_checkpoint.attempt_count,
    )
    with pytest.raises(
        ReconstructionStageTransitionError,
        match="Only the next stage in lifecycle order",
    ):
        await begin_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.CLASSIFICATION,
        )


@pytest.mark.asyncio
async def test_stage_recovery_and_retry_preserve_checkpoint_progress(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    checkpoint = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.CLASSIFICATION
    )
    checkpoint.checkpoint_data = {"inventory_cursor": 4}
    await reconstruction_session.commit()
    recovered = await recover_reconstruction_job(reconstruction_session, job_id)
    assert recovered.attempt_count == 2
    assert recovered.recovery_count == 1
    assert recovered.checkpoint_data == {"inventory_cursor": 4}
    current_attempt = recovered.attempt_count
    with pytest.raises(ReconstructionStageTransitionError, match="attempt is stale"):
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.CLASSIFICATION,
            attempt_number=1,
        )
    with pytest.raises(ReconstructionStageTransitionError, match="attempt is stale"):
        await fail_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.CLASSIFICATION,
            attempt_number=1,
            error_code="STALE",
            error="Stale worker failure.",
        )
    await fail_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.CLASSIFICATION,
        attempt_number=current_attempt,
        error_code="RETRYABLE",
        error="Transient failure",
    )
    retried = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.CLASSIFICATION
    )
    assert retried.attempt_count == 3


@pytest.mark.asyncio
async def test_analysis_only_cannot_complete_with_missing_or_failed_stages(
    reconstruction_session: AsyncSession,
) -> None:
    missing_job, _, _ = await make_job(
        reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY
    )
    await start_reconstruction_job(reconstruction_session, missing_job.id)
    await persist_analysis_report_and_plan(
        reconstruction_session, job_id=missing_job.id, report_payload={}, plan_payload={}
    )
    with pytest.raises(ReconstructionJobTransitionError, match="analysis stages"):
        await complete_analysis_only_job(reconstruction_session, missing_job.id)

    failed_job, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    await start_reconstruction_job(reconstruction_session, failed_job.id)
    checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=failed_job.id,
        stage=ReconstructionStage.CLASSIFICATION,
    )
    await fail_reconstruction_stage(
        reconstruction_session,
        job_id=failed_job.id,
        stage=checkpoint.stage,
        attempt_number=checkpoint.attempt_count,
        error_code="ANALYSIS_FAILED",
        error="Classification did not complete.",
    )
    await persist_analysis_report_and_plan(
        reconstruction_session, job_id=failed_job.id, report_payload={}, plan_payload={}
    )
    with pytest.raises(ReconstructionJobTransitionError, match="running analysis-only"):
        await complete_analysis_only_job(reconstruction_session, failed_job.id)


@pytest.mark.asyncio
async def test_analysis_only_rejects_existing_prohibited_checkpoint(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    await start_reconstruction_job(reconstruction_session, job.id)
    await persist_analysis_report_and_plan(
        reconstruction_session, job_id=job.id, report_payload={}, plan_payload={}
    )
    reconstruction_session.add(
        ReconstructionStageCheckpoint(
            reconstruction_job_id=job.id,
            stage=ReconstructionStage.GENERATION,
            status=ReconstructionCheckpointStatus.FAILED,
            attempt_count=1,
            max_attempts=1,
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
    )
    await reconstruction_session.commit()
    with pytest.raises(ReconstructionJobTransitionError, match="prohibited"):
        await complete_analysis_only_job(reconstruction_session, job.id)


@pytest.mark.asyncio
async def test_failure_and_cancellation_close_active_checkpoints(
    reconstruction_session: AsyncSession,
) -> None:
    failed_job, _, _ = await make_job(reconstruction_session)
    await start_reconstruction_job(reconstruction_session, failed_job.id)
    await begin_reconstruction_stage(
        reconstruction_session, job_id=failed_job.id, stage=ReconstructionStage.CLASSIFICATION
    )
    failed = await fail_reconstruction_job(reconstruction_session, failed_job.id)
    failed_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == failed_job.id
        )
    )
    assert failed.status == ReconstructionJobStatus.FAILED
    assert (
        failed_checkpoint is not None
        and failed_checkpoint.status == ReconstructionCheckpointStatus.FAILED
    )
    assert failed_checkpoint.finished_at is not None

    canceled_job, _, _ = await make_job(reconstruction_session)
    await start_reconstruction_job(reconstruction_session, canceled_job.id)
    await begin_reconstruction_stage(
        reconstruction_session, job_id=canceled_job.id, stage=ReconstructionStage.CLASSIFICATION
    )
    canceled = await cancel_reconstruction_job(reconstruction_session, canceled_job.id)
    canceled_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == canceled_job.id
        )
    )
    assert canceled.status == ReconstructionJobStatus.CANCELED
    assert (
        canceled_checkpoint is not None
        and canceled_checkpoint.status == ReconstructionCheckpointStatus.SKIPPED
    )
    assert canceled_checkpoint.finished_at is not None


@pytest.mark.asyncio
async def test_failed_attempt_evidence_is_not_overwritten(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    await start_reconstruction_job(reconstruction_session, job.id)
    for message in ("first failure", "second failure"):
        checkpoint = await begin_reconstruction_stage(
            reconstruction_session, job_id=job.id, stage=ReconstructionStage.CLASSIFICATION
        )
        await fail_reconstruction_stage(
            reconstruction_session,
            job_id=job.id,
            stage=checkpoint.stage,
            attempt_number=checkpoint.attempt_count,
            error_code="TEST",
            error=message,
        )
    attempts = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt)
            .where(ReconstructionStageAttempt.reconstruction_job_id == job.id)
            .order_by(ReconstructionStageAttempt.attempt_number)
        )
    ).all()
    assert [attempt.error for attempt in attempts] == ["first failure", "second failure"]
    assert [attempt.attempt_number for attempt in attempts] == [1, 2]


@pytest.mark.asyncio
async def test_job_report_plan_pointers_cannot_cross_jobs(
    reconstruction_session: AsyncSession,
) -> None:
    first, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    second, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    await start_reconstruction_job(reconstruction_session, first.id)
    await persist_analysis_report_and_plan(
        reconstruction_session, job_id=first.id, report_payload={}, plan_payload={}
    )
    await start_reconstruction_job(reconstruction_session, second.id)
    second_report, second_plan = await persist_analysis_report_and_plan(
        reconstruction_session, job_id=second.id, report_payload={}, plan_payload={}
    )
    await reconstruction_session.refresh(first)
    first.analysis_report_id = second_report.id
    first.reconstruction_plan_id = second_plan.id
    with pytest.raises(IntegrityError):
        await reconstruction_session.flush()
    await reconstruction_session.rollback()


@pytest.mark.asyncio
async def test_mode_and_outcome_constraints_apply_in_both_directions(
    reconstruction_session: AsyncSession,
) -> None:
    analysis_job, _, _ = await make_job(
        reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY
    )
    analysis_job.status = ReconstructionJobStatus.SUCCEEDED
    analysis_job.outcome = ReconstructionOutcome.SUCCESS
    with pytest.raises(IntegrityError):
        await reconstruction_session.flush()
    await reconstruction_session.rollback()

    reconstruction_job, _, _ = await make_job(reconstruction_session)
    reconstruction_id = reconstruction_job.id
    await start_reconstruction_job(reconstruction_session, reconstruction_id)
    await persist_analysis_report_and_plan(
        reconstruction_session, job_id=reconstruction_id, report_payload={}, plan_payload={}
    )
    await reconstruction_session.refresh(reconstruction_job)
    reconstruction_job.status = ReconstructionJobStatus.SUCCEEDED
    reconstruction_job.outcome = ReconstructionOutcome.ANALYSIS_ONLY
    with pytest.raises(IntegrityError):
        await reconstruction_session.flush()
    await reconstruction_session.rollback()


@pytest.mark.asyncio
async def test_multi_source_manifest_pins_hashes_and_rejects_cross_project_assets(
    reconstruction_session: AsyncSession,
) -> None:
    job, reconstruction_project, source_asset = await make_job(reconstruction_session)
    project_id = reconstruction_project.project_id
    reconstruction_project_id = reconstruction_project.id
    original_job_manifest = job.manifest_sha256
    source_asset_id = source_asset.id
    original_hash = source_asset.sha256

    workspace = Workspace(name=f"Foreign workspace {uuid4()}")
    reconstruction_session.add(workspace)
    await reconstruction_session.flush()
    foreign_project = Project(workspace_id=workspace.id, name=f"Foreign project {uuid4()}")
    reconstruction_session.add(foreign_project)
    await reconstruction_session.flush()
    foreign_asset = FileAsset(
        project_id=foreign_project.id,
        original_filename="other.html",
        original_extension="html",
        declared_media_type="text/html",
        size_bytes=5,
        sha256="b" * 64,
        storage_backend="local",
        storage_key=f"reconstruction/{uuid4()}/other.html",
        status=FileAssetStatus.AVAILABLE,
    )
    second_asset = FileAsset(
        project_id=project_id,
        original_filename="style.css",
        original_extension="css",
        declared_media_type="text/css",
        size_bytes=7,
        sha256="c" * 64,
        storage_backend="local",
        storage_key=f"reconstruction/{uuid4()}/style.css",
        status=FileAssetStatus.AVAILABLE,
    )
    reconstruction_session.add_all([foreign_asset, second_asset])
    await reconstruction_session.commit()
    foreign_asset_id = foreign_asset.id
    second_asset_id = second_asset.id

    multi_source_job = await admit_reconstruction_job(
        reconstruction_session,
        project_id=project_id,
        reconstruction_project_id=reconstruction_project_id,
        strategy=ReconstructionStrategy.FAITHFUL,
        reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
        sources=[
            ReconstructionSourceSpec(source_asset_id, "index.html", "primary"),
            ReconstructionSourceSpec(second_asset_id, "assets/site.css", "asset"),
        ],
    )
    assert multi_source_job.source_count == 2
    multi_source_job_id = multi_source_job.id
    multi_source_manifest = multi_source_job.manifest_sha256
    entries = (
        await reconstruction_session.scalars(
            select(ReconstructionJobSource).where(
                ReconstructionJobSource.reconstruction_job_id == multi_source_job_id
            )
        )
    ).all()
    assert {entry.file_asset_id for entry in entries} == {source_asset_id, second_asset_id}
    assert (
        next(entry for entry in entries if entry.file_asset_id == source_asset_id).source_sha256
        == original_hash
    )
    await reconstruction_session.commit()

    with pytest.raises(ReconstructionSourceAssetNotFoundError):
        await admit_reconstruction_job(
            reconstruction_session,
            project_id=project_id,
            reconstruction_project_id=reconstruction_project_id,
            strategy=ReconstructionStrategy.FAITHFUL,
            reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
            sources=[ReconstructionSourceSpec(foreign_asset_id, "other.html", "primary")],
        )
    persisted_source = await reconstruction_session.get(FileAsset, source_asset_id)
    assert persisted_source is not None and persisted_source.sha256 == original_hash
    assert original_job_manifest != multi_source_manifest


@pytest.mark.asyncio
async def test_source_manifest_snapshots_reject_direct_database_mutation(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    manifest_hash = job.manifest_sha256
    source = await reconstruction_session.scalar(
        select(ReconstructionJobSource).where(
            ReconstructionJobSource.reconstruction_job_id == job_id
        )
    )
    assert source is not None
    source_id = source.id
    with pytest.raises(DBAPIError):
        await reconstruction_session.execute(
            update(ReconstructionJob)
            .where(ReconstructionJob.id == job_id)
            .values(manifest_sha256="d" * 64)
        )
    await reconstruction_session.rollback()
    with pytest.raises(DBAPIError):
        await reconstruction_session.execute(
            update(ReconstructionJobSource)
            .where(ReconstructionJobSource.id == source_id)
            .values(role="changed")
        )
    await reconstruction_session.rollback()
    persisted_job = await reconstruction_session.get(ReconstructionJob, job_id)
    assert persisted_job is not None and persisted_job.manifest_sha256 == manifest_hash


@pytest.mark.asyncio
async def test_analysis_artifacts_api_returns_empty_state_before_report(
    reconstruction_session: AsyncSession,
) -> None:
    job, reconstruction_project, _ = await make_job(reconstruction_session)
    owner = await reconstruction_session.get(User, reconstruction_project.created_by_user_id)
    assert owner is not None
    url = (
        f"/projects/{reconstruction_project.project_id}/reconstruction-projects/"
        f"{reconstruction_project.id}/jobs/{job.id}/analysis"
    )
    previous_overrides = app.dependency_overrides.copy()

    async def override_session_dependency():
        factory = async_sessionmaker(
            bind=reconstruction_session.bind, expire_on_commit=False, autoflush=False
        )
        async with factory() as request_session:
            yield request_session

    async def override_current_user() -> User:
        return owner

    app.dependency_overrides[get_db_session] = override_session_dependency
    app.dependency_overrides[get_auth_db_session] = override_session_dependency
    app.dependency_overrides[get_current_user] = override_current_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.get(url)
        assert response.status_code == 200, response.text
        assert response.json() == {"report": None, "plan": None, "plan_report": None}
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.mark.asyncio
async def test_reconstruction_api_enforces_project_reader_and_writer_roles(
    reconstruction_session: AsyncSession,
) -> None:
    job, reconstruction_project, _ = await make_job(reconstruction_session)
    owner = await reconstruction_session.get(User, reconstruction_project.created_by_user_id)
    assert owner is not None
    project_id = reconstruction_project.project_id
    reconstruction_project_id = reconstruction_project.id
    job_id = job.id
    await reconstruction_session.commit()
    await start_reconstruction_job(reconstruction_session, job_id)
    for stage in (
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ):
        checkpoint = await begin_reconstruction_stage(
            reconstruction_session, job_id=job_id, stage=stage
        )
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=stage,
            attempt_number=checkpoint.attempt_count,
        )
    report = await persist_analysis_report_only(
        reconstruction_session,
        job_id=job_id,
        report_payload={"schema_version": 1, "manifest_sha256": job.manifest_sha256},
    )
    root_report_id = report.id
    behavior_checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    enriched_report = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=root_report_id,
        parent_report_sha256=report.content_sha256,
        report_payload={**report.payload, "behavior_ui": {"evidence": []}},
        attempt_number=behavior_checkpoint.attempt_count,
    )
    planning_checkpoint = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
    )
    plan = await persist_reconstruction_plan(
        reconstruction_session,
        job_id=job_id,
        analysis_report_id=enriched_report.id,
        analysis_report_sha256=enriched_report.content_sha256,
        plan_payload={"tasks": []},
        attempt_number=planning_checkpoint.attempt_count,
    )
    latest_report = AnalysisReport(
        reconstruction_job_id=job_id,
        revision=3,
        source_manifest_sha256=job.manifest_sha256,
        payload={**enriched_report.payload, "later_snapshot": {"evidence": []}},
        content_sha256=canonical_artifact_sha256(
            {**enriched_report.payload, "later_snapshot": {"evidence": []}}
        ),
        payload_schema_version=1,
        canonicalization_version=1,
        parent_report_id=root_report_id,
        parent_report_revision=1,
        parent_report_sha256=report.content_sha256,
    )
    reconstruction_session.add(latest_report)
    await reconstruction_session.flush()
    job.analysis_report_id = latest_report.id
    await reconstruction_session.commit()
    outsider = User(email=f"outsider-{uuid4()}@example.com", password_hash="test-hash")
    reconstruction_session.add(outsider)
    await reconstruction_session.commit()
    job_url = (
        f"/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}"
    )
    analysis_url = f"{job_url}/analysis"

    previous_overrides = app.dependency_overrides.copy()
    active_user = owner

    async def override_session_dependency():
        factory = async_sessionmaker(
            bind=reconstruction_session.bind, expire_on_commit=False, autoflush=False
        )
        async with factory() as request_session:
            yield request_session

    async def override_current_user() -> User:
        return active_user

    app.dependency_overrides[get_db_session] = override_session_dependency
    app.dependency_overrides[get_auth_db_session] = override_session_dependency
    app.dependency_overrides[get_current_user] = override_current_user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            owner_read = await client.get(job_url)
            assert owner_read.status_code == 200
            owner_analysis = await client.get(analysis_url)
            assert owner_analysis.status_code == 200, owner_analysis.text
            assert owner_analysis.json()["report"]["id"] == str(latest_report.id)
            assert owner_analysis.json()["report"]["revision"] == 3
            assert owner_analysis.json()["plan"]["id"] == str(plan.id)
            assert owner_analysis.json()["plan_report"]["id"] == str(enriched_report.id)
            assert owner_analysis.json()["plan_report"]["revision"] == 2
            assert owner_analysis.json()["plan"]["analysis_report_id"] == str(enriched_report.id)
            assert (
                owner_analysis.json()["plan"]["analysis_report_sha256"]
                == enriched_report.content_sha256
            )

            project = await reconstruction_session.get(Project, project_id)
            assert project is not None
            membership = await reconstruction_session.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.user_id == owner.id,
                    WorkspaceMembership.workspace_id == project.workspace_id,
                )
            )
            assert membership is not None
            membership.role = WorkspaceRole.VIEWER
            await reconstruction_session.commit()

            viewer_write = await client.post(
                f"/projects/{project_id}/reconstruction-projects",
                json={"display_name": "Viewer must not create"},
            )
            assert viewer_write.status_code == 403
            viewer_read = await client.get(job_url)
            assert viewer_read.status_code == 200
            viewer_analysis = await client.get(analysis_url)
            assert viewer_analysis.status_code == 200
            assert viewer_analysis.json()["report"]["id"] == str(latest_report.id)
            assert viewer_analysis.json()["plan_report"]["id"] == str(enriched_report.id)

            active_user = outsider
            outsider_read = await client.get(job_url)
            assert outsider_read.status_code == 404
            outsider_analysis = await client.get(analysis_url)
            assert outsider_analysis.status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.mark.asyncio
async def test_migration_downgrade_removes_reconstruction_schema(
    reconstruction_session: AsyncSession,
) -> None:
    assert reconstruction_session.bind is not None
    await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")

    def downgrade(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            load_reconstruction_migration().downgrade()

    async with reconstruction_session.bind.begin() as connection:
        await connection.run_sync(downgrade)


@pytest.mark.asyncio
async def test_report_only_persistence_keeps_job_nonterminal_without_a_plan(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    await start_reconstruction_job(reconstruction_session, job.id)

    report = await persist_analysis_report_only(
        reconstruction_session,
        job_id=job.id,
        report_payload={"schema_version": 1, "manifest_sha256": job.manifest_sha256},
    )

    await reconstruction_session.refresh(job)
    assert report.revision == 1
    assert report.source_manifest_sha256 == job.manifest_sha256
    assert job.analysis_report_id == report.id
    assert job.reconstruction_plan_id is None
    assert job.status == ReconstructionJobStatus.RUNNING
    assert job.outcome is None

    await reconstruction_session.commit()
    with pytest.raises(ReconstructionAnalysisArtifactError, match="already persisted"):
        await persist_analysis_report_only(
            reconstruction_session,
            job_id=job.id,
            report_payload={"schema_version": 1},
        )


@pytest.mark.asyncio
async def test_source_analysis_persists_deterministic_manifest_bound_report(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip(
        [
            ("index.html", b'<html><img src="images/logo.svg"></html>'),
            ("images/logo.svg", b"<svg></svg>"),
        ]
    )
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("site.zip", "web/site.zip", "primary", archive)],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    await start_reconstruction_job(reconstruction_session, job.id)

    report = await analyze_reconstruction_sources(reconstruction_session, job.id)
    await reconstruction_session.refresh(job)

    assert report.source_manifest_sha256 == job.manifest_sha256
    assert report.payload["schema_version"] == 1
    assert report.payload["manifest_sha256"] == job.manifest_sha256
    assert report.payload["classification"]["category"] == "static_web_project"
    assert report.payload["references"][0]["status"] == "resolved"
    assert canonical_report_sha256(report.payload) == report.payload["report_sha256"]
    assert job.analysis_report_id == report.id
    assert job.reconstruction_plan_id is None
    assert job.status == ReconstructionJobStatus.RUNNING
    assert job.outcome is None
    checkpoints = (
        await reconstruction_session.scalars(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job.id
            )
        )
    ).all()
    assert {checkpoint.stage for checkpoint in checkpoints} == {
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    }
    assert all(
        checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED for checkpoint in checkpoints
    )


@pytest.mark.asyncio
async def test_source_analysis_retries_failed_classification_attempt(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = b"<html><img src='logo.svg'></html>"
    job, assets, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("index.html", "index.html", "primary", original)],
    )
    job_id = job.id
    manifest_sha256 = job.manifest_sha256
    patch_inventory_storage(monkeypatch, storage_contents)
    asset = assets[0]
    storage_key = asset.storage_key
    storage_contents[storage_key] = b"<html>mutated source bytes</html>"
    await start_reconstruction_job(reconstruction_session, job_id)

    with pytest.raises(ReconstructionInventoryIntegrityError):
        await analyze_reconstruction_sources(reconstruction_session, job_id)
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.CLASSIFICATION,
        )
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.FAILED
    assert checkpoint.attempt_count == 1
    failed_attempts = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt)
            .where(ReconstructionStageAttempt.reconstruction_job_id == job_id)
            .order_by(ReconstructionStageAttempt.attempt_number)
        )
    ).all()
    assert [
        (attempt.attempt_number, attempt.error_code, attempt.error) for attempt in failed_attempts
    ] == [
        (
            1,
            "SOURCE_INVENTORY_FAILED",
            "Deterministic source inventory did not pass its integrity checks.",
        )
    ]

    await reconstruction_session.commit()
    storage_contents[storage_key] = original
    report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    await reconstruction_session.refresh(checkpoint)

    assert report.source_manifest_sha256 == manifest_sha256
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.attempt_count == 2
    assert checkpoint.last_error_code is None
    assert checkpoint.last_error is None
    persisted_attempts = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt)
            .where(ReconstructionStageAttempt.reconstruction_job_id == job_id)
            .order_by(ReconstructionStageAttempt.attempt_number)
        )
    ).all()
    assert [
        (attempt.attempt_number, attempt.error_code, attempt.error)
        for attempt in persisted_attempts
    ] == [
        (
            1,
            "SOURCE_INVENTORY_FAILED",
            "Deterministic source inventory did not pass its integrity checks.",
        )
    ]


@pytest.mark.asyncio
async def test_enriched_report_is_complete_immutable_snapshot_and_finalizes_idempotently(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip([("index.html", b"<html><title>Source</title></html>")])
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("site.zip", "site.zip", "primary", archive)],
    )
    job_id = job.id
    patch_inventory_storage(monkeypatch, storage_contents)
    await start_reconstruction_job(reconstruction_session, job_id)
    source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    source_id = source_report.id
    source_payload = json.loads(json.dumps(source_report.payload))
    source_sha256 = source_report.content_sha256
    source_manifest_sha256 = source_report.source_manifest_sha256
    checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    stale_attempt_number = checkpoint.attempt_count
    with pytest.raises(ReconstructionStageTransitionError, match="immutable artifact"):
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            attempt_number=stale_attempt_number,
        )
    await fail_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        attempt_number=stale_attempt_number,
        error_code="BEHAVIOR_ANALYSIS_TRANSIENT_FAILURE",
        error="Test-only analysis failure before report persistence.",
    )
    await reconstruction_session.commit()
    assert (
        await reconstruction_session.scalar(
            select(AnalysisReport.id).where(
                AnalysisReport.reconstruction_job_id == job_id,
                AnalysisReport.revision > 1,
            )
        )
        is None
    )
    await reconstruction_session.refresh(checkpoint)
    assert checkpoint.checkpoint_data == {
        "source_report_id": str(source_id),
        "source_report_sha256": source_sha256,
        "source_manifest_sha256": source_manifest_sha256,
    }
    await reconstruction_session.commit()
    checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    attempt_number = checkpoint.attempt_count
    incomplete_payload = {"behavior_ui": {"evidence": []}}
    enriched_payload = {**source_payload, "behavior_ui": {"evidence": []}}

    with pytest.raises(ReconstructionStageTransitionError, match="stale"):
        await persist_enriched_analysis_report(
            reconstruction_session,
            job_id=job_id,
            parent_report_id=source_id,
            parent_report_sha256=source_sha256,
            report_payload=enriched_payload,
            attempt_number=stale_attempt_number,
        )

    with pytest.raises(ReconstructionAnalysisArtifactError, match="complete source snapshot"):
        await persist_enriched_analysis_report(
            reconstruction_session,
            job_id=job_id,
            parent_report_id=source_id,
            parent_report_sha256=source_sha256,
            report_payload=incomplete_payload,
            attempt_number=attempt_number,
        )

    enriched = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=source_id,
        parent_report_sha256=source_sha256,
        report_payload=enriched_payload,
        attempt_number=attempt_number,
    )
    duplicate = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=source_id,
        parent_report_sha256=source_sha256,
        report_payload=enriched_payload,
        attempt_number=attempt_number,
    )
    latest = await get_analysis_report_revision(reconstruction_session, job_id=job_id)
    exact = await get_analysis_report_revision(
        reconstruction_session,
        job_id=job_id,
        report_id=enriched.id,
        content_sha256=enriched.content_sha256,
    )
    with pytest.raises(ReconstructionAnalysisArtifactError, match="hash does not match"):
        await get_analysis_report_revision(
            reconstruction_session,
            job_id=job_id,
            report_id=enriched.id,
            content_sha256="0" * 64,
        )
    await reconstruction_session.refresh(job)
    await reconstruction_session.refresh(checkpoint)
    persisted_source = await reconstruction_session.get(AnalysisReport, source_id)

    assert enriched.id == duplicate.id
    assert latest.id == exact.id == enriched.id
    assert enriched.revision == 2
    assert enriched.parent_report_id == source_id
    assert enriched.parent_report_revision == 1
    assert enriched.parent_report_sha256 == source_sha256
    assert enriched.source_manifest_sha256 == source_manifest_sha256 == job.manifest_sha256
    assert all(enriched.payload[key] == value for key, value in source_payload.items())
    assert enriched.content_sha256 == canonical_artifact_sha256(enriched_payload)
    assert persisted_source is not None
    assert persisted_source.payload == source_payload
    assert persisted_source.content_sha256 == source_sha256
    assert job.analysis_report_id == enriched.id
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert checkpoint.checkpoint_data == {
        "attempt_number": checkpoint.attempt_count,
        "source_manifest_sha256": job.manifest_sha256,
        "parent_report_id": str(source_id),
        "parent_report_sha256": source_sha256,
        "report_id": str(enriched.id),
        "report_revision": 2,
        "content_sha256": enriched.content_sha256,
    }


@pytest.mark.asyncio
async def test_planning_retry_reuses_enriched_report_and_fences_stale_attempt(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip([("index.html", b"<html><title>Source</title></html>")])
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("site.zip", "site.zip", "primary", archive)],
    )
    job_id = job.id
    patch_inventory_storage(monkeypatch, storage_contents)
    await start_reconstruction_job(reconstruction_session, job_id)
    source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    source_id = source_report.id
    source_sha256 = source_report.content_sha256
    behavior_checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    enriched = await persist_enriched_analysis_report(
        reconstruction_session,
        job_id=job_id,
        parent_report_id=source_id,
        parent_report_sha256=source_sha256,
        report_payload={**source_report.payload, "behavior_ui": {"evidence": []}},
        attempt_number=behavior_checkpoint.attempt_count,
    )
    enriched_id = enriched.id
    enriched_sha256 = enriched.content_sha256
    planning_attempt_one = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
    )
    planning_attempt_one_number = planning_attempt_one.attempt_count
    with pytest.raises(ReconstructionStageTransitionError, match="immutable artifact"):
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.PLANNING,
            attempt_number=planning_attempt_one_number,
        )
    await fail_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.PLANNING,
        attempt_number=planning_attempt_one_number,
        error_code="PLANNING_TRANSIENT_FAILURE",
        error="Test-only provider-independent planning boundary failure.",
    )
    failed_planning_checkpoint = await reconstruction_session.get(
        ReconstructionStageCheckpoint, planning_attempt_one.id
    )
    assert failed_planning_checkpoint is not None
    assert failed_planning_checkpoint.checkpoint_data == {
        "analysis_report_id": str(enriched_id),
        "analysis_report_sha256": enriched_sha256,
        "source_manifest_sha256": job.manifest_sha256,
        "strategy": ReconstructionStrategy.FAITHFUL.value,
    }
    await reconstruction_session.refresh(behavior_checkpoint)
    assert behavior_checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert (
        await reconstruction_session.scalar(
            select(AnalysisReport.id).where(
                AnalysisReport.reconstruction_job_id == job_id,
                AnalysisReport.revision == 2,
                AnalysisReport.content_sha256 == enriched_sha256,
            )
        )
        == enriched_id
    )
    await reconstruction_session.commit()

    planning_attempt_two = await begin_reconstruction_stage(
        reconstruction_session, job_id=job_id, stage=ReconstructionStage.PLANNING
    )
    planning_attempt_two_number = planning_attempt_two.attempt_count
    plan_payload = {"tasks": [], "source": "retry fixture"}
    with pytest.raises(ReconstructionStageTransitionError, match="stale"):
        await persist_reconstruction_plan(
            reconstruction_session,
            job_id=job_id,
            analysis_report_id=enriched_id,
            analysis_report_sha256=enriched_sha256,
            plan_payload=plan_payload,
            attempt_number=planning_attempt_one_number,
        )
    plan = await persist_reconstruction_plan(
        reconstruction_session,
        job_id=job_id,
        analysis_report_id=enriched_id,
        analysis_report_sha256=enriched_sha256,
        plan_payload=plan_payload,
        attempt_number=planning_attempt_two_number,
    )
    duplicate = await persist_reconstruction_plan(
        reconstruction_session,
        job_id=job_id,
        analysis_report_id=enriched_id,
        analysis_report_sha256=enriched_sha256,
        plan_payload=plan_payload,
        attempt_number=planning_attempt_two_number,
    )
    await reconstruction_session.refresh(job)
    assert duplicate.id == plan.id
    assert plan.analysis_report_id == enriched_id
    assert plan.analysis_report_sha256 == enriched_sha256
    assert plan.analysis_report_revision == 2
    assert job.reconstruction_plan_id == plan.id
    assert job.status == ReconstructionJobStatus.RUNNING
    assert job.current_stage is None


@pytest.mark.asyncio
async def test_alembic_schema_matches_current_model_metadata(
    reconstruction_session: AsyncSession,
) -> None:
    engine = reconstruction_session.bind
    assert engine is not None

    def check_schema(sync_connection: Connection) -> None:
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = sync_connection
        command.check(config)

    async with engine.begin() as connection:
        await connection.run_sync(check_schema)


@pytest.mark.asyncio
async def test_analysis_operation_migration_backfills_active_legacy_jobs(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    operation = await reconstruction_session.scalar(
        select(ProcessingOperation).where(
            ProcessingOperation.reconstruction_job_id == job_id,
            ProcessingOperation.operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        )
    )
    assert operation is not None
    await reconstruction_session.delete(operation)
    await reconstruction_session.commit()

    engine = reconstruction_session.bind
    assert engine is not None
    migration = load_reconstruction_analysis_operation_migration()

    def downgrade(sync_connection: Connection) -> None:
        with Operations.context(
            MigrationContext.configure(sync_connection, opts={"target_metadata": Base.metadata})
        ):
            migration.downgrade()

    def upgrade(sync_connection: Connection) -> None:
        with Operations.context(
            MigrationContext.configure(sync_connection, opts={"target_metadata": Base.metadata})
        ):
            migration.upgrade()

    async with engine.begin() as connection:
        await connection.run_sync(downgrade)
    async with engine.begin() as connection:
        await connection.run_sync(upgrade)

    backfilled_operation = await reconstruction_session.scalar(
        select(ProcessingOperation).where(
            ProcessingOperation.reconstruction_job_id == job_id,
            ProcessingOperation.operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
        )
    )
    assert backfilled_operation is not None
    assert backfilled_operation.status == ProcessingOperationStatus.PENDING
    assert backfilled_operation.operation_key == f"reconstruction-analysis-v1:{job_id}"


@pytest.mark.asyncio
async def test_analysis_operation_migration_refuses_downgrade_with_live_operations(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    await reconstruction_session.commit()
    engine = reconstruction_session.bind
    assert engine is not None
    migration = load_reconstruction_analysis_operation_migration()

    def downgrade(sync_connection: Connection) -> None:
        with Operations.context(
            MigrationContext.configure(sync_connection, opts={"target_metadata": Base.metadata})
        ):
            migration.downgrade()

    with pytest.raises(RuntimeError, match="Cannot downgrade while reconstruction analysis"):
        async with engine.begin() as connection:
            await connection.run_sync(downgrade)

    operation_count = await reconstruction_session.scalar(
        text(
            "SELECT count(*) FROM processing_operations "
            "WHERE reconstruction_job_id = :job_id "
            "AND operation_type = 'reconstruction_analysis'"
        ),
        {"job_id": job.id},
    )
    assert operation_count == 1


@pytest.mark.asyncio
async def test_reclaimed_analysis_lease_advances_checkpoint_and_fences_stale_attempt(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.CLASSIFICATION,
    )
    first_claim = await claim_next_processing_operation(
        reconstruction_session,
        worker_id="analysis-worker-original",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert first_claim is not None
    await reconstruction_workflow.bind_reconstruction_analysis_processing_claim(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.CLASSIFICATION,
        claim=first_claim,
    )

    await reconstruction_session.execute(
        update(ProcessingOperation)
        .where(ProcessingOperation.id == first_claim.operation_id)
        .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await reconstruction_session.commit()
    replacement_claim = await claim_next_processing_operation(
        reconstruction_session,
        worker_id="analysis-worker-replacement",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert replacement_claim is not None
    assert replacement_claim.lease_generation > first_claim.lease_generation
    recovered_checkpoint = await reconstruction_workflow.recover_reconstruction_analysis_checkpoint(
        reconstruction_session,
        replacement_claim,
    )
    assert recovered_checkpoint is not None
    assert recovered_checkpoint.attempt_count == 2
    assert recovered_checkpoint.recovery_count == 1

    with pytest.raises(ReconstructionStageTransitionError, match="stage attempt is stale"):
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.CLASSIFICATION,
            attempt_number=first_claim.attempt_count,
        )

    rebound_checkpoint = (
        await reconstruction_workflow.bind_reconstruction_analysis_processing_claim(
            reconstruction_session,
            job_id=job_id,
            stage=ReconstructionStage.CLASSIFICATION,
            claim=replacement_claim,
        )
    )
    assert rebound_checkpoint.attempt_count == 2
    await complete_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.CLASSIFICATION,
        attempt_number=replacement_claim.attempt_count,
    )


@pytest.mark.parametrize(
    ("terminal_action", "expected_job_status"),
    (("cancel", ReconstructionJobStatus.CANCELED), ("fail", ReconstructionJobStatus.FAILED)),
)
@pytest.mark.asyncio
async def test_terminal_job_transition_closes_and_fences_analysis_operation(
    reconstruction_session: AsyncSession,
    terminal_action: str,
    expected_job_status: ReconstructionJobStatus,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    claim = await claim_next_processing_operation(
        reconstruction_session,
        worker_id=f"analysis-worker-{terminal_action}",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert claim is not None

    if terminal_action == "cancel":
        await reconstruction_workflow.cancel_reconstruction_job(reconstruction_session, job_id)
    else:
        await reconstruction_workflow.fail_reconstruction_job(reconstruction_session, job_id)

    operation = await reconstruction_session.get(ProcessingOperation, claim.operation_id)
    assert operation is not None
    assert operation.status == ProcessingOperationStatus.CANCELLED
    assert operation.lease_owner is None
    assert operation.lease_expires_at is None
    assert operation.lease_generation > claim.lease_generation
    assert (
        await reconstruction_session.scalar(
            select(ReconstructionJob.status).where(ReconstructionJob.id == job_id)
        )
        == expected_job_status
    )
    await reconstruction_session.rollback()
    assert (
        await claim_next_processing_operation(
            reconstruction_session,
            worker_id="analysis-worker-after-terminal-transition",
            lease_seconds=60,
            settings=get_settings(),
        )
        is None
    )


@pytest.mark.asyncio
async def test_evidence_migration_backfills_hashes_preserves_triggers_and_downgrades(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    job_id = job.id
    manifest_sha256 = job.manifest_sha256
    await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")

    report_id = uuid4()
    plan_id = uuid4()
    report_payload = {"legacy": "report", "items": [1, 2]}
    plan_payload = {"legacy": "plan"}
    await reconstruction_session.execute(
        text(
            "INSERT INTO analysis_reports "
            "(id, reconstruction_job_id, revision, source_manifest_sha256, payload) "
            "VALUES (:id, :job_id, 1, :manifest, CAST(:payload AS json))"
        ),
        {
            "id": report_id,
            "job_id": job_id,
            "manifest": manifest_sha256,
            "payload": json.dumps(report_payload),
        },
    )
    await reconstruction_session.execute(
        text(
            "INSERT INTO reconstruction_plans "
            "(id, reconstruction_job_id, analysis_report_id, revision, "
            "source_manifest_sha256, payload) VALUES "
            "(:id, :job_id, :report_id, 1, :manifest, CAST(:payload AS json))"
        ),
        {
            "id": plan_id,
            "job_id": job_id,
            "report_id": report_id,
            "manifest": manifest_sha256,
            "payload": json.dumps(plan_payload),
        },
    )
    await reconstruction_session.execute(
        text(
            "UPDATE reconstruction_jobs SET analysis_report_id = :report_id, "
            "reconstruction_plan_id = :plan_id WHERE id = :job_id"
        ),
        {"report_id": report_id, "plan_id": plan_id, "job_id": job_id},
    )
    await reconstruction_session.commit()
    await run_reconstruction_evidence_migration(reconstruction_session, "upgrade")

    report_metadata = (
        (
            await reconstruction_session.execute(
                text(
                    "SELECT content_sha256, payload_schema_version, canonicalization_version, "
                    "payload FROM analysis_reports WHERE id = :id"
                ),
                {"id": report_id},
            )
        )
        .mappings()
        .one()
    )
    plan_metadata = (
        (
            await reconstruction_session.execute(
                text(
                    "SELECT analysis_report_revision, analysis_report_sha256, content_sha256, "
                    "payload_schema_version, canonicalization_version, strategy, payload "
                    "FROM reconstruction_plans WHERE id = :id"
                ),
                {"id": plan_id},
            )
        )
        .mappings()
        .one()
    )
    assert report_metadata["payload"] == report_payload
    assert report_metadata["content_sha256"] == canonical_artifact_sha256(report_payload)
    assert report_metadata["payload_schema_version"] == 1
    assert report_metadata["canonicalization_version"] == 1
    assert plan_metadata["payload"] == plan_payload
    assert plan_metadata["analysis_report_revision"] == 1
    assert plan_metadata["analysis_report_sha256"] == report_metadata["content_sha256"]
    assert plan_metadata["content_sha256"] == canonical_artifact_sha256(plan_payload)
    assert plan_metadata["strategy"] == "faithful"
    trigger_exists = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE "
            "tgrelid = to_regclass('analysis_reports') AND "
            "tgname = 'analysis_reports_immutable' AND NOT tgisinternal)"
        )
    )
    assert trigger_exists

    with pytest.raises(DBAPIError):
        await reconstruction_session.execute(
            text("UPDATE analysis_reports SET payload = CAST(:payload AS json) WHERE id = :id"),
            {"payload": json.dumps({"tampered": True}), "id": report_id},
        )
    await reconstruction_session.rollback()

    await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")
    has_hash_column = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'analysis_reports' "
            "AND column_name = 'content_sha256')"
        )
    )
    assert not has_hash_column
    trigger_exists_after_downgrade = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE "
            "tgrelid = to_regclass('analysis_reports') AND "
            "tgname = 'analysis_reports_immutable' AND NOT tgisinternal)"
        )
    )
    assert trigger_exists_after_downgrade


@pytest.mark.asyncio
async def test_evidence_migration_failure_rolls_back_trigger_removal_and_columns(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")
    await reconstruction_session.execute(
        text(
            "INSERT INTO analysis_reports "
            "(id, reconstruction_job_id, revision, source_manifest_sha256, payload) "
            "VALUES (:id, :job_id, 1, :manifest, CAST(:payload AS json))"
        ),
        {
            "id": uuid4(),
            "job_id": job.id,
            "manifest": job.manifest_sha256,
            "payload": json.dumps(["legacy payload is not an object"]),
        },
    )
    await reconstruction_session.commit()

    with pytest.raises(RuntimeError, match="JSON object"):
        await run_reconstruction_evidence_migration(reconstruction_session, "upgrade")

    has_hash_column = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'analysis_reports' "
            "AND column_name = 'content_sha256')"
        )
    )
    trigger_exists = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE "
            "tgrelid = to_regclass('analysis_reports') AND "
            "tgname = 'analysis_reports_immutable' AND NOT tgisinternal)"
        )
    )
    assert not has_hash_column
    assert trigger_exists


@pytest.mark.asyncio
async def test_evidence_migration_refuses_downgrade_with_enriched_lineage(
    reconstruction_session: AsyncSession,
) -> None:
    job, _, _ = await make_job(reconstruction_session)
    await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")
    report_id = uuid4()
    report_payload = {"source": "legacy"}
    await reconstruction_session.execute(
        text(
            "INSERT INTO analysis_reports "
            "(id, reconstruction_job_id, revision, source_manifest_sha256, payload) "
            "VALUES (:id, :job_id, 1, :manifest, CAST(:payload AS json))"
        ),
        {
            "id": report_id,
            "job_id": job.id,
            "manifest": job.manifest_sha256,
            "payload": json.dumps(report_payload),
        },
    )
    await reconstruction_session.commit()
    await run_reconstruction_evidence_migration(reconstruction_session, "upgrade")
    root_hash = canonical_artifact_sha256(report_payload)
    child_payload = {**report_payload, "behavior_ui": {"evidence": []}}
    child_id = uuid4()
    await reconstruction_session.execute(
        text(
            "INSERT INTO analysis_reports "
            "(id, reconstruction_job_id, revision, source_manifest_sha256, payload, "
            "content_sha256, payload_schema_version, canonicalization_version, parent_report_id, "
            "parent_report_revision, parent_report_sha256) VALUES "
            "(:id, :job_id, 2, :manifest, CAST(:payload AS json), :content_sha256, 1, 1, "
            ":parent_id, 1, :parent_sha256)"
        ),
        {
            "id": child_id,
            "job_id": job.id,
            "manifest": job.manifest_sha256,
            "payload": json.dumps(child_payload),
            "content_sha256": canonical_artifact_sha256(child_payload),
            "parent_id": report_id,
            "parent_sha256": root_hash,
        },
    )
    await reconstruction_session.commit()

    with pytest.raises(RuntimeError, match="enriched report revisions exist"):
        await run_reconstruction_evidence_migration(reconstruction_session, "downgrade")

    has_hash_column = await reconstruction_session.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'analysis_reports' "
            "AND column_name = 'content_sha256')"
        )
    )
    assert has_hash_column


@pytest.mark.asyncio
async def test_source_analysis_resumes_only_after_explicit_checkpoint_recovery(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("index.html", "index.html", "primary", b"<html></html>")],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    await start_reconstruction_job(reconstruction_session, job.id)
    await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job.id,
        stage=ReconstructionStage.CLASSIFICATION,
    )

    with pytest.raises(ReconstructionStageTransitionError, match="explicit job recovery"):
        await analyze_reconstruction_sources(reconstruction_session, job.id)

    recovered = await recover_reconstruction_job(reconstruction_session, job.id)
    assert recovered.attempt_count == 2
    assert recovered.recovery_count == 1
    report = await analyze_reconstruction_sources(reconstruction_session, job.id)

    assert report.source_manifest_sha256 == job.manifest_sha256
    assert job.status == ReconstructionJobStatus.RUNNING
    assert job.reconstruction_plan_id is None


async def make_inventory_job(
    session: AsyncSession,
    sources: list[tuple[str, str, str, bytes]],
) -> tuple[ReconstructionJob, list[FileAsset], dict[str, bytes]]:
    workspace = Workspace(name=f"Inventory {uuid4()}")
    user = User(email=f"inventory-{uuid4()}@example.com", password_hash="test-hash")
    session.add_all([workspace, user])
    await session.flush()
    project = Project(workspace_id=workspace.id, name=f"Inventory project {uuid4()}")
    session.add_all(
        [
            project,
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
            ),
        ]
    )
    await session.flush()

    assets: list[FileAsset] = []
    storage_contents: dict[str, bytes] = {}
    source_specs: list[ReconstructionSourceSpec] = []
    media_types = {
        ".css": "text/css",
        ".html": "text/html",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".zip": "application/zip",
    }
    for filename, source_path, role, content in sources:
        extension = Path(filename).suffix.lstrip(".")
        storage_key = f"reconstruction-inventory/{uuid4()}/{filename}"
        asset = FileAsset(
            project_id=project.id,
            original_filename=filename,
            original_extension=extension,
            declared_media_type=media_types.get(f".{extension}", "application/octet-stream"),
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_backend="test-memory",
            storage_key=storage_key,
            status=FileAssetStatus.AVAILABLE,
        )
        assets.append(asset)
        storage_contents[storage_key] = content
        session.add(asset)
        await session.flush()
        source_specs.append(ReconstructionSourceSpec(asset.id, source_path, role))

    await session.commit()
    reconstruction_project = await create_reconstruction_project(
        session,
        project_id=project.id,
        created_by_user_id=user.id,
        display_name="Inventory session",
    )
    job = await admit_reconstruction_job(
        session,
        project_id=project.id,
        reconstruction_project_id=reconstruction_project.id,
        strategy=ReconstructionStrategy.FAITHFUL,
        reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
        sources=source_specs,
    )
    return job, assets, storage_contents


class MemoryStorageBackend:
    def __init__(self, content_by_key: dict[str, bytes]) -> None:
        self.content_by_key = content_by_key
        self.copied_keys: list[str] = []

    async def copy_to(self, storage_key: str, destination: Path) -> None:
        self.copied_keys.append(storage_key)
        destination.write_bytes(self.content_by_key[storage_key])


def patch_inventory_storage(monkeypatch, content_by_key: dict[str, bytes]) -> MemoryStorageBackend:
    storage = MemoryStorageBackend(content_by_key)
    monkeypatch.setattr(
        project_inventory_admission,
        "create_storage_backend_for",
        lambda _backend, _settings: storage,
    )
    return storage


def make_zip(entries: list[tuple[str, bytes]]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for path, content in entries:
            archive.writestr(path, content)
    return output.getvalue()


@pytest.mark.asyncio
async def test_reconstruction_inventory_aggregates_archive_and_supporting_assets(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    png = b"\x89PNG\r\n\x1a\nstatic-image"
    archive = make_zip(
        [
            ("index.html", b"<!doctype html><link rel='stylesheet' href='styles/site.css'>"),
            ("images/logo.png", png),
        ]
    )
    job, assets, storage_contents = await make_inventory_job(
        reconstruction_session,
        [
            ("site.zip", "web/site.zip", "primary", archive),
            ("favicon.png", "web/images/favicon.png", "favicon", png),
            ("theme.css", "web/themes/theme.css", "theme", b"body { color: navy; }"),
        ],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    hashes_before = {asset.id: asset.sha256 for asset in assets}

    result = await coordinate_reconstruction_inventory(reconstruction_session, job.id)

    assert result.manifest_sha256 == job.manifest_sha256
    assert result.file_count == 4
    assert [entry.logical_path for entry in result.entries] == [
        "web/images/favicon.png",
        "web/images/logo.png",
        "web/index.html",
        "web/themes/theme.css",
    ]
    assert result.total_input_bytes == sum(len(content) for content in storage_contents.values())
    assert result.total_expanded_bytes == sum(entry.size_bytes for entry in result.entries)
    assert {source.source_path for source in result.sources} == {
        "web/site.zip",
        "web/images/favicon.png",
        "web/themes/theme.css",
    }
    assert {entry.role for entry in result.entries} == {"primary", "favicon", "theme"}
    persisted_assets = (
        await reconstruction_session.scalars(
            select(FileAsset).where(FileAsset.id.in_(hashes_before))
        )
    ).all()
    assert {asset.id: asset.sha256 for asset in persisted_assets} == hashes_before


@pytest.mark.asyncio
async def test_reconstruction_inventory_rejects_cross_source_path_collisions(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip([("assets/logo.svg", b"<svg></svg>")])
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [
            ("site.zip", "site.zip", "primary", archive),
            ("logo.svg", "assets/logo.svg", "logo", b"<svg></svg>"),
        ],
    )
    patch_inventory_storage(monkeypatch, storage_contents)

    with pytest.raises(ReconstructionInventoryPathConflictError):
        await coordinate_reconstruction_inventory(reconstruction_session, job.id)


@pytest.mark.asyncio
async def test_reconstruction_inventory_checks_source_manifest_and_storage_hashes(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, assets, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("index.html", "index.html", "primary", b"<html>original</html>")],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    asset = assets[0]
    job_id = job.id
    asset_id = asset.id
    storage_key = asset.storage_key
    original_hash = asset.sha256
    asset.sha256 = "f" * 64
    await reconstruction_session.commit()

    with pytest.raises(ReconstructionInventoryIntegrityError):
        await coordinate_reconstruction_inventory(reconstruction_session, job_id)

    await reconstruction_session.execute(
        update(FileAsset).where(FileAsset.id == asset_id).values(sha256=original_hash)
    )
    await reconstruction_session.commit()
    storage_contents[storage_key] = b"<html>tampered!!</html>"
    with pytest.raises(ReconstructionInventoryIntegrityError):
        await coordinate_reconstruction_inventory(reconstruction_session, job_id)


@pytest.mark.asyncio
async def test_reconstruction_inventory_enforces_aggregate_limits(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip([("index.html", b"<html></html>"), ("app.js", b"console.log(1)")])
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [
            ("site.zip", "site.zip", "primary", archive),
            ("theme.css", "theme.css", "theme", b"body { color: navy; }"),
        ],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    bounded_settings = get_settings().model_copy(update={"reconstruction_inventory_max_files": 2})

    with pytest.raises(ReconstructionInventoryLimitError) as error:
        await coordinate_reconstruction_inventory(reconstruction_session, job.id, bounded_settings)

    assert error.value.limit == "files"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("setting", "value", "expected_limit"),
    [
        ("reconstruction_inventory_max_sources", 1, "sources"),
        ("reconstruction_inventory_max_total_input_bytes", 1, "input_bytes"),
        ("reconstruction_inventory_max_total_expanded_bytes", 1, "expanded_bytes"),
        ("reconstruction_inventory_max_path_depth", 1, "nesting"),
        ("reconstruction_inventory_timeout_seconds", 1e-12, "time"),
    ],
)
async def test_reconstruction_inventory_enforces_source_set_bounds(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    value: int | float,
    expected_limit: str,
) -> None:
    archive = make_zip([("nested/index.html", b"<html></html>")])
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [
            ("site.zip", "site.zip", "primary", archive),
            ("theme.css", "theme.css", "theme", b"body { color: navy; }"),
        ],
    )
    patch_inventory_storage(monkeypatch, storage_contents)
    bounded_settings = get_settings().model_copy(update={setting: value})

    with pytest.raises(ReconstructionInventoryLimitError) as error:
        await coordinate_reconstruction_inventory(reconstruction_session, job.id, bounded_settings)

    assert error.value.limit == expected_limit


@pytest.mark.asyncio
async def test_per_asset_limit_is_checked_before_copying_from_storage(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = make_zip([("index.html", b"<html></html>")])
    job, assets, storage_contents = await make_inventory_job(
        reconstruction_session,
        [
            ("site.zip", "site.zip", "primary", archive),
            ("theme.css", "theme.css", "theme", b"body { color: navy; }"),
        ],
    )
    storage = patch_inventory_storage(monkeypatch, storage_contents)
    bounded_settings = get_settings().model_copy(
        update={"project_inventory_max_single_file_bytes": 1}
    )

    with pytest.raises(ReconstructionInventoryLimitError) as error:
        await coordinate_reconstruction_inventory(reconstruction_session, job.id, bounded_settings)

    assert error.value.limit == "file"
    assert storage.copied_keys == [assets[0].storage_key]


@pytest.mark.asyncio
async def test_reconstruction_inventory_reports_malformed_archives(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job, _, storage_contents = await make_inventory_job(
        reconstruction_session,
        [("site.zip", "site.zip", "primary", b"not a zip archive")],
    )
    patch_inventory_storage(monkeypatch, storage_contents)

    with pytest.raises(ReconstructionInventoryInputError):
        await coordinate_reconstruction_inventory(reconstruction_session, job.id)


@pytest.mark.asyncio
async def test_behavior_ui_analysis_persists_complete_snapshot_and_is_idempotent(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_bytes = make_behavior_archive()
    job, asset = await make_behavior_job(reconstruction_session, archive_bytes)
    storage = _MemoryStorageBackend(archive_bytes)
    monkeypatch.setattr(
        project_inventory_admission,
        "create_storage_backend_for",
        lambda *_args, **_kwargs: storage,
    )
    job_id = job.id
    original_sha256 = asset.sha256
    await start_reconstruction_job(reconstruction_session, job_id)
    source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    source_payload = json.loads(json.dumps(source_report.payload))

    enriched_report = await analyze_reconstruction_behavior_ui(reconstruction_session, job_id)

    assert enriched_report.revision == 2
    assert enriched_report.parent_report_id == source_report.id
    assert enriched_report.parent_report_sha256 == source_report.content_sha256
    assert {key: enriched_report.payload[key] for key in source_payload} == source_payload
    assert enriched_report.payload["behavior_ui"]["analyzer_version"] == "m12.4.2"
    assert any(
        item["kind"] == "module_import"
        for item in enriched_report.payload["behavior_ui"]["evidence"]
    )
    assert enriched_report.content_sha256 == canonical_artifact_sha256(
        enriched_report.payload,
        payload_schema_version=enriched_report.payload_schema_version,
        canonicalization_version=enriched_report.canonicalization_version,
    )
    checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        )
    )
    persisted_job = await reconstruction_session.scalar(
        select(ReconstructionJob).where(ReconstructionJob.id == job_id)
    )
    assert checkpoint is not None
    assert checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert persisted_job is not None
    assert persisted_job.analysis_report_id == enriched_report.id
    assert persisted_job.reconstruction_plan_id is None
    assert persisted_job.status == ReconstructionJobStatus.RUNNING
    await reconstruction_session.rollback()

    replayed_report = await analyze_reconstruction_behavior_ui(reconstruction_session, job_id)
    await reconstruction_session.rollback()
    replayed_source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    await reconstruction_session.refresh(asset)
    assert replayed_report.id == enriched_report.id
    assert replayed_report.content_sha256 == enriched_report.content_sha256
    assert replayed_source_report.id == source_report.id
    assert asset.sha256 == original_sha256


@pytest.mark.asyncio
async def test_behavior_ui_analysis_failure_can_retry_without_repeating_source_report(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_bytes = make_behavior_archive()
    job, _ = await make_behavior_job(reconstruction_session, archive_bytes)
    monkeypatch.setattr(
        project_inventory_admission,
        "create_storage_backend_for",
        lambda *_args, **_kwargs: _MemoryStorageBackend(archive_bytes),
    )
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)

    def fail_analysis(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise RuntimeError("Injected deterministic analyzer failure.")

    monkeypatch.setattr(
        reconstruction_source_analysis,
        "build_reconstruction_behavior_evidence",
        fail_analysis,
    )
    with pytest.raises(RuntimeError, match="Injected deterministic analyzer failure"):
        await analyze_reconstruction_behavior_ui(reconstruction_session, job_id)

    failed_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        )
    )
    failed_evidence = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt).where(
                ReconstructionStageAttempt.reconstruction_job_id == job_id,
                ReconstructionStageAttempt.stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            )
        )
    ).all()
    assert failed_checkpoint is not None
    assert failed_checkpoint.status == ReconstructionCheckpointStatus.FAILED
    assert failed_checkpoint.attempt_count == 1
    assert len(failed_evidence) == 1
    assert failed_evidence[0].error_code == "BEHAVIOR_UI_ANALYSIS_FAILED"
    await reconstruction_session.rollback()

    monkeypatch.setattr(
        reconstruction_source_analysis,
        "build_reconstruction_behavior_evidence",
        reconstruction_behavior_analysis.build_reconstruction_behavior_evidence,
    )
    retried_report = await analyze_reconstruction_behavior_ui(reconstruction_session, job_id)

    assert retried_report.revision == 2
    assert retried_report.parent_report_id == source_report.id
    retried_checkpoint = await reconstruction_session.scalar(
        select(ReconstructionStageCheckpoint).where(
            ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
            ReconstructionStageCheckpoint.stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        )
    )
    attempts = (
        await reconstruction_session.scalars(
            select(ReconstructionStageAttempt).where(
                ReconstructionStageAttempt.reconstruction_job_id == job_id,
                ReconstructionStageAttempt.stage == ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            )
        )
    ).all()
    assert retried_checkpoint is not None
    assert retried_checkpoint.status == ReconstructionCheckpointStatus.SUCCEEDED
    assert retried_checkpoint.attempt_count == 2
    assert len(attempts) == 1


@pytest.mark.asyncio
async def test_behavior_ui_recovery_fences_stale_report_attempt(
    reconstruction_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_bytes = make_behavior_archive()
    job, _ = await make_behavior_job(reconstruction_session, archive_bytes)
    monkeypatch.setattr(
        project_inventory_admission,
        "create_storage_backend_for",
        lambda *_args, **_kwargs: _MemoryStorageBackend(archive_bytes),
    )
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    source_report = await analyze_reconstruction_sources(reconstruction_session, job_id)
    stale_checkpoint = await begin_reconstruction_stage(
        reconstruction_session,
        job_id=job_id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    stale_attempt = stale_checkpoint.attempt_count
    recovered_checkpoint = await recover_reconstruction_job(reconstruction_session, job_id)
    assert recovered_checkpoint.attempt_count == stale_attempt + 1

    inventory = await coordinate_reconstruction_inventory(
        reconstruction_session,
        job_id,
        include_frontend_source_text=True,
    )
    stale_payload = reconstruction_behavior_analysis.build_reconstruction_behavior_evidence(
        inventory, source_report.payload
    )
    with pytest.raises(ReconstructionStageTransitionError, match="stale"):
        await persist_enriched_analysis_report(
            reconstruction_session,
            job_id=job_id,
            parent_report_id=source_report.id,
            parent_report_sha256=source_report.content_sha256,
            report_payload=stale_payload,
            attempt_number=stale_attempt,
        )

    reports_before_retry = (
        await reconstruction_session.scalars(
            select(AnalysisReport).where(AnalysisReport.reconstruction_job_id == job_id)
        )
    ).all()
    assert len(reports_before_retry) == 1
    await reconstruction_session.rollback()
    enriched_report = await analyze_reconstruction_behavior_ui(reconstruction_session, job_id)
    assert enriched_report.revision == 2
    assert enriched_report.parent_report_id == source_report.id


@pytest.mark.asyncio
async def test_modernization_admission_cancellation_and_parent_purge_lineage(
    modernization_session: AsyncSession,
) -> None:
    job, report = await make_planning_ready_job(modernization_session)
    await run_reconstruction_planning(modernization_session, job_id=job.id)
    job = await modernization_session.get(ReconstructionJob, job.id)
    assert job is not None
    reconstruction_project = await modernization_session.get(
        ReconstructionProject, job.reconstruction_project_id
    )
    plan = await modernization_session.scalar(
        select(ReconstructionPlan).where(ReconstructionPlan.reconstruction_job_id == job.id)
    )
    assert reconstruction_project is not None
    assert plan is not None
    parent_project_id = reconstruction_project.project_id
    reconstruction_job_id = job.id
    created_by_user_id = reconstruction_project.created_by_user_id
    analysis_report_id = report.id
    analysis_report_sha256 = report.content_sha256
    reconstruction_plan_id = plan.id
    reconstruction_plan_sha256 = plan.content_sha256

    job.status = ReconstructionJobStatus.SUCCEEDED
    job.outcome = ReconstructionOutcome.SUCCESS
    job.analysis_report_id = report.id
    job.reconstruction_plan_id = plan.id
    now = datetime.now(UTC)
    manifest = {
        "schema_version": 1,
        "files": [
            {
                "path": "src/App.tsx",
                "sha256": "a" * 64,
                "size_bytes": 12,
            }
        ],
    }
    file_manifest_sha256 = hashlib.sha256(
        json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    archive_sha256 = "b" * 64
    archive_intent = StorageWriteIntent(
        id=uuid4(),
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=f"generated/{uuid4()}/archive.zip",
        project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=now,
        published_at=now,
    )
    manifest_intent = StorageWriteIntent(
        id=uuid4(),
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=f"generated/{uuid4()}/manifest.json",
        project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=now,
        published_at=now,
    )
    modernization_revision = GeneratedProjectRevision(
        parent_project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        revision_number=1,
        generation_attempt_number=1,
        repair_attempt_number=None,
        supersedes_revision_id=None,
        source_manifest_sha256=job.manifest_sha256,
        analysis_report_id=report.id,
        analysis_report_revision=report.revision,
        analysis_report_sha256=report.content_sha256,
        reconstruction_plan_id=plan.id,
        reconstruction_plan_revision=plan.revision,
        reconstruction_plan_sha256=plan.content_sha256,
        generator_version="m12.6-test-generator",
        toolchain_metadata={"test": True},
        file_manifest=manifest,
        file_manifest_sha256=file_manifest_sha256,
        archive_sha256=archive_sha256,
        archive_size_bytes=100,
        manifest_size_bytes=100,
        archive_write_intent_id=archive_intent.id,
        manifest_write_intent_id=manifest_intent.id,
        outcome=ReconstructionOutcome.SUCCESS,
        limitation_codes=[],
    )
    modernization_session.add_all([archive_intent, manifest_intent])
    await modernization_session.flush()
    modernization_session.add(modernization_revision)
    await modernization_session.flush()
    input_revision_id = modernization_revision.id
    for profile in (
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    ):
        modernization_session.add(
            GeneratedProjectValidationResult(
                parent_project_id=reconstruction_project.project_id,
                reconstruction_job_id=job.id,
                generated_project_revision_id=modernization_revision.id,
                validation_attempt_number=1,
                execution_id=uuid4(),
                profile=profile,
                profile_version="fixed-profile-v1",
                runtime_version="docker-test-runtime-v1",
                source_manifest_sha256=job.manifest_sha256,
                archive_sha256=archive_sha256,
                input_sha256="c" * 64,
                status="succeeded",
                exit_code=0,
                cleanup_succeeded=True,
                diagnostics=[],
            )
        )
    await modernization_session.execute(
        update(ProcessingOperation)
        .where(
            ProcessingOperation.reconstruction_job_id == reconstruction_job_id,
            ProcessingOperation.operation_type.in_(
                {
                    ProcessingOperationType.RECONSTRUCTION_GENERATION,
                    ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                    ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                }
            ),
            ProcessingOperation.status.in_(
                {
                    ProcessingOperationStatus.PENDING,
                    ProcessingOperationStatus.PROCESSING,
                    ProcessingOperationStatus.RETRY_WAIT,
                }
            ),
        )
        .values(
            status=ProcessingOperationStatus.COMPLETED,
            lease_owner=None,
            lease_expires_at=None,
            next_attempt_at=None,
            last_attempt_finished_at=now,
        )
    )
    await modernization_session.commit()

    first_run = await admit_modernization_run(
        modernization_session,
        parent_project_id=parent_project_id,
        reconstruction_job_id=reconstruction_job_id,
        input_revision_id=input_revision_id,
        created_by_user_id=created_by_user_id,
    )
    first_run_id = first_run.id
    assert first_run.status == ModernizationRunStatus.QUEUED
    first_operation = await modernization_session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.modernization_run_id == first_run_id)
    )
    assert first_operation is not None
    assert first_operation.operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS
    assert first_operation.project_id == parent_project_id
    assert first_operation.reconstruction_job_id == reconstruction_job_id
    assert first_operation.file_asset_id is None
    await modernization_session.commit()

    invalid_revision_run = ModernizationRun(
        id=uuid4(),
        parent_project_id=first_run.parent_project_id,
        reconstruction_project_id=first_run.reconstruction_project_id,
        reconstruction_job_id=first_run.reconstruction_job_id,
        created_by_user_id=first_run.created_by_user_id,
        input_revision_id=uuid4(),
        input_archive_sha256=first_run.input_archive_sha256,
        input_file_manifest_sha256=first_run.input_file_manifest_sha256,
        source_manifest_sha256=first_run.source_manifest_sha256,
        analysis_report_id=first_run.analysis_report_id,
        analysis_report_revision=first_run.analysis_report_revision,
        analysis_report_sha256=first_run.analysis_report_sha256,
        reconstruction_plan_id=first_run.reconstruction_plan_id,
        reconstruction_plan_revision=first_run.reconstruction_plan_revision,
        reconstruction_plan_sha256=first_run.reconstruction_plan_sha256,
        input_outcome=first_run.input_outcome,
        partial_baseline_acknowledged=first_run.partial_baseline_acknowledged,
        acknowledged_limitation_codes=list(first_run.acknowledged_limitation_codes),
        status=ModernizationRunStatus.QUEUED,
        attempt_count=0,
    )
    modernization_session.add(invalid_revision_run)
    with pytest.raises(IntegrityError):
        await modernization_session.flush()
    await modernization_session.rollback()

    duplicate_operation = ProcessingOperation(
        id=uuid4(),
        project_id=parent_project_id,
        reconstruction_job_id=reconstruction_job_id,
        modernization_run_id=first_run_id,
        operation_type=ProcessingOperationType.MODERNIZATION_ANALYSIS,
        operation_key=f"duplicate-modernization-analysis:{first_run_id}",
        status=ProcessingOperationStatus.PENDING,
    )
    modernization_session.add(duplicate_operation)
    with pytest.raises(IntegrityError):
        await modernization_session.flush()
    await modernization_session.rollback()

    parent_project = await modernization_session.get(Project, parent_project_id)
    assert parent_project is not None
    unrelated_project = Project(
        workspace_id=parent_project.workspace_id,
        name=f"Unrelated {uuid4()}",
    )
    modernization_session.add(unrelated_project)
    await modernization_session.flush()
    unrelated_project_id = unrelated_project.id
    await modernization_session.commit()
    mismatched_owner_operation = ProcessingOperation(
        id=uuid4(),
        project_id=unrelated_project_id,
        reconstruction_job_id=reconstruction_job_id,
        modernization_run_id=first_run_id,
        operation_type=ProcessingOperationType.MODERNIZATION_ANALYSIS,
        operation_key=f"mismatched-modernization-owner:{first_run_id}",
        status=ProcessingOperationStatus.PENDING,
    )
    modernization_session.add(mismatched_owner_operation)
    with pytest.raises(IntegrityError):
        await modernization_session.flush()
    await modernization_session.rollback()

    first_run = await modernization_session.get(ModernizationRun, first_run_id)
    assert first_run is not None
    first_run.source_manifest_sha256 = "d" * 64
    with pytest.raises(ValueError, match="lineage.*immutable"):
        await modernization_session.flush()
    await modernization_session.rollback()

    canceled_run = await cancel_modernization_run(
        modernization_session,
        parent_project_id=parent_project_id,
        run_id=first_run_id,
    )
    assert canceled_run.status == ModernizationRunStatus.CANCELED
    canceled_operation = await modernization_session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.modernization_run_id == first_run_id)
    )
    assert canceled_operation is not None
    assert canceled_operation.status == ProcessingOperationStatus.CANCELLED
    assert canceled_operation.lease_generation == 1
    assert canceled_operation.lease_owner is None
    await modernization_session.commit()
    canceled_run.last_error = "tampered terminal evidence"
    with pytest.raises(ValueError, match="terminal modernization run's lifecycle evidence"):
        await modernization_session.flush()
    await modernization_session.rollback()

    second_run = await admit_modernization_run(
        modernization_session,
        parent_project_id=parent_project_id,
        reconstruction_job_id=reconstruction_job_id,
        input_revision_id=input_revision_id,
        created_by_user_id=created_by_user_id,
    )
    second_run_id = second_run.id
    await modernization_session.commit()

    claim = await claim_next_processing_operation(
        modernization_session,
        worker_id="modernization-integration-worker",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert claim is not None
    assert claim.modernization_run_id == second_run_id
    assert claim.operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS.value
    await modernization_session.commit()
    running_run = await modernization_session.get(ModernizationRun, second_run_id)
    assert running_run is not None
    assert running_run.status == ModernizationRunStatus.RUNNING
    assert running_run.attempt_count == claim.attempt_count == 1
    await modernization_session.commit()

    canceled_running_run = await cancel_modernization_run(
        modernization_session,
        parent_project_id=parent_project_id,
        run_id=second_run_id,
    )
    assert canceled_running_run.status == ModernizationRunStatus.CANCELED
    canceled_running_operation = await modernization_session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.modernization_run_id == second_run_id)
    )
    assert canceled_running_operation is not None
    assert canceled_running_operation.lease_generation == claim.lease_generation + 1
    await modernization_session.commit()

    stale_output = ModernizationAnalysisOutput(
        run_id=second_run_id,
        project_id=parent_project_id,
        job_id=reconstruction_job_id,
        input_revision_id=input_revision_id,
        input_archive_sha256=archive_sha256,
        input_file_manifest_sha256=file_manifest_sha256,
        report_id=analysis_report_id,
        report_sha256=analysis_report_sha256,
        plan_id=reconstruction_plan_id,
        plan_sha256=reconstruction_plan_sha256,
        analysis_payload={},
        analysis_sha256="e" * 64,
        plan_payload={"schema_version": 1},
        content_sha256="f" * 64,
    )
    with pytest.raises(ProcessingCompletionLeaseLostError):
        await complete_modernization_analysis(modernization_session, claim, stale_output)
    await modernization_session.rollback()

    third_run = await admit_modernization_run(
        modernization_session,
        parent_project_id=parent_project_id,
        reconstruction_job_id=reconstruction_job_id,
        input_revision_id=input_revision_id,
        created_by_user_id=created_by_user_id,
    )
    third_run_id = third_run.id
    await modernization_session.commit()
    purge_plan = ModernizationPlan(
        modernization_run_id=third_run_id,
        revision=1,
        payload={"schema_version": 1, "findings": []},
        content_sha256="9" * 64,
        payload_schema_version=1,
        canonicalization_version=1,
        analyzer_version="test-analyzer-v1",
    )
    modernization_session.add(purge_plan)
    await modernization_session.flush()
    purge_plan_id = purge_plan.id
    await modernization_session.commit()

    purge_operation = await request_project_deletion(
        modernization_session, project_id=parent_project_id, actor_user_id=uuid4()
    )
    repeated_purge_operation = await request_project_deletion(
        modernization_session, project_id=parent_project_id, actor_user_id=uuid4()
    )
    assert repeated_purge_operation.id == purge_operation.id
    await modernization_session.commit()
    assert purge_operation.operation_type == ProcessingOperationType.PROJECT_PURGE
    canceled_by_purge = await modernization_session.scalar(
        select(ModernizationRun).where(ModernizationRun.id == third_run_id)
    )
    assert canceled_by_purge is not None
    assert canceled_by_purge.status == ModernizationRunStatus.CANCELED
    canceled_by_purge_operation = await modernization_session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.modernization_run_id == third_run_id)
    )
    assert canceled_by_purge_operation is not None
    assert canceled_by_purge_operation.status == ProcessingOperationStatus.CANCELLED
    assert canceled_by_purge_operation.lease_generation == 1

    source = await modernization_session.scalar(
        select(ReconstructionJobSource).where(
            ReconstructionJobSource.reconstruction_job_id == reconstruction_job_id
        )
    )
    assert source is not None
    asset = await modernization_session.get(FileAsset, source.file_asset_id)
    assert asset is not None
    file_purge_operation = ProcessingOperation(
        file_asset_id=asset.id,
        operation_type=ProcessingOperationType.FILE_PURGE,
        operation_key=f"file-purge:{asset.id}",
        status=ProcessingOperationStatus.COMPLETED,
    )
    modernization_session.add(file_purge_operation)
    await modernization_session.flush()
    asset.status = FileAssetStatus.DELETED
    asset.deleted_at = now
    asset.deletion_operation_id = file_purge_operation.id
    asset.original_filename = None
    asset.original_extension = None
    asset.declared_media_type = None
    asset.sha256 = None
    asset.storage_backend = None
    asset.storage_key = None
    asset.size_bytes = 0
    asset.ingestion_batch_id = None
    asset.registration_operation_id = None
    intents = (
        await modernization_session.scalars(
            select(StorageWriteIntent).where(StorageWriteIntent.project_id == parent_project_id)
        )
    ).all()
    assert len(intents) >= 2
    intent_ids = {intent.id for intent in intents}
    intents[0].state = StorageWriteIntentState.PURGED
    intents[0].purge_started_at = now
    intents[0].purged_at = now

    purge_operation.status = ProcessingOperationStatus.PROCESSING
    purge_operation.attempt_count = 1
    purge_operation.lease_generation = 1
    purge_operation.lease_owner = "integration-project-purger"
    purge_operation.lease_expires_at = now + timedelta(minutes=2)
    await modernization_session.commit()

    claim = ProcessingClaim(
        operation_id=purge_operation.id,
        file_asset_id=None,
        operation_type=ProcessingOperationType.PROJECT_PURGE.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="integration-project-purger",
        lease_expires_at=now + timedelta(minutes=2),
        project_id=parent_project_id,
    )
    session_factory = async_sessionmaker(
        modernization_session.bind,
        expire_on_commit=False,
        autoflush=False,
    )
    with pytest.raises(FilePurgeError, match="Not every parent-project storage object"):
        await _finalize_project_purge(claim, session_factory, intent_ids, set())
    modernization_session.expire_all()
    assert await modernization_session.get(ModernizationRun, third_run_id) is not None
    assert await modernization_session.get(ModernizationPlan, purge_plan_id) is not None
    remaining_intents = (
        await modernization_session.scalars(
            select(StorageWriteIntent).where(StorageWriteIntent.id.in_(intent_ids))
        )
    ).all()
    assert len(remaining_intents) == len(intent_ids)
    for intent in remaining_intents:
        intent.state = StorageWriteIntentState.PURGED
        intent.purge_started_at = now
        intent.purged_at = now
    await modernization_session.commit()

    await _finalize_project_purge(claim, session_factory, intent_ids, set())
    modernization_session.expire_all()
    await modernization_session.refresh(purge_operation)
    assert purge_operation.status == ProcessingOperationStatus.COMPLETED
    assert await modernization_session.get(ModernizationRun, first_run_id) is None
    assert await modernization_session.get(ModernizationRun, second_run_id) is None
    assert await modernization_session.get(ModernizationRun, third_run_id) is None
    assert await modernization_session.get(ModernizationPlan, purge_plan_id) is None
    assert (
        await modernization_session.scalar(
            select(ModernizationPlan.id).where(
                ModernizationPlan.modernization_run_id.in_(
                    [first_run_id, second_run_id, third_run_id]
                )
            )
        )
        is None
    )
    assert (
        await modernization_session.scalar(
            select(StorageWriteIntent.id).where(StorageWriteIntent.id.in_(intent_ids))
        )
        is None
    )
    await modernization_session.commit()
    repeated_purge_operation = await request_project_deletion(
        modernization_session, project_id=parent_project_id, actor_user_id=uuid4()
    )
    assert repeated_purge_operation.id == purge_operation.id
    assert repeated_purge_operation.status == ProcessingOperationStatus.COMPLETED


async def make_running_modernization_claim(
    session: AsyncSession,
) -> tuple[UUID, UUID, ProcessingClaim, UUID, UUID, str, str]:
    job, report = await make_planning_ready_job(session)
    await run_reconstruction_planning(session, job_id=job.id)
    job = await session.get(ReconstructionJob, job.id)
    assert job is not None
    reconstruction_project = await session.get(ReconstructionProject, job.reconstruction_project_id)
    plan = await session.scalar(
        select(ReconstructionPlan).where(ReconstructionPlan.reconstruction_job_id == job.id)
    )
    assert reconstruction_project is not None
    assert plan is not None
    job.status = ReconstructionJobStatus.SUCCEEDED
    job.outcome = ReconstructionOutcome.SUCCESS
    job.analysis_report_id = report.id
    job.reconstruction_plan_id = plan.id

    now = datetime.now(UTC)
    manifest = {
        "schema_version": 1,
        "files": [{"path": "src/App.tsx", "sha256": "a" * 64, "size_bytes": 12}],
    }
    file_manifest_sha256 = hashlib.sha256(
        json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    archive_sha256 = "b" * 64
    archive_intent = StorageWriteIntent(
        id=uuid4(),
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=f"generated/{uuid4()}/archive.zip",
        project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=now,
        published_at=now,
    )
    manifest_intent = StorageWriteIntent(
        id=uuid4(),
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=f"generated/{uuid4()}/manifest.json",
        project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=now,
        published_at=now,
    )
    revision = GeneratedProjectRevision(
        parent_project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        revision_number=1,
        generation_attempt_number=1,
        repair_attempt_number=None,
        supersedes_revision_id=None,
        source_manifest_sha256=job.manifest_sha256,
        analysis_report_id=report.id,
        analysis_report_revision=report.revision,
        analysis_report_sha256=report.content_sha256,
        reconstruction_plan_id=plan.id,
        reconstruction_plan_revision=plan.revision,
        reconstruction_plan_sha256=plan.content_sha256,
        generator_version="m12.6-test-generator",
        toolchain_metadata={"test": True},
        file_manifest=manifest,
        file_manifest_sha256=file_manifest_sha256,
        archive_sha256=archive_sha256,
        archive_size_bytes=100,
        manifest_size_bytes=100,
        archive_write_intent_id=archive_intent.id,
        manifest_write_intent_id=manifest_intent.id,
        outcome=ReconstructionOutcome.SUCCESS,
        limitation_codes=[],
    )
    session.add_all([archive_intent, manifest_intent])
    await session.flush()
    session.add(revision)
    await session.flush()
    for profile in (
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    ):
        session.add(
            GeneratedProjectValidationResult(
                parent_project_id=reconstruction_project.project_id,
                reconstruction_job_id=job.id,
                generated_project_revision_id=revision.id,
                validation_attempt_number=1,
                execution_id=uuid4(),
                profile=profile,
                profile_version="fixed-profile-v1",
                runtime_version="docker-test-runtime-v1",
                source_manifest_sha256=job.manifest_sha256,
                archive_sha256=archive_sha256,
                input_sha256="c" * 64,
                status="succeeded",
                exit_code=0,
                cleanup_succeeded=True,
                diagnostics=[],
            )
        )
    await session.execute(
        update(ProcessingOperation)
        .where(
            ProcessingOperation.reconstruction_job_id == job.id,
            ProcessingOperation.operation_type.in_(
                {
                    ProcessingOperationType.RECONSTRUCTION_GENERATION,
                    ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                    ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                }
            ),
            ProcessingOperation.status.in_(
                {
                    ProcessingOperationStatus.PENDING,
                    ProcessingOperationStatus.PROCESSING,
                    ProcessingOperationStatus.RETRY_WAIT,
                }
            ),
        )
        .values(
            status=ProcessingOperationStatus.COMPLETED,
            lease_owner=None,
            lease_expires_at=None,
            next_attempt_at=None,
            last_attempt_finished_at=now,
        )
    )
    await session.commit()

    run = await admit_modernization_run(
        session,
        parent_project_id=reconstruction_project.project_id,
        reconstruction_job_id=job.id,
        input_revision_id=revision.id,
        created_by_user_id=reconstruction_project.created_by_user_id,
    )
    parent_project_id = reconstruction_project.project_id
    run_id = run.id
    job_id = job.id
    revision_id = revision.id
    await session.commit()

    claim = await claim_next_processing_operation(
        session,
        worker_id="modernization-concurrency-worker",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert claim is not None
    assert claim.modernization_run_id == run_id
    assert claim.operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS.value
    await session.commit()
    return (
        parent_project_id,
        run_id,
        claim,
        job_id,
        revision_id,
        archive_sha256,
        file_manifest_sha256,
    )


@pytest.mark.asyncio
async def test_modernization_cancellation_serializes_with_worker_failure(
    modernization_session: AsyncSession,
) -> None:
    (
        parent_project_id,
        run_id,
        claim,
        job_id,
        revision_id,
        archive_sha256,
        file_manifest_sha256,
    ) = await make_running_modernization_claim(modernization_session)
    schema = await modernization_session.scalar(text("SELECT current_schema()"))
    assert schema is not None
    settings = get_settings()
    suffix = uuid4().hex
    failure_application = f"m127-failure-{suffix}"
    cancel_application = f"m127-cancel-{suffix}"
    gate_table = f"test_failure_gate_{suffix}"
    trigger_function = f"test_failure_gate_fn_{suffix}"
    trigger_name = f"test_failure_gate_trigger_{suffix}"
    operation_id = claim.operation_id
    await modernization_session.execute(
        text(f"CREATE TABLE {gate_table} (released boolean NOT NULL)")
    )
    await modernization_session.execute(text(f"INSERT INTO {gate_table} VALUES (false)"))
    await modernization_session.execute(
        text(
            f"""CREATE FUNCTION {trigger_function}() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE gate_released boolean;
            BEGIN
                IF OLD.id = '{operation_id}'::uuid AND OLD.status = 'processing'
                   AND NEW.status = 'failed' THEN
                    LOOP
                        PERFORM pg_sleep(0.02);
                        SELECT released INTO gate_released FROM {gate_table};
                        EXIT WHEN gate_released;
                    END LOOP;
                END IF;
                RETURN NEW;
            END;
            $$"""
        )
    )
    await modernization_session.execute(
        text(
            f"CREATE TRIGGER {trigger_name} BEFORE UPDATE ON processing_operations "
            f"FOR EACH ROW EXECUTE FUNCTION {trigger_function}()"
        )
    )
    await modernization_session.commit()

    database_url = settings.database_url.get_secret_value()
    failure_engine = create_async_engine(
        database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "search_path": schema,
                "application_name": failure_application,
            }
        },
    )
    cancel_engine = create_async_engine(
        database_url,
        poolclass=NullPool,
        connect_args={
            "server_settings": {
                "search_path": schema,
                "application_name": cancel_application,
            }
        },
    )
    failure_factory = async_sessionmaker(failure_engine, expire_on_commit=False, autoflush=False)
    cancel_factory = async_sessionmaker(cancel_engine, expire_on_commit=False, autoflush=False)

    async def fail_worker() -> ProcessingOperationStatus:
        async with failure_factory() as session:
            result = await transition_processing_failure(
                session,
                claim,
                disposition=ProcessingFailureDisposition.PERMANENT,
                error_code="TEST_FAILURE",
                error_message="A controlled modernization worker failure.",
                settings=settings,
            )
            return result.status

    async def cancel_run() -> None:
        async with cancel_factory() as session:
            await cancel_modernization_run(
                session,
                parent_project_id=parent_project_id,
                run_id=run_id,
            )

    async def wait_for_activity(
        application_name: str,
        *,
        wait_event: str | None = None,
        wait_event_type: str | None = None,
    ) -> dict[str, object]:
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            activity_result = await modernization_session.execute(
                text(
                    "SELECT wait_event, wait_event_type, query "
                    "FROM pg_stat_activity WHERE application_name = :application_name"
                ),
                {"application_name": application_name},
            )
            activity = activity_result.mappings().one_or_none()
            await modernization_session.commit()
            if activity is not None and (
                (wait_event is None or activity["wait_event"] == wait_event)
                and (wait_event_type is None or activity["wait_event_type"] == wait_event_type)
            ):
                return dict(activity)
            await asyncio.sleep(0.01)
        raise AssertionError(f"PostgreSQL backend {application_name} did not reach expected wait.")

    failure_task = asyncio.create_task(fail_worker())
    cancellation_task: asyncio.Task[None] | None = None
    try:
        await wait_for_activity(failure_application, wait_event="PgSleep")
        cancellation_task = asyncio.create_task(cancel_run())
        assert cancellation_task is not None
        cancellation_wait = await wait_for_activity(
            cancel_application,
            wait_event_type="Lock",
        )
        assert "projects" in str(cancellation_wait["query"]).lower()

        await modernization_session.execute(text(f"UPDATE {gate_table} SET released = true"))
        await modernization_session.commit()
        assert await asyncio.wait_for(failure_task, timeout=10) == ProcessingOperationStatus.FAILED
        with pytest.raises(ModernizationRunNotCancelableError):
            await asyncio.wait_for(cancellation_task, timeout=10)
    finally:
        await asyncio.wait_for(
            modernization_session.execute(text(f"UPDATE {gate_table} SET released = true")),
            timeout=10,
        )
        await asyncio.wait_for(modernization_session.commit(), timeout=10)
        for task in (failure_task, cancellation_task):
            if task is None:
                continue
            try:
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=10)
            except TimeoutError:
                task.cancel()
                with suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=5)
        await failure_engine.dispose()
        await cancel_engine.dispose()

    modernization_session.expire_all()
    persisted_run = await modernization_session.get(ModernizationRun, run_id)
    persisted_operation = await modernization_session.get(ProcessingOperation, claim.operation_id)
    assert persisted_run is not None
    assert persisted_operation is not None
    assert persisted_run.status == ModernizationRunStatus.FAILED
    assert persisted_run.outcome == ModernizationOutcome.FAILURE
    assert persisted_operation.status == ProcessingOperationStatus.FAILED
    assert persisted_operation.lease_owner is None
    assert persisted_operation.lease_expires_at is None

    pinned_run = await modernization_session.get(ModernizationRun, run_id)
    assert pinned_run is not None
    stale_output = ModernizationAnalysisOutput(
        run_id=run_id,
        project_id=parent_project_id,
        job_id=job_id,
        input_revision_id=revision_id,
        input_archive_sha256=archive_sha256,
        input_file_manifest_sha256=file_manifest_sha256,
        report_id=pinned_run.analysis_report_id,
        report_sha256=pinned_run.analysis_report_sha256,
        plan_id=pinned_run.reconstruction_plan_id,
        plan_sha256=pinned_run.reconstruction_plan_sha256,
        analysis_payload={},
        analysis_sha256="e" * 64,
        plan_payload={"schema_version": 1},
        content_sha256="f" * 64,
    )
    await modernization_session.commit()
    with pytest.raises(ProcessingCompletionLeaseLostError):
        await complete_modernization_analysis(modernization_session, claim, stale_output)
    await modernization_session.rollback()
    assert (
        await modernization_session.scalar(
            select(ModernizationPlan.id).where(ModernizationPlan.modernization_run_id == run_id)
        )
        is None
    )
    await modernization_session.commit()
    with pytest.raises(ProcessingFailureLeaseLostError):
        await transition_processing_failure(
            modernization_session,
            claim,
            disposition=ProcessingFailureDisposition.PERMANENT,
            error_code="STALE_FAILURE",
            error_message="A stale worker must not transition a terminal run.",
            settings=settings,
        )


@pytest.mark.asyncio
async def test_modernization_claim_serializes_with_cancellation(
    modernization_session: AsyncSession,
) -> None:
    (
        parent_project_id,
        run_id,
        stale_claim,
        job_id,
        revision_id,
        archive_sha256,
        file_manifest_sha256,
    ) = await make_running_modernization_claim(modernization_session)
    await modernization_session.execute(
        update(ProcessingOperation)
        .where(ProcessingOperation.id == stale_claim.operation_id)
        .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
    )
    await modernization_session.commit()

    schema = await modernization_session.scalar(text("SELECT current_schema()"))
    assert schema is not None
    settings = get_settings()
    database_url = settings.database_url.get_secret_value()
    suffix = uuid4().hex
    blocker_application = f"m127-claim-blocker-{suffix}"
    cancel_application = f"m127-claim-cancel-{suffix}"
    claim_application = f"m127-claim-worker-{suffix}"

    def create_engine(application_name: str):
        return create_async_engine(
            database_url,
            poolclass=NullPool,
            connect_args={
                "server_settings": {
                    "search_path": schema,
                    "application_name": application_name,
                }
            },
        )

    blocker_engine = create_engine(blocker_application)
    cancel_engine = create_engine(cancel_application)
    claim_engine = create_engine(claim_application)
    blocker_factory = async_sessionmaker(blocker_engine, expire_on_commit=False, autoflush=False)
    cancel_factory = async_sessionmaker(cancel_engine, expire_on_commit=False, autoflush=False)
    claim_factory = async_sessionmaker(claim_engine, expire_on_commit=False, autoflush=False)
    blocker_session = blocker_factory()
    cancellation_task: asyncio.Task[ModernizationRun] | None = None
    claim_task: asyncio.Task[ProcessingClaim | None] | None = None

    async def cancel_run() -> ModernizationRun:
        async with cancel_factory() as session:
            return await cancel_modernization_run(
                session,
                parent_project_id=parent_project_id,
                run_id=run_id,
            )

    async def claim_operation() -> ProcessingClaim | None:
        async with claim_factory() as session:
            return await claim_next_processing_operation(
                session,
                worker_id="modernization-racing-worker",
                lease_seconds=60,
                settings=settings,
            )

    async def wait_for_lock_wait(application_name: str) -> dict[str, object]:
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            result = await modernization_session.execute(
                text(
                    "SELECT wait_event_type, wait_event, query "
                    "FROM pg_stat_activity WHERE application_name = :application_name"
                ),
                {"application_name": application_name},
            )
            activity = result.mappings().one_or_none()
            await modernization_session.commit()
            if activity is not None and activity["wait_event_type"] == "Lock":
                return dict(activity)
            await asyncio.sleep(0.01)
        raise AssertionError(f"PostgreSQL backend {application_name} did not reach a lock wait.")

    try:
        await blocker_session.begin()
        locked_run = await blocker_session.scalar(
            select(ModernizationRun).where(ModernizationRun.id == run_id).with_for_update()
        )
        assert locked_run is not None

        cancellation_task = asyncio.create_task(cancel_run())
        cancellation_wait = await wait_for_lock_wait(cancel_application)
        assert "modernization_runs" in str(cancellation_wait["query"]).lower()

        claim_task = asyncio.create_task(claim_operation())
        claim_wait = await wait_for_lock_wait(claim_application)
        # With the canonical order, the claim waits on Project behind cancellation. The old
        # operation-first implementation instead holds ProcessingOperation and waits on the run.
        assert "projects" in str(claim_wait["query"]).lower()

        await asyncio.wait_for(blocker_session.commit(), timeout=10)
        canceled_run = await asyncio.wait_for(cancellation_task, timeout=10)
        assert canceled_run.status == ModernizationRunStatus.CANCELED
        assert await asyncio.wait_for(claim_task, timeout=10) is None
    finally:
        if blocker_session.in_transaction():
            with suppress(TimeoutError):
                await asyncio.wait_for(blocker_session.rollback(), timeout=5)
        for task in (cancellation_task, claim_task):
            if task is not None:
                try:
                    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=10)
                except TimeoutError:
                    task.cancel()
                    with suppress(TimeoutError):
                        await asyncio.wait_for(
                            asyncio.gather(task, return_exceptions=True), timeout=5
                        )
        await blocker_session.close()
        await blocker_engine.dispose()
        await cancel_engine.dispose()
        await claim_engine.dispose()

    modernization_session.expire_all()
    persisted_run = await modernization_session.get(ModernizationRun, run_id)
    persisted_operation = await modernization_session.get(
        ProcessingOperation, stale_claim.operation_id
    )
    assert persisted_run is not None
    assert persisted_operation is not None
    assert persisted_run.status == ModernizationRunStatus.CANCELED
    assert persisted_run.outcome == ModernizationOutcome.CANCELED
    assert persisted_operation.status == ProcessingOperationStatus.CANCELLED
    assert persisted_operation.lease_generation > stale_claim.lease_generation
    assert persisted_operation.lease_owner is None
    assert persisted_operation.lease_expires_at is None
    assert (
        await modernization_session.scalar(
            select(ModernizationPlan.id).where(ModernizationPlan.modernization_run_id == run_id)
        )
        is None
    )
    revision_ids = list(
        await modernization_session.scalars(
            select(GeneratedProjectRevision.id).where(
                GeneratedProjectRevision.reconstruction_job_id == job_id
            )
        )
    )
    assert len(revision_ids) == 1
    await modernization_session.commit()

    stale_output = ModernizationAnalysisOutput(
        run_id=run_id,
        project_id=parent_project_id,
        job_id=job_id,
        input_revision_id=revision_id,
        input_archive_sha256=archive_sha256,
        input_file_manifest_sha256=file_manifest_sha256,
        report_id=persisted_run.analysis_report_id,
        report_sha256=persisted_run.analysis_report_sha256,
        plan_id=persisted_run.reconstruction_plan_id,
        plan_sha256=persisted_run.reconstruction_plan_sha256,
        analysis_payload={},
        analysis_sha256="e" * 64,
        plan_payload={"schema_version": 1},
        content_sha256="f" * 64,
    )
    with pytest.raises(ProcessingCompletionLeaseLostError):
        await complete_modernization_analysis(modernization_session, stale_claim, stale_output)
    await modernization_session.rollback()
    assert (
        await modernization_session.scalar(
            select(ModernizationPlan.id).where(ModernizationPlan.modernization_run_id == run_id)
        )
        is None
    )


@pytest.mark.asyncio
async def test_modernization_stale_worker_rejected_after_newer_attempt_claimed(
    modernization_session: AsyncSession,
) -> None:
    (
        parent_project_id,
        run_id,
        stale_claim,
        job_id,
        revision_id,
        archive_sha256,
        file_manifest_sha256,
    ) = await make_running_modernization_claim(modernization_session)
    await modernization_session.execute(
        update(ProcessingOperation)
        .where(ProcessingOperation.id == stale_claim.operation_id)
        .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
    )
    await modernization_session.commit()

    current_claim = await claim_next_processing_operation(
        modernization_session,
        worker_id="modernization-newer-attempt-worker",
        lease_seconds=60,
        settings=get_settings(),
    )
    assert current_claim is not None
    assert current_claim.operation_id == stale_claim.operation_id
    assert current_claim.attempt_count == stale_claim.attempt_count + 1
    assert current_claim.lease_generation > stale_claim.lease_generation
    assert current_claim.lease_owner != stale_claim.lease_owner
    event = await modernization_session.scalar(
        select(ProcessingOperationEvent).where(
            ProcessingOperationEvent.operation_id == stale_claim.operation_id
        )
    )
    assert event is not None
    assert event.action == ProcessingOperationEventAction.LEASE_RECLAIMED
    assert event.actor_user_id is None
    assert event.project_id == parent_project_id
    assert event.previous_lease_owner == stale_claim.lease_owner
    assert event.new_lease_generation == current_claim.lease_generation

    current_run = await modernization_session.get(ModernizationRun, run_id)
    assert current_run is not None
    stale_output = ModernizationAnalysisOutput(
        run_id=run_id,
        project_id=parent_project_id,
        job_id=job_id,
        input_revision_id=revision_id,
        input_archive_sha256=archive_sha256,
        input_file_manifest_sha256=file_manifest_sha256,
        report_id=current_run.analysis_report_id,
        report_sha256=current_run.analysis_report_sha256,
        plan_id=current_run.reconstruction_plan_id,
        plan_sha256=current_run.reconstruction_plan_sha256,
        analysis_payload={},
        analysis_sha256="e" * 64,
        plan_payload={"schema_version": 1},
        content_sha256="f" * 64,
    )
    await modernization_session.commit()

    with pytest.raises(ProcessingCompletionLeaseLostError):
        await complete_modernization_analysis(modernization_session, stale_claim, stale_output)
    await modernization_session.rollback()

    persisted_operation = await modernization_session.get(
        ProcessingOperation, stale_claim.operation_id
    )
    persisted_run = await modernization_session.get(ModernizationRun, run_id)
    assert persisted_operation is not None
    assert persisted_run is not None
    assert persisted_operation.status == ProcessingOperationStatus.PROCESSING
    assert persisted_operation.lease_owner == current_claim.lease_owner
    assert persisted_operation.lease_generation == current_claim.lease_generation
    assert persisted_operation.attempt_count == current_claim.attempt_count
    assert persisted_run.status == ModernizationRunStatus.RUNNING
    assert persisted_run.attempt_count == current_claim.attempt_count
    assert (
        await modernization_session.scalar(
            select(ModernizationPlan.id).where(ModernizationPlan.modernization_run_id == run_id)
        )
        is None
    )
