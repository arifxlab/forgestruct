import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionMode,
    ReconstructionStage,
    ReconstructionStrategy,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionJob,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.file_purge import (
    ProjectPurgePendingError,
    purge_file_asset,
    purge_project,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.project_deletion import request_project_deletion
from backend.app.services.reconstruction_generation_service import generate_reconstruction_project
from backend.app.services.reconstruction_packaging import build_output_package
from backend.app.services.reconstruction_workflow import (
    ReconstructionSourceSpec,
    admit_reconstruction_job,
    begin_reconstruction_stage,
    complete_reconstruction_stage,
    create_reconstruction_project,
    persist_analysis_report_only,
    persist_enriched_analysis_report,
    run_reconstruction_planning,
    start_reconstruction_job,
)
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def make_generation_ready_job(
    db_session: AsyncSession,
    tmp_path: Path,
) -> tuple[Project, ReconstructionJob, FileAsset, LocalStorageBackend, Settings]:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
            "storage_backend": "local",
        }
    )
    storage = LocalStorageBackend(settings.storage_local_path)
    source_bytes = (
        b"<!doctype html><html><head><title>Catalog</title></head>"
        b"<body><main><h1>Catalog</h1></main></body></html>"
    )
    source_key = str(uuid4())
    source_path = tmp_path / f"{uuid4()}.html"
    source_path.write_bytes(source_bytes)
    await storage.store(source_path, source_key)

    workspace = Workspace(name=f"Project purge workspace {uuid4()}")
    user = User(email=f"project-purge-{uuid4()}@example.com", password_hash="test-hash")
    db_session.add_all([workspace, user])
    await db_session.flush()
    project = Project(workspace_id=workspace.id, name=f"Project purge parent {uuid4()}")
    db_session.add_all(
        [
            project,
            WorkspaceMembership(
                workspace_id=workspace.id,
                user_id=user.id,
                role=WorkspaceRole.OWNER,
            ),
        ]
    )
    await db_session.flush()
    asset = FileAsset(
        project_id=project.id,
        original_filename="index.html",
        original_extension="html",
        declared_media_type="text/html",
        size_bytes=len(source_bytes),
        sha256=hashlib.sha256(source_bytes).hexdigest(),
        storage_backend="local",
        storage_key=source_key,
        status=FileAssetStatus.AVAILABLE,
    )
    db_session.add(
        StorageWriteIntent(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=source_key,
            file_asset=asset,
            state=StorageWriteIntentState.PUBLISHED,
        )
    )
    await db_session.commit()

    reconstruction_project = await create_reconstruction_project(
        db_session,
        project_id=project.id,
        created_by_user_id=user.id,
        display_name="Project purge generation test",
    )
    job = await admit_reconstruction_job(
        db_session,
        project_id=project.id,
        reconstruction_project_id=reconstruction_project.id,
        strategy=ReconstructionStrategy.FAITHFUL,
        reconstruction_mode=ReconstructionMode.RECONSTRUCTION,
        sources=[ReconstructionSourceSpec(asset.id, "index.html", "primary")],
    )
    await start_reconstruction_job(db_session, job.id)
    for stage in (
        ReconstructionStage.CLASSIFICATION,
        ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
    ):
        checkpoint = await begin_reconstruction_stage(db_session, job_id=job.id, stage=stage)
        await complete_reconstruction_stage(
            db_session,
            job_id=job.id,
            stage=stage,
            attempt_number=checkpoint.attempt_count,
        )
    source_report = await persist_analysis_report_only(
        db_session,
        job_id=job.id,
        report_payload={
            "schema_version": 1,
            "manifest_sha256": job.manifest_sha256,
            "classification": {},
            "entries": [],
            "references": [],
            "dependencies": [],
            "limitations": [],
            "findings": [],
        },
    )
    behavior_checkpoint = await begin_reconstruction_stage(
        db_session,
        job_id=job.id,
        stage=ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
    )
    await persist_enriched_analysis_report(
        db_session,
        job_id=job.id,
        parent_report_id=source_report.id,
        parent_report_sha256=source_report.content_sha256,
        report_payload={
            **source_report.payload,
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
    await run_reconstruction_planning(db_session, job_id=job.id)
    return project, job, asset, storage, settings


async def _make_generated_revision(
    db_session: AsyncSession,
    tmp_path: Path,
) -> tuple[
    Project,
    ReconstructionJob,
    FileAsset,
    GeneratedProjectRevision,
    LocalStorageBackend,
    Settings,
]:
    project, job, asset, storage, settings = await make_generation_ready_job(db_session, tmp_path)
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    revision = await generate_reconstruction_project(factory, job.id, settings=settings)
    return project, job, asset, revision, storage, settings


@pytest.mark.asyncio
async def test_project_deletion_purges_children_and_retries_partial_artifact_cleanup(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, job, asset, first_revision, storage, settings = await _make_generated_revision(
        db_session,
        tmp_path,
    )
    project_id = project.id
    source_key = asset.storage_key
    assert source_key is not None
    session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )

    first_archive_intent = await db_session.get(
        StorageWriteIntent,
        first_revision.archive_write_intent_id,
    )
    first_manifest_intent = await db_session.get(
        StorageWriteIntent,
        first_revision.manifest_write_intent_id,
    )
    assert first_archive_intent is not None and first_manifest_intent is not None
    first_archive_path = tmp_path / f"{uuid4()}.zip"
    first_manifest_path = tmp_path / f"{uuid4()}.json"
    await storage.copy_to(first_archive_intent.object_key, first_archive_path)
    await storage.copy_to(first_manifest_intent.object_key, first_manifest_path)
    archive_bytes = first_archive_path.read_bytes()
    manifest_bytes = first_manifest_path.read_bytes()

    superseding_archive_key = str(uuid4())
    superseding_manifest_key = str(uuid4())
    for key, content in (
        (superseding_archive_key, archive_bytes),
        (superseding_manifest_key, manifest_bytes),
    ):
        source = tmp_path / f"{uuid4()}.artifact"
        source.write_bytes(content)
        await storage.store(source, key)

    superseding_archive_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=superseding_archive_key,
        project_id=project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
    )
    superseding_manifest_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=superseding_manifest_key,
        project_id=project_id,
        reconstruction_job_id=job.id,
        state=StorageWriteIntentState.PUBLISHED,
    )
    db_session.add_all(
        [
            superseding_archive_intent,
            superseding_manifest_intent,
        ]
    )
    await db_session.flush()
    superseding_revision = GeneratedProjectRevision(
        parent_project_id=project_id,
        reconstruction_job_id=job.id,
        revision_number=2,
        generation_attempt_number=first_revision.generation_attempt_number,
        repair_attempt_number=1,
        supersedes_revision_id=first_revision.id,
        source_manifest_sha256=first_revision.source_manifest_sha256,
        analysis_report_id=first_revision.analysis_report_id,
        analysis_report_revision=first_revision.analysis_report_revision,
        analysis_report_sha256=first_revision.analysis_report_sha256,
        reconstruction_plan_id=first_revision.reconstruction_plan_id,
        reconstruction_plan_revision=first_revision.reconstruction_plan_revision,
        reconstruction_plan_sha256=first_revision.reconstruction_plan_sha256,
        generator_version=first_revision.generator_version,
        toolchain_metadata=first_revision.toolchain_metadata,
        file_manifest=first_revision.file_manifest,
        file_manifest_sha256=first_revision.file_manifest_sha256,
        archive_sha256=first_revision.archive_sha256,
        archive_size_bytes=first_revision.archive_size_bytes,
        manifest_size_bytes=first_revision.manifest_size_bytes,
        archive_write_intent_id=superseding_archive_intent.id,
        manifest_write_intent_id=superseding_manifest_intent.id,
        outcome=first_revision.outcome,
        limitation_codes=first_revision.limitation_codes,
    )
    db_session.add(superseding_revision)
    await db_session.flush()

    mandatory_profiles = (
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    )

    def validation_rows(
        revision: GeneratedProjectRevision,
    ) -> list[GeneratedProjectValidationResult]:
        return [
            GeneratedProjectValidationResult(
                parent_project_id=project_id,
                reconstruction_job_id=job.id,
                generated_project_revision_id=revision.id,
                validation_attempt_number=1,
                execution_id=uuid4(),
                profile=profile,
                profile_version="generated-project-profile-v2",
                runtime_version="docker-runtime-test-v1",
                source_manifest_sha256=revision.source_manifest_sha256,
                archive_sha256=revision.archive_sha256,
                input_sha256=hashlib.sha256(f"{revision.id}:{profile}".encode()).hexdigest(),
                status="succeeded",
                exit_code=0,
                cleanup_succeeded=True,
                diagnostics=[],
            )
            for profile in mandatory_profiles
        ]

    first_validation_results = validation_rows(first_revision)
    superseding_validation_results = validation_rows(superseding_revision)
    db_session.add_all([*first_validation_results, *superseding_validation_results])
    await db_session.flush()
    first_package = build_output_package(first_revision, archive_bytes, first_validation_results)
    superseding_package = build_output_package(
        superseding_revision,
        archive_bytes,
        superseding_validation_results,
    )
    package_builds = [first_package, superseding_package]
    package_keys = [str(uuid4()), str(uuid4())]
    for package_key, package_build in zip(package_keys, package_builds, strict=True):
        source = tmp_path / f"{uuid4()}.package.zip"
        source.write_bytes(package_build.archive_bytes)
        await storage.store(source, package_key)
    package_intents = [
        StorageWriteIntent(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
            object_key=package_key,
            project_id=project_id,
            reconstruction_job_id=job.id,
            state=StorageWriteIntentState.PUBLISHED,
        )
        for package_key in package_keys
    ]
    db_session.add_all(package_intents)
    await db_session.flush()
    db_session.add_all(
        [
            OutputPackage(
                parent_project_id=project_id,
                reconstruction_job_id=job.id,
                generated_project_revision_id=revision.id,
                source_manifest_sha256=revision.source_manifest_sha256,
                analysis_report_id=revision.analysis_report_id,
                analysis_report_revision=revision.analysis_report_revision,
                analysis_report_sha256=revision.analysis_report_sha256,
                reconstruction_plan_id=revision.reconstruction_plan_id,
                reconstruction_plan_revision=revision.reconstruction_plan_revision,
                reconstruction_plan_sha256=revision.reconstruction_plan_sha256,
                package_version=package_build.package_version,
                toolchain_metadata=revision.toolchain_metadata,
                package_manifest=package_build.package_manifest,
                package_manifest_sha256=package_build.package_manifest_sha256,
                package_manifest_size_bytes=len(package_build.package_manifest_bytes),
                package_sha256=package_build.archive_sha256,
                package_size_bytes=len(package_build.archive_bytes),
                package_write_intent_id=package_intent.id,
                validation_result_ids=[str(item.id) for item in validation_results],
                mandatory_profile_versions={
                    item.profile: item.profile_version for item in validation_results
                },
                outcome=package_build.outcome,
                limitation_codes=package_build.package_manifest["limitations"],
            )
            for revision, package_build, package_intent, validation_results in zip(
                [first_revision, superseding_revision],
                package_builds,
                package_intents,
                [first_validation_results, superseding_validation_results],
                strict=True,
            )
        ]
    )
    await db_session.commit()
    generated_keys = [
        first_archive_intent.object_key,
        first_manifest_intent.object_key,
        superseding_archive_key,
        superseding_manifest_key,
        *package_keys,
    ]

    purge_operation = await request_project_deletion(db_session, project_id, actor_user_id=uuid4())
    purge_operation_id = purge_operation.id
    await db_session.commit()
    await db_session.refresh(project)
    assert project.status == ProjectStatus.DELETING
    await db_session.commit()
    repeated = await request_project_deletion(db_session, project_id, actor_user_id=uuid4())
    assert repeated.id == purge_operation_id
    purge_operation.status = ProcessingOperationStatus.PROCESSING
    purge_operation.attempt_count = 1
    purge_operation.lease_generation = 1
    purge_operation.lease_owner = "project-purge-worker"
    lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
    purge_operation.lease_expires_at = lease_expires_at
    await db_session.commit()

    project_claim = ProcessingClaim(
        operation_id=purge_operation_id,
        file_asset_id=None,
        operation_type=ProcessingOperationType.PROJECT_PURGE.value,
        attempt_count=1,
        lease_generation=1,
        lease_owner="project-purge-worker",
        lease_expires_at=lease_expires_at,
        project_id=project_id,
    )

    with pytest.raises(ProjectPurgePendingError):
        await purge_project(project_claim, session_factory, settings)

    child_operations = list(
        (
            await db_session.scalars(
                select(ProcessingOperation).where(
                    ProcessingOperation.file_asset_id == asset.id,
                    ProcessingOperation.operation_type == ProcessingOperationType.FILE_PURGE,
                )
            )
        ).all()
    )
    assert len(child_operations) == 1
    for child in child_operations:
        child.status = ProcessingOperationStatus.PROCESSING
        child.attempt_count = 1
        child.lease_generation = 1
        child.lease_owner = "file-purge-worker"
        child_expiry = datetime.now(UTC) + timedelta(minutes=5)
        child.lease_expires_at = child_expiry
        await db_session.commit()
        child_claim = ProcessingClaim(
            operation_id=child.id,
            file_asset_id=child.file_asset_id,
            operation_type=ProcessingOperationType.FILE_PURGE.value,
            attempt_count=1,
            lease_generation=1,
            lease_owner="file-purge-worker",
            lease_expires_at=child_expiry,
        )
        await purge_file_asset(child_claim, session_factory, settings)

    original_delete = LocalStorageBackend._delete_sync
    failed_once = False

    def fail_package_delete_once(backend: LocalStorageBackend, key: str) -> None:
        nonlocal failed_once
        if key == package_keys[-1] and not failed_once:
            failed_once = True
            raise RuntimeError("Injected partial project artifact purge failure.")
        original_delete(backend, key)

    monkeypatch.setattr(LocalStorageBackend, "_delete_sync", fail_package_delete_once)
    with pytest.raises(RuntimeError, match="partial project artifact purge"):
        await purge_project(project_claim, session_factory, settings)

    await db_session.refresh(project)
    await db_session.refresh(purge_operation)
    assert project.status == ProjectStatus.DELETING
    assert purge_operation.status != ProcessingOperationStatus.COMPLETED
    assert await storage.exists(package_keys[-1])

    await purge_project(project_claim, session_factory, settings)

    await db_session.refresh(project)
    completed = await db_session.get(ProcessingOperation, purge_operation_id)
    assert project.status == ProjectStatus.DELETED
    assert project.deleted_at is not None
    assert completed is not None
    await db_session.refresh(completed)
    assert completed.status == ProcessingOperationStatus.COMPLETED
    for key in [source_key, *generated_keys]:
        assert not await storage.exists(key)
    remaining_intents = await db_session.scalar(
        select(StorageWriteIntent.id).where(StorageWriteIntent.project_id == project_id)
    )
    assert remaining_intents is None
    remaining_revisions = await db_session.scalar(
        select(GeneratedProjectRevision.id).where(
            GeneratedProjectRevision.parent_project_id == project_id
        )
    )
    assert remaining_revisions is None
    remaining_packages = await db_session.scalar(
        select(OutputPackage.id).where(OutputPackage.parent_project_id == project_id)
    )
    assert remaining_packages is None
    remaining_validation = await db_session.scalar(
        select(GeneratedProjectValidationResult.id).where(
            GeneratedProjectValidationResult.parent_project_id == project_id
        )
    )
    assert remaining_validation is None
