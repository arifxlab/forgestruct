"""An old worker that resumes after a newer lease generation took over must change nothing."""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import backend.app.services.reconstruction_generation_service as generation_service
import backend.app.services.reconstruction_packaging_service as packaging_service
import pytest
from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    ProcessingOperationStatus,
    ProcessingOperationType,
    ReconstructionStage,
    StorageWriteIntentState,
)
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.reconstruction import GeneratedProjectRevision, OutputPackage
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.reconstruction_generation_service import (
    generate_reconstruction_project,
    load_generated_project_archive,
)
from backend.app.services.reconstruction_packaging_service import (
    create_reconstruction_output_package,
    load_output_package_archive,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionStageTransitionError,
    begin_reconstruction_stage,
    finalize_generated_project_validation,
    persist_generated_project_validation_result,
)
from backend.app.validation.contracts import (
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.integration.test_project_deletion_integration import make_generation_ready_job
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    reconstruction_session,
)

SessionFactory = async_sessionmaker[AsyncSession]


class Checkpoint:
    """Holds one call of a patched function until the test lets it continue."""

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.release = asyncio.Event()

    async def wait(self) -> None:
        self.reached.set()
        await asyncio.wait_for(self.release.wait(), timeout=60)


def pause_first_call(
    monkeypatch: pytest.MonkeyPatch, module: Any, name: str, checkpoint: Checkpoint
) -> None:
    original: Callable[..., Awaitable[Any]] = getattr(module, name)
    calls = 0

    async def paused(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            await checkpoint.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(module, name, paused)


async def admit_job_operation(
    factory: SessionFactory,
    *,
    project_id: UUID,
    job_id: UUID,
    operation_type: ProcessingOperationType,
) -> UUID:
    async with factory() as session, session.begin():
        # The earlier stages ran directly, so their admitted operations are still queued.
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.reconstruction_job_id == job_id)
            .values(status=ProcessingOperationStatus.COMPLETED)
        )
        operation = ProcessingOperation(
            project_id=project_id,
            reconstruction_job_id=job_id,
            operation_type=operation_type,
        )
        session.add(operation)
        await session.flush()
        return operation.id


async def claim(factory: SessionFactory, worker_id: str, operation_id: UUID) -> ProcessingClaim:
    async with factory() as session:
        claimed = await claim_next_processing_operation(
            session, worker_id=worker_id, lease_seconds=300, settings=get_settings()
        )
    assert claimed is not None
    assert claimed.operation_id == operation_id
    return claimed


async def expire_lease(factory: SessionFactory, operation_id: UUID) -> None:
    async with factory() as session, session.begin():
        await session.execute(
            update(ProcessingOperation)
            .where(ProcessingOperation.id == operation_id)
            .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )


async def run_old_worker_inside_new_attempt(
    monkeypatch: pytest.MonkeyPatch,
    factory: SessionFactory,
    operation_id: UUID,
    module: Any,
    finalize_name: str,
    run: Callable[[ProcessingClaim], Awaitable[Any]],
) -> Any:
    """Resume a paused old worker after the new one stored its objects but before it finalized."""

    old_paused = Checkpoint()
    new_stored = Checkpoint()
    pause_first_call(monkeypatch, module, "_cleanup_old_unpublished_intents", old_paused)
    pause_first_call(monkeypatch, module, finalize_name, new_stored)

    old_claim = await claim(factory, "old-worker", operation_id)
    old_worker = asyncio.ensure_future(run(old_claim))
    try:
        await asyncio.wait_for(old_paused.reached.wait(), timeout=60)
        await expire_lease(factory, operation_id)
        new_claim = await claim(factory, "new-worker", operation_id)
        assert new_claim.lease_generation > old_claim.lease_generation
        new_worker = asyncio.ensure_future(run(new_claim))
        try:
            await asyncio.wait_for(new_stored.reached.wait(), timeout=60)

            old_paused.release.set()
            with pytest.raises(ReconstructionStageTransitionError):
                await old_worker

            new_stored.release.set()
            return await new_worker
        finally:
            new_worker.cancel()
    finally:
        old_worker.cancel()


async def make_generated_revision(
    factory: SessionFactory, job_id: UUID, settings: Settings
) -> GeneratedProjectRevision:
    return await generate_reconstruction_project(factory, job_id, settings=settings)


