"""An old worker that resumes after a newer lease generation took over must change nothing."""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import backend.app.services.processing_operation_executor as processing_operation_executor
import backend.app.services.reconstruction_generation_service as generation_service
import backend.app.services.reconstruction_packaging_service as packaging_service
import backend.app.services.reconstruction_validation as reconstruction_validation
import pytest
from backend.app.core.config import Settings, get_settings
from backend.app.filesystem_gates import hold_filesystem_gate
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ReconstructionStage,
    StorageWriteIntentState,
    WorkerState,
    WorkerType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_worker import WorkerProcess
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    OutputPackage,
    ReconstructionJob,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.operation_backlog_metrics import measure_operation_backlog
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.processing_operations_admin import (
    OperationNotEligibleError,
    recover_processing_operation,
)
from backend.app.services.reconstruction_generation_service import (
    generate_reconstruction_project,
    load_generated_project_archive,
)
from backend.app.services.reconstruction_inventory import ReconstructionInventoryError
from backend.app.services.reconstruction_packaging import ReconstructionPackagingError
from backend.app.services.reconstruction_packaging_service import (
    create_reconstruction_output_package,
    load_output_package_archive,
)
from backend.app.services.reconstruction_validation import ReconstructionValidationInputError
from backend.app.services.reconstruction_workflow import (
    ReconstructionStageTransitionError,
    begin_reconstruction_stage,
    finalize_generated_project_validation,
    persist_generated_project_validation_result,
    run_generated_project_validation_gates,
)
from backend.app.services.xlsx_csv_transformation_admission import (
    admit_registered_transformation,
)
from backend.app.storage.local import LocalStorageBackend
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


async def pass_generated_validation(
    factory: SessionFactory, job_id: UUID, settings: Settings
) -> None:
    """Bring a generation-ready job to the point where its package can be built."""

    revision = await make_generated_revision(factory, job_id, settings)
    async with factory() as session:
        validation = await begin_reconstruction_stage(
            session,
            job_id=job_id,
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
                job_id=job_id,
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
            session, job_id=job_id, attempt_number=validation.attempt_count
        )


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
    await pass_generated_validation(factory, job.id, settings)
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


async def workflow_state(factory: SessionFactory, job_id: UUID, operation_id: UUID) -> Any:
    """Everything that says who owns the job's work and what has been published."""

    async with factory() as session:
        job = await session.get(ReconstructionJob, job_id)
        operation = await session.get(ProcessingOperation, operation_id)
        assert job is not None and operation is not None
        checkpoints = await session.scalars(
            select(ReconstructionStageCheckpoint)
            .where(ReconstructionStageCheckpoint.reconstruction_job_id == job_id)
            .order_by(ReconstructionStageCheckpoint.id)
        )
        intents = await session.scalars(
            select(StorageWriteIntent)
            .where(StorageWriteIntent.reconstruction_job_id == job_id)
            .order_by(StorageWriteIntent.id)
        )
        return {
            "job": (job.status, job.current_stage, job.outcome),
            "operation": (
                operation.status,
                operation.lease_generation,
                operation.lease_owner,
                operation.lease_expires_at,
                operation.attempt_count,
                operation.last_error_code,
            ),
            "checkpoints": [
                (item.stage, item.status, item.attempt_count, item.last_error_code)
                for item in checkpoints
            ],
            "failures": await session.scalar(
                select(func.count())
                .select_from(ReconstructionStageAttempt)
                .where(ReconstructionStageAttempt.reconstruction_job_id == job_id)
            ),
            "intents": {item.object_key: item.state for item in intents},
            "revisions": list(await session.scalars(select(GeneratedProjectRevision.id))),
            "packages": list(await session.scalars(select(OutputPackage.id))),
        }


