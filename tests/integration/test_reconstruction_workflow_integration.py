import importlib.util
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.db.base import Base
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionStage,
    ReconstructionStrategy,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.reconstruction_workflow import (
    ReconstructionJobTransitionError,
    ReconstructionSourceAssetNotFoundError,
    ReconstructionSourceSpec,
    ReconstructionStageTransitionError,
    admit_reconstruction_job,
    begin_reconstruction_stage,
    cancel_reconstruction_job,
    complete_analysis_only_job,
    complete_reconstruction_stage,
    create_reconstruction_project,
    fail_reconstruction_job,
    fail_reconstruction_stage,
    persist_analysis_report_and_plan,
    recover_reconstruction_job,
    start_reconstruction_job,
)
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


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
            names = (
                "workspaces",
                "projects",
                "users",
                "workspace_memberships",
                "ingestion_batches",
                "file_registration_operations",
                "processing_operations",
                "file_assets",
            )
            tables = [Base.metadata.tables[name] for name in names]

            def create_schema(sync_connection: Connection) -> None:
                Base.metadata.create_all(sync_connection, tables=tables)
                with Operations.context(MigrationContext.configure(sync_connection)):
                    load_reconstruction_migration().upgrade()

            await connection.run_sync(create_schema)
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with factory() as session:
            yield session
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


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
async def test_order_and_analysis_only_invariants(reconstruction_session: AsyncSession) -> None:
    job, _, _ = await make_job(reconstruction_session, mode=ReconstructionMode.ANALYSIS_ONLY)
    job_id = job.id
    await start_reconstruction_job(reconstruction_session, job_id)
    with pytest.raises(ReconstructionStageTransitionError, match="order"):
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
        ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        ReconstructionStage.PLANNING,
    ):
        checkpoint = await begin_reconstruction_stage(
            reconstruction_session, job_id=job_id, stage=stage
        )
        if stage == ReconstructionStage.PLANNING:
            await persist_analysis_report_and_plan(
                reconstruction_session, job_id=job_id, report_payload={}, plan_payload={}
            )
        await complete_reconstruction_stage(
            reconstruction_session,
            job_id=job_id,
            stage=stage,
            attempt_number=checkpoint.attempt_count,
        )
    completed = await complete_analysis_only_job(reconstruction_session, job_id)
    assert completed.status == ReconstructionJobStatus.SUCCEEDED
    assert completed.outcome == ReconstructionOutcome.ANALYSIS_ONLY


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
        ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
        ReconstructionStage.PLANNING,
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
    with pytest.raises(ReconstructionStageTransitionError, match="order"):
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
async def test_reconstruction_api_enforces_project_reader_and_writer_roles(
    reconstruction_session: AsyncSession,
) -> None:
    job, reconstruction_project, _ = await make_job(reconstruction_session)
    owner = await reconstruction_session.get(User, reconstruction_project.created_by_user_id)
    assert owner is not None
    project_id = reconstruction_project.project_id
    reconstruction_project_id = reconstruction_project.id
    job_id = job.id
    outsider = User(email=f"outsider-{uuid4()}@example.com", password_hash="test-hash")
    reconstruction_session.add(outsider)
    await reconstruction_session.commit()
    job_url = (
        f"/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}"
    )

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

            active_user = outsider
            outsider_read = await client.get(job_url)
            assert outsider_read.status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


@pytest.mark.asyncio
async def test_migration_downgrade_removes_reconstruction_schema(
    reconstruction_session: AsyncSession,
) -> None:
    assert reconstruction_session.bind is not None

    def downgrade(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            load_reconstruction_migration().downgrade()

    async with reconstruction_session.bind.begin() as connection:
        await connection.run_sync(downgrade)