@pytest.mark.asyncio
async def test_paused_generation_worker_cannot_delete_the_newer_attempts_objects(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, job, _asset, _storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    operation_id = await admit_job_operation(
        factory,
        project_id=project.id,
        job_id=job.id,
        operation_type=ProcessingOperationType.RECONSTRUCTION_GENERATION,
    )

    revision = await run_old_worker_inside_new_attempt(
        monkeypatch,
        factory,
        operation_id,
        generation_service,
        "finalize_generated_project_revision",
        lambda claimed: generate_reconstruction_project(
            factory, job.id, settings=settings, processing_claim=claimed
        ),
    )

    stored, _archive = await load_generated_project_archive(factory, revision.id, settings=settings)
    assert stored.generation_attempt_number == 2
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(GeneratedProjectRevision)) == 1


@pytest.mark.asyncio
async def test_paused_packaging_worker_cannot_delete_the_newer_attempts_package(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, job, _asset, _storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    revision = await make_generated_revision(factory, job.id, settings)
    async with factory() as session:
        validation = await begin_reconstruction_stage(
            session,
            job_id=job.id,
            stage=ReconstructionStage.VALIDATION,
            generated_gates=True,
        )
        for profile in (
            ValidationProfile.GENERATED_PROJECT_SECURITY,
            ValidationProfile.GENERATED_PROJECT_TYPECHECK,
            ValidationProfile.GENERATED_PROJECT_BUILD,
        ):
            await persist_generated_project_validation_result(
                session,
                job_id=job.id,
                attempt_number=validation.attempt_count,
                result=ValidationExecutionResult(
                    execution_id=uuid4(),
                    profile=profile,
                    status=ValidationExecutionStatus.SUCCEEDED,
                    exit_code=0,
                    input_sha256=hashlib.sha256(profile.value.encode()).hexdigest(),
                    source_manifest_sha256=revision.source_manifest_sha256,
                    profile_version="generated-project-profile-v1",
                    runtime_version="docker-runtime-test-v1",
                    diagnostics=(),
                    cleanup_succeeded=True,
                ),
            )
        assert await finalize_generated_project_validation(
            session, job_id=job.id, attempt_number=validation.attempt_count
        )
    operation_id = await admit_job_operation(
        factory,
        project_id=project.id,
        job_id=job.id,
        operation_type=ProcessingOperationType.RECONSTRUCTION_PACKAGING,
    )

    package = await run_old_worker_inside_new_attempt(
        monkeypatch,
        factory,
        operation_id,
        packaging_service,
        "finalize_output_package",
        lambda claimed: create_reconstruction_output_package(factory, claimed, settings=settings),
    )

    _package, archive = await load_output_package_archive(factory, package.id, settings=settings)
    assert hashlib.sha256(archive).hexdigest() == package.package_sha256
    async with factory() as session:
        assert await session.scalar(select(func.count()).select_from(OutputPackage)) == 1


@pytest.mark.asyncio
async def test_new_generation_attempt_still_removes_an_abandoned_attempts_objects(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, job, _asset, _storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    operation_id = await admit_job_operation(
        factory,
        project_id=project.id,
        job_id=job.id,
        operation_type=ProcessingOperationType.RECONSTRUCTION_GENERATION,
    )
    old_stored = Checkpoint()
    pause_first_call(
        monkeypatch, generation_service, "finalize_generated_project_revision", old_stored
    )

    old_claim = await claim(factory, "old-worker", operation_id)
    old_worker = asyncio.ensure_future(
        generate_reconstruction_project(
            factory, job.id, settings=settings, processing_claim=old_claim
        )
    )
    try:
        await asyncio.wait_for(old_stored.reached.wait(), timeout=60)
        async with factory() as session:
            abandoned = list(
                await session.scalars(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.reconstruction_job_id == job.id
                    )
                )
            )
        assert len(abandoned) == 2
        await expire_lease(factory, operation_id)
        new_claim = await claim(factory, "new-worker", operation_id)
        revision = await generate_reconstruction_project(
            factory, job.id, settings=settings, processing_claim=new_claim
        )

        # The old worker finishes its work only now, after the newer attempt succeeded.
        old_stored.release.set()
        with pytest.raises(ReconstructionStageTransitionError):
            await old_worker
    finally:
        old_worker.cancel()

    await load_generated_project_archive(factory, revision.id, settings=settings)
    async with factory() as session:
        for intent in abandoned:
            stored = await session.get(StorageWriteIntent, intent.id)
            assert stored is not None
            assert stored.state == StorageWriteIntentState.PURGED
            assert not (Path(settings.storage_local_path) / intent.object_key).exists()
        revisions = list(await session.scalars(select(GeneratedProjectRevision)))
        assert [item.id for item in revisions] == [revision.id]
        operation = await session.get(ProcessingOperation, operation_id)
        assert operation is not None
        assert operation.status == ProcessingOperationStatus.PROCESSING
        assert operation.lease_owner == "new-worker"