async def make_stage_ready(
    session: AsyncSession, tmp_path: Path, stage: ReconstructionStage
) -> tuple[SessionFactory, UUID, UUID, Settings, Callable[[ProcessingClaim], Awaitable[Any]]]:
    project, job, _asset, _storage, settings = await make_generation_ready_job(session, tmp_path)
    factory = async_sessionmaker(session.bind, expire_on_commit=False)
    job_id = job.id

    async def generate(claimed: ProcessingClaim) -> Any:
        return await generate_reconstruction_project(
            factory, job_id, settings=settings, processing_claim=claimed
        )

    async def validate(claimed: ProcessingClaim) -> Any:
        return await run_generated_project_validation_gates(
            factory,
            job_id=job_id,
            operation_id=claimed.operation_id,
            lease_generation=claimed.lease_generation,
            lease_owner=claimed.lease_owner,
            settings=settings,
        )

    async def package(claimed: ProcessingClaim) -> Any:
        return await create_reconstruction_output_package(factory, claimed, settings=settings)

    if stage == ReconstructionStage.VALIDATION:
        await make_generated_revision(factory, job_id, settings)
    elif stage == ReconstructionStage.PACKAGING:
        await pass_generated_validation(factory, job_id, settings)
    operation_type, run = {
        ReconstructionStage.GENERATION: (
            ProcessingOperationType.RECONSTRUCTION_GENERATION,
            generate,
        ),
        ReconstructionStage.VALIDATION: (
            ProcessingOperationType.RECONSTRUCTION_VALIDATION,
            validate,
        ),
        ReconstructionStage.PACKAGING: (ProcessingOperationType.RECONSTRUCTION_PACKAGING, package),
    }[stage]
    operation_id = await admit_job_operation(
        factory, project_id=project.id, job_id=job_id, operation_type=operation_type
    )
    return factory, job_id, operation_id, settings, run


@pytest.mark.asyncio
@pytest.mark.parametrize("gate_held", [False, True], ids=["late-delete", "gate-held"])
@pytest.mark.parametrize("stage", [ReconstructionStage.GENERATION, ReconstructionStage.PACKAGING])
async def test_takeover_between_the_ownership_check_and_the_delete_is_harmless(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: ReconstructionStage,
    gate_held: bool,
) -> None:
    """The check commits before the delete, so its database locks cannot protect the delete.

    What protects the newer attempt is that every attempt stores under its own keys: the late
    delete can reach only an object that was already obsolete when the check passed. The
    "late-delete" case leaves out even the storage gate, as if the delete reached the storage
    long after the newer attempt had published.
    """

    factory, job_id, operation_id, settings, run = await make_stage_ready(
        reconstruction_session, tmp_path, stage
    )
    generating = stage == ReconstructionStage.GENERATION
    module: Any = generation_service if generating else packaging_service
    before_attempts = await workflow_state(factory, job_id, operation_id)

    # The first attempt stores its objects and dies, which leaves something to clean up.
    crashed_paused = Checkpoint()
    pause_first_call(
        monkeypatch,
        module,
        "finalize_generated_project_revision" if generating else "finalize_output_package",
        crashed_paused,
    )
    crashed = asyncio.ensure_future(run(await claim(factory, "crashed-worker", operation_id)))
    await asyncio.wait_for(crashed_paused.reached.wait(), timeout=60)
    crashed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await crashed
    await expire_lease(factory, operation_id)
    abandoned = set((await workflow_state(factory, job_id, operation_id))["intents"]) - set(
        before_attempts["intents"]
    )
    assert abandoned

    in_window = Checkpoint()
    deleted_late: list[str] = []
    original_delete = LocalStorageBackend.delete_with_intent

    async def delete_with_pause(
        self: LocalStorageBackend,
        storage_key: str,
        *,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        if deleted_late or storage_key not in abandoned:
            return await original_delete(
                self, storage_key, before_delete=before_delete, after_delete=after_delete
            )
        deleted_late.append(storage_key)
        gate = hold_filesystem_gate(self.gate_for_key(storage_key)) if gate_held else nullcontext()
        async with gate:
            assert await before_delete()
            await in_window.wait()
            await self.delete(storage_key) if not gate_held else self._delete_sync(storage_key)
            await after_delete()
        return True

    monkeypatch.setattr(LocalStorageBackend, "delete_with_intent", delete_with_pause)
    old_worker = asyncio.ensure_future(run(await claim(factory, "old-worker", operation_id)))
    new_worker: asyncio.Future[Any] | None = None
    try:
        await asyncio.wait_for(in_window.reached.wait(), timeout=60)
        await expire_lease(factory, operation_id)
        new_claim = await claim(factory, "new-worker", operation_id)

        if gate_held:
            # The newer attempt cleans the same object, so it waits for the old worker's gate.
            taken_over = Checkpoint()
            taken_over.release.set()
            pause_first_call(monkeypatch, module, "_cleanup_old_unpublished_intents", taken_over)
            new_worker = asyncio.ensure_future(run(new_claim))
            await asyncio.wait_for(taken_over.reached.wait(), timeout=60)
            in_window.release.set()
            with pytest.raises(ReconstructionStageTransitionError):
                await old_worker
            published = await new_worker
        else:
            published = await run(new_claim)
            before = await workflow_state(factory, job_id, operation_id)
            in_window.release.set()
            with pytest.raises(ReconstructionStageTransitionError):
                await old_worker
            assert await workflow_state(factory, job_id, operation_id) == before
    finally:
        old_worker.cancel()
        if new_worker is not None:
            new_worker.cancel()

    after = await workflow_state(factory, job_id, operation_id)
    root = Path(settings.storage_local_path)
    assert {after["intents"][key] for key in abandoned} == {StorageWriteIntentState.PURGED}
    assert not any((root / key).exists() for key in abandoned)
    newer = set(after["intents"]) - set(before_attempts["intents"]) - abandoned
    assert {after["intents"][key] for key in newer} == {StorageWriteIntentState.PUBLISHED}
    if generating:
        assert after["revisions"] == [published.id]
        await load_generated_project_archive(factory, published.id, settings=settings)
    else:
        assert after["packages"] == [published.id]
        await load_output_package_archive(factory, published.id, settings=settings)
    assert after["operation"][:3] == (
        ProcessingOperationStatus.PROCESSING,
        new_claim.lease_generation,
        "new-worker",
    )
    assert after["failures"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stage",
    [
        ReconstructionStage.GENERATION,
        ReconstructionStage.VALIDATION,
        ReconstructionStage.PACKAGING,
    ],
)
async def test_old_worker_failure_cannot_fail_the_job_that_a_newer_worker_claimed(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: ReconstructionStage,
) -> None:
    """The newer worker owns the operation from its claim, before it first touches the stage."""

    factory, job_id, operation_id, _settings, run = await make_stage_ready(
        reconstruction_session, tmp_path, stage
    )
    module, name, error = {
        ReconstructionStage.GENERATION: (
            generation_service,
            "coordinate_reconstruction_inventory",
            ReconstructionInventoryError("The source could not be read."),
        ),
        ReconstructionStage.VALIDATION: (
            reconstruction_validation,
            "execute_generated_project_validation",
            ReconstructionValidationInputError("The input is invalid."),
        ),
        ReconstructionStage.PACKAGING: (
            packaging_service,
            "load_generated_project_archive",
            ReconstructionPackagingError("The input is invalid."),
        ),
    }[stage]
    paused = Checkpoint()
    original = getattr(module, name)

    async def fail_after_pause(*_args: Any, **_kwargs: Any) -> Any:
        monkeypatch.setattr(module, name, original)
        await paused.wait()
        raise error

    monkeypatch.setattr(module, name, fail_after_pause)
    old_worker = asyncio.ensure_future(run(await claim(factory, "old-worker", operation_id)))
    try:
        await asyncio.wait_for(paused.reached.wait(), timeout=60)
        await expire_lease(factory, operation_id)
        new_claim = await claim(factory, "new-worker", operation_id)
        before = await workflow_state(factory, job_id, operation_id)
        paused.release.set()
        with pytest.raises(type(error)):
            await old_worker
        assert await workflow_state(factory, job_id, operation_id) == before
    finally:
        old_worker.cancel()

    if stage != ReconstructionStage.VALIDATION:  # That stage would need the Docker broker.
        assert await run(new_claim) is not None


@pytest.mark.asyncio
async def test_takeover_between_the_two_failure_records_keeps_the_job_running(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failing the stage and failing the job are separate transactions, each with its own check."""

    factory, job_id, operation_id, _settings, run = await make_stage_ready(
        reconstruction_session, tmp_path, ReconstructionStage.GENERATION
    )
    original = generation_service.coordinate_reconstruction_inventory

    async def fail_once(*_args: Any, **_kwargs: Any) -> Any:
        monkeypatch.setattr(generation_service, "coordinate_reconstruction_inventory", original)
        raise ReconstructionInventoryError("The source could not be read.")

    monkeypatch.setattr(generation_service, "coordinate_reconstruction_inventory", fail_once)
    paused = Checkpoint()
    pause_first_call(monkeypatch, generation_service, "fail_reconstruction_job_after_stage", paused)
    old_worker = asyncio.ensure_future(run(await claim(factory, "old-worker", operation_id)))
    try:
        await asyncio.wait_for(paused.reached.wait(), timeout=60)
        await expire_lease(factory, operation_id)
        new_claim = await claim(factory, "new-worker", operation_id)
        before = await workflow_state(factory, job_id, operation_id)
        paused.release.set()
        with pytest.raises(ReconstructionInventoryError):
            await old_worker
        assert await workflow_state(factory, job_id, operation_id) == before
    finally:
        old_worker.cancel()
    assert (await run(new_claim)).generation_attempt_number == 2


async def admit_csv_transformation(
    factory: SessionFactory, storage: LocalStorageBackend, tmp_path: Path
) -> tuple[UUID, UUID]:
    content = b"name,value\nalpha,1\n"
    source = tmp_path / "source.csv"
    source.write_bytes(content)
    key = str(uuid4())
    await storage.store(source, key)
    async with factory() as session:
        asset = FileAsset(
            project=Project(workspace=Workspace(name="Fencing"), name="Fencing"),
            original_filename="source.csv",
            original_extension=".csv",
            declared_media_type="text/csv",
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            storage_backend="local",
            storage_key=key,
            status=FileAssetStatus.AVAILABLE,
        )
        session.add(asset)
        await session.commit()
        transformation = await admit_registered_transformation(
            session,
            source_file_asset_id=asset.id,
            transformation_identifier="csv-to-xlsx",
            idempotency_key="paused-worker",
            options={"encoding": "utf-8-sig", "delimiter": ","},
        )
        ids = transformation.id, transformation.processing_operation_id
        await session.commit()
        return ids


@pytest.mark.asyncio
async def test_paused_transformation_worker_cannot_publish_after_the_newer_one_succeeded(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "processing_worker_lease_seconds": 3600,
            "processing_worker_lease_renewal_seconds": 1800,
        }
    )
    storage = LocalStorageBackend(Path(settings.storage_local_path))
    transformation_id, operation_id = await admit_csv_transformation(factory, storage, tmp_path)
    old_paused = Checkpoint()
    pause_first_call(
        monkeypatch, processing_operation_executor, "complete_xlsx_csv_transformation", old_paused
    )

    old_worker = asyncio.ensure_future(
        ProcessingOperationWorker(factory, settings, worker_id="old-worker").run_once()
    )
    try:
        await asyncio.wait_for(old_paused.reached.wait(), timeout=60)
        await expire_lease(factory, operation_id)
        new_result = await ProcessingOperationWorker(
            factory, settings, worker_id="new-worker"
        ).run_once()
        assert new_result is not None
        assert new_result.outcome == ProcessingExecutionOutcome.COMPLETED

        async def published() -> tuple[Any, ...]:
            async with factory() as session:
                transformation = await session.get(XlsxCsvTransformation, transformation_id)
                assert transformation is not None
                output = await session.get(FileAsset, transformation.output_file_asset_id)
                assert output is not None and output.storage_key is not None
                operation = await session.get(ProcessingOperation, operation_id)
                assert operation is not None
                return (
                    output.id,
                    output.sha256,
                    hashlib.sha256(
                        (Path(settings.storage_local_path) / output.storage_key).read_bytes()
                    ).hexdigest(),
                    operation.status,
                    operation.lease_generation,
                    await session.scalar(select(func.count()).select_from(FileAsset)),
                    await session.scalar(select(func.count()).select_from(StorageWriteIntent)),
                )

        before = await published()
        assert before[1] == before[2]
        assert before[3] == ProcessingOperationStatus.COMPLETED

        old_paused.release.set()
        old_result = await old_worker
        assert old_result is not None
        assert old_result.outcome == ProcessingExecutionOutcome.LEASE_LOST
        assert await published() == before
    finally:
        old_worker.cancel()


@pytest.mark.asyncio
async def test_stale_heartbeat_alone_never_releases_an_operation(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
) -> None:
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    storage = LocalStorageBackend(tmp_path / "storage")
    _transformation_id, operation_id = await admit_csv_transformation(factory, storage, tmp_path)
    held = await claim(factory, "silent-worker", operation_id)
    async with factory() as session, session.begin():
        long_ago = func.clock_timestamp() - timedelta(days=1)
        session.add(
            WorkerProcess(
                worker_id="silent-worker",
                worker_type=WorkerType.PROCESSING.value,
                state=WorkerState.READY.value,
                started_at=long_ago,
                heartbeat_at=long_ago,
            )
        )

    async with factory() as session:
        assert (
            await claim_next_processing_operation(
                session, worker_id="other-worker", lease_seconds=300, settings=get_settings()
            )
            is None
        )
    async with factory() as session:
        with pytest.raises(OperationNotEligibleError):
            await recover_processing_operation(
                session, operation_id, actor_user_id=uuid4(), reason="checked by an operator"
            )
    async with factory() as session:
        backlog = await measure_operation_backlog(
            session, WorkerType.PROCESSING, max_attempts=8, stale_after_seconds=45
        )
    assert backlog.attempts_without_live_worker_count == 1

    # Once the lease itself expires, the next worker takes over with a new generation.
    await expire_lease(factory, operation_id)
    taken_over = await claim(factory, "other-worker", operation_id)
    assert taken_over.lease_generation > held.lease_generation
