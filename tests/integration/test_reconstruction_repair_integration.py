"""A failed gate may be repaired within fixed limits, and never by weakening a gate."""

from __future__ import annotations

import hashlib
import json
import tarfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID
from zipfile import ZipFile

import backend.app.services.reconstruction_generation_service as generation_service
import backend.app.services.reconstruction_repair as reconstruction_repair
import pytest
from backend.app.ai.contracts import (
    AIRepairEdit,
    AIRepairProposal,
    AIRepairRequest,
    AIRepairResponse,
)
from backend.app.ai.providers.base import AIProviderError
from backend.app.core.config import Settings
from backend.app.models.enums import (
    ProcessingOperationType,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionStage,
)
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    OutputPackage,
    ReconstructionJob,
    ReconstructionRepairAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_completion import (
    complete_reconstruction_validation_operation,
)
from backend.app.services.reconstruction_generation import ReconstructionSourceRejectedError
from backend.app.services.reconstruction_generation_service import (
    generate_reconstruction_project,
    load_generated_project_archive,
)
from backend.app.services.reconstruction_packaging_service import (
    create_reconstruction_output_package,
)
from backend.app.services.reconstruction_validation import ReconstructionValidationUnavailableError
from backend.app.services.reconstruction_workflow import (
    ReconstructionStageTransitionError,
    ReconstructionValidationExecutionError,
    run_generated_project_validation_gates,
)
from backend.app.validation.client import ValidationBrokerClientError
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.integration.test_paused_worker_fencing_integration import (
    Checkpoint,
    SessionFactory,
    admit_job_operation,
    claim,
    expire_lease,
    pause_first_call,
)
from tests.integration.test_project_deletion_integration import make_generation_ready_job
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    reconstruction_session,
)

Gate = Callable[[ValidationProfile, dict[str, str]], list[str]]


class FakeBroker:
    """Stands in for the isolated runner: a gate passes when the test's rule finds nothing."""

    def __init__(self, gate: Gate) -> None:
        self.gate = gate
        self.profiles: list[ValidationProfile] = []

    async def execute(
        self, request: ValidationExecutionRequest, archive_path: Path
    ) -> ValidationExecutionResult:
        with tarfile.open(archive_path) as archive:
            files = {
                member.name.removeprefix("./"): content.read().decode("utf-8", "replace")
                for member in archive.getmembers()
                if (content := archive.extractfile(member)) is not None
            }
        self.profiles.append(request.profile)
        findings = self.gate(request.profile, files)
        return ValidationExecutionResult(
            execution_id=request.execution_id,
            profile=request.profile,
            status=(
                ValidationExecutionStatus.FAILED
                if findings
                else ValidationExecutionStatus.SUCCEEDED
            ),
            exit_code=1 if findings else 0,
            input_sha256=request.input_sha256,
            source_manifest_sha256=request.source_manifest_sha256,
            profile_version="generated-project-profile-v3",
            runtime_version="docker-runtime-test-v1",
            diagnostics=tuple(findings),
            cleanup_succeeded=True,
        )

    async def cancel(self, execution_id: UUID) -> None:
        raise AssertionError("No validation is canceled in these tests.")


def _page_path(files: dict[str, str]) -> str:
    return next(path for path in files if path.startswith("src/pages/"))


def converted_page_fails(profile: ValidationProfile, files: dict[str, str]) -> list[str]:
    page = _page_path(files)
    if profile == ValidationProfile.GENERATED_PROJECT_TYPECHECK and "<h1>" in files[page]:
        return [f"{page}:4:7: Type 'string' is not assignable to type 'number'."]
    return []


class FakeProvider:
    provider_id = "fake"

    def __init__(self, *edits: tuple[str, str], error: AIProviderError | None = None) -> None:
        self.edits = edits
        self.error = error
        self.requests: list[AIRepairRequest] = []

    async def repair(self, request: AIRepairRequest) -> AIRepairResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        path = json.loads(request.context_json)["files"][0]["path"]
        return AIRepairResponse(
            proposal=AIRepairProposal(
                edits=[AIRepairEdit(path=path, find=find, replace=new) for find, new in self.edits],
                explanation="Use a level-two heading.",
            ),
            provider="fake",
            model="fake-model",
        )


class Run:
    """One job with a generated first revision and a claimed validation operation."""

    factory: SessionFactory
    project_id: UUID
    job_id: UUID
    settings: Settings
    operation_id: UUID
    claim: ProcessingClaim

    async def validate(self, gate: Gate, claimed: ProcessingClaim | None = None) -> FakeBroker:
        current = claimed or self.claim
        broker = FakeBroker(gate)
        await run_generated_project_validation_gates(
            self.factory,
            job_id=self.job_id,
            operation_id=current.operation_id,
            lease_generation=current.lease_generation,
            lease_owner=current.lease_owner,
            settings=self.settings,
            client=broker,
        )
        return broker

    async def revisions(self) -> list[GeneratedProjectRevision]:
        async with self.factory() as session:
            return list(
                await session.scalars(
                    select(GeneratedProjectRevision).order_by(
                        GeneratedProjectRevision.revision_number
                    )
                )
            )

    async def repairs(self) -> list[tuple[int, str, str]]:
        async with self.factory() as session:
            rows = await session.scalars(
                select(ReconstructionRepairAttempt).order_by(
                    ReconstructionRepairAttempt.attempt_number
                )
            )
            return [(row.attempt_number, row.status.value, row.reason_code) for row in rows]

    async def job(self) -> ReconstructionJob:
        async with self.factory() as session:
            job = await session.get(ReconstructionJob, self.job_id)
            assert job is not None
            return job

    async def checkpoint(self, stage: ReconstructionStage) -> ReconstructionStageCheckpoint | None:
        async with self.factory() as session:
            return await session.scalar(
                select(ReconstructionStageCheckpoint).where(
                    ReconstructionStageCheckpoint.stage == stage
                )
            )

    async def files(self, revision: GeneratedProjectRevision) -> dict[str, str]:
        _revision, archive = await load_generated_project_archive(
            self.factory, revision.id, settings=self.settings
        )
        with ZipFile(BytesIO(archive)) as opened:
            return {name: opened.read(name).decode() for name in opened.namelist()}


@pytest.fixture
async def run(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
) -> Run:
    project, job, _asset, _storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    state = Run()
    state.factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)
    state.project_id, state.job_id, state.settings = project.id, job.id, settings
    await generate_reconstruction_project(state.factory, job.id, settings=settings)
    state.operation_id = await admit_job_operation(
        state.factory,
        project_id=project.id,
        job_id=job.id,
        operation_type=ProcessingOperationType.RECONSTRUCTION_VALIDATION,
    )
    state.claim = await claim(state.factory, "first-worker", state.operation_id)
    return state


async def allow_ai(
    run: Run, monkeypatch: pytest.MonkeyPatch, provider: FakeProvider, **settings: Any
) -> None:
    run.settings = run.settings.model_copy(update={"ai_provider": "mock", **settings})
    monkeypatch.setattr(reconstruction_repair, "create_ai_provider", lambda _settings: provider)
    async with run.factory() as session, session.begin():
        await session.execute(update(ReconstructionJob).values(ai_repair_enabled=True))


@pytest.mark.asyncio
async def test_a_failing_page_is_framed_revalidated_and_packaged(run: Run) -> None:
    broker = await run.validate(converted_page_fails)

    first, second = await run.revisions()
    assert len(broker.profiles) == 6, "Every gate must run again on the repaired revision."
    assert (second.revision_number, second.supersedes_revision_id) == (2, first.id)
    assert second.repair_attempt_number == 1
    assert second.outcome.value == "partial"
    assert "PAGE_FRAMED_AFTER_FAILED_VALIDATION" in second.limitation_codes
    assert await run.repairs() == [(1, "applied", "failed_pages_framed")]
    repair = await run.checkpoint(ReconstructionStage.REPAIR)
    assert repair is not None and repair.status == ReconstructionCheckpointStatus.SUCCEEDED
    original = await run.files(first)
    repaired = await run.files(second)
    page = _page_path(original)
    assert "<h1>" in original[page], "The first revision must stay as it was."
    assert "SourcePageFrame" in repaired[page]
    assert "public/source/index.html" not in original, "A rebuilt page has no inert copy."
    assert "<h1>" in repaired["public/source/index.html"]

    async with run.factory() as session:
        await complete_reconstruction_validation_operation(session, run.claim)
    package_claim = await claim_any(run)
    package = await create_reconstruction_output_package(
        run.factory, package_claim, settings=run.settings
    )
    assert package.generated_project_revision_id == second.id
    assert package.outcome.value == "partial"


async def claim_any(run: Run) -> ProcessingClaim:
    from backend.app.services.processing_operation_claim import claim_next_processing_operation

    async with run.factory() as session:
        claimed = await claim_next_processing_operation(
            session, worker_id="packaging-worker", lease_seconds=300, settings=run.settings
        )
    assert claimed is not None
    assert claimed.operation_type == ProcessingOperationType.RECONSTRUCTION_PACKAGING.value
    return claimed


def _security(profile: ValidationProfile, files: dict[str, str]) -> list[str]:
    if profile == ValidationProfile.GENERATED_PROJECT_SECURITY:
        return ["Generated project contains secret-like source content."]
    return converted_page_fails(profile, files)


def _configuration(profile: ValidationProfile, files: dict[str, str]) -> list[str]:
    is_build = profile == ValidationProfile.GENERATED_PROJECT_BUILD
    return ["Generated project build failed under the fixed Vite profile."] if is_build else []


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", [_security, _configuration])
async def test_a_security_or_unlocated_failure_is_never_repaired(
    run: Run, monkeypatch: pytest.MonkeyPatch, gate: Gate
) -> None:
    provider = FakeProvider(("<h1>", "<h2>"))
    await allow_ai(run, monkeypatch, provider)

    with pytest.raises(ReconstructionValidationExecutionError):
        await run.validate(gate)

    assert len(await run.revisions()) == 1
    assert await run.repairs() == [(1, "skipped", "no_approved_deterministic_repair")]
    assert (await run.job()).status == ReconstructionJobStatus.FAILED
    assert provider.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error_code", "says"),
    [
        (None, "GENERATED_VALIDATION_BROKER_UNAVAILABLE", "not with your files"),
        ("failed", "GENERATED_VALIDATION_INCOMPLETE", "stopped before it finished"),
    ],
)
async def test_a_service_problem_is_not_reported_as_a_problem_of_the_project(
    run: Run, monkeypatch: pytest.MonkeyPatch, status: str | None, error_code: str, says: str
) -> None:
    execute = FakeBroker.execute

    async def stop(self: FakeBroker, request: Any, archive_path: Path) -> ValidationExecutionResult:
        if status is None:
            raise ValidationBrokerClientError("The validation broker is not reachable.")
        result = await execute(self, request, archive_path)
        return result.model_copy(
            update={"status": ValidationExecutionStatus(status), "exit_code": None}
        )

    monkeypatch.setattr(FakeBroker, "execute", stop)
    with pytest.raises((ValidationBrokerClientError, ReconstructionValidationUnavailableError)):
        await run.validate(lambda _profile, _files: [])

    checkpoint = await run.checkpoint(ReconstructionStage.VALIDATION)
    assert checkpoint is not None
    assert checkpoint.last_error_code == error_code
    assert says in (checkpoint.last_error or "")
    assert await run.repairs() == [], "A repair cannot help when a check did not run."


@pytest.mark.asyncio
async def test_a_project_over_a_limit_fails_once_before_anything_is_stored(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
) -> None:
    _project, job, _asset, _storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    factory = async_sessionmaker(reconstruction_session.bind, expire_on_commit=False)

    with pytest.raises(ReconstructionSourceRejectedError, match="file count limit is 3"):
        await generate_reconstruction_project(
            factory, job.id, settings=settings.model_copy(update={"validation_max_files": 3})
        )

    async with factory() as session:
        checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.stage == ReconstructionStage.GENERATION
            )
        )
        stored = await session.scalars(select(GeneratedProjectRevision))
        failed = await session.get(ReconstructionJob, job.id)
        assert stored.all() == []
    assert checkpoint is not None and failed is not None
    assert checkpoint.last_error_code == "GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED"
    assert "file count limit is 3" in (checkpoint.last_error or "")
    assert failed.status == ReconstructionJobStatus.FAILED


@pytest.mark.asyncio
async def test_repairs_stop_when_they_do_not_help(run: Run) -> None:
    def always_fails(profile: ValidationProfile, files: dict[str, str]) -> list[str]:
        is_typecheck = profile == ValidationProfile.GENERATED_PROJECT_TYPECHECK
        return [f"{_page_path(files)}:1:1: wrong"] if is_typecheck else []

    with pytest.raises(ReconstructionValidationExecutionError):
        await run.validate(always_fails)

    assert len(await run.revisions()) == 2
    assert await run.repairs() == [
        (1, "applied", "failed_pages_framed"),
        (2, "skipped", "no_approved_deterministic_repair"),
    ]
    assert (await run.job()).status == ReconstructionJobStatus.FAILED


@pytest.mark.asyncio
async def test_an_allowed_ai_repair_is_recorded_and_marked_for_review(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider(("<h1>", "<h2>"), ("</h1>", "</h2>"))
    await allow_ai(run, monkeypatch, provider)

    broker = await run.validate(converted_page_fails)

    first, second = await run.revisions()
    assert len(broker.profiles) == 6
    assert await run.repairs() == [(1, "applied", "ai_assisted_repair")]
    assert second.outcome.value == "partial"
    assert "AI_ASSISTED_REPAIR_REQUIRES_REVIEW" in second.limitation_codes
    original, repaired = await run.files(first), await run.files(second)
    page = _page_path(original)
    assert "<h2>" in repaired[page]
    changed = {path for path in original if original[path] != repaired.get(path)}
    assert changed - {"README.md", "forgestruct-manifest.json"} <= {
        page,
        *_manifest_names(original),
    }
    (record,) = second.file_manifest["repairs"]
    assert (record["kind"], record["provider"], record["model"]) == (
        "ai_assisted",
        "fake",
        "fake-model",
    )
    assert record["changed_files"] == [
        {
            "path": page,
            "before_sha256": hashlib.sha256(original[page].encode()).hexdigest(),
            "after_sha256": hashlib.sha256(repaired[page].encode()).hexdigest(),
        }
    ]
    (request,) = provider.requests
    context = json.loads(request.context_json)
    assert [item["path"] for item in context["files"]] == [page]
    assert str(run.job_id) not in request.context_json


def _manifest_names(files: dict[str, str]) -> set[str]:
    return {path for path in files if path.endswith("manifest.json")}


@pytest.mark.asyncio
@pytest.mark.parametrize("disabled_by", ["job", "server", "daily_limit"])
async def test_ai_is_used_only_when_the_job_and_the_server_allow_it(
    run: Run, monkeypatch: pytest.MonkeyPatch, disabled_by: str
) -> None:
    provider = FakeProvider(("<h1>", "<h2>"), ("</h1>", "</h2>"))
    await allow_ai(run, monkeypatch, provider)
    if disabled_by == "job":
        async with run.factory() as session, session.begin():
            await session.execute(update(ReconstructionJob).values(ai_repair_enabled=False))
    elif disabled_by == "server":
        run.settings = run.settings.model_copy(update={"ai_provider": "none"})
    else:
        run.settings = run.settings.model_copy(update={"ai_max_daily_requests_per_project": 0})

    await run.validate(converted_page_fails)

    assert provider.requests == []
    assert (await run.repairs())[-1][1:] == ("applied", "failed_pages_framed")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "reason"),
    [
        (FakeProvider(("<h1>", "<h1 // @ts-ignore\n>")), "ai_repair_unsafe_content"),
        (
            FakeProvider(error=AIProviderError("AI_PROVIDER_TIMEOUT", retryable=True)),
            "ai_provider_timeout",
        ),
    ],
)
async def test_a_rejected_ai_repair_is_recorded_and_falls_back(
    run: Run, monkeypatch: pytest.MonkeyPatch, provider: FakeProvider, reason: str
) -> None:
    provider.requests.clear()
    await allow_ai(run, monkeypatch, provider)

    await run.validate(converted_page_fails)

    assert await run.repairs() == [
        (1, "failed", reason),
        (2, "applied", "failed_pages_framed"),
    ]
    assert len(provider.requests) == 1
    assert len(await run.revisions()) == 2


@pytest.mark.asyncio
async def test_an_ai_repair_that_does_not_help_is_replaced_by_the_frame(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider(("</h1>", " </h1>"))
    await allow_ai(run, monkeypatch, provider)

    await run.validate(converted_page_fails)

    assert [item[1:] for item in await run.repairs()] == [
        ("applied", "ai_assisted_repair"),
        ("applied", "failed_pages_framed"),
    ]
    revisions = await run.revisions()
    assert [item.revision_number for item in revisions] == [1, 2, 3]
    assert "AI_ASSISTED_REPAIR_REQUIRES_REVIEW" not in revisions[-1].limitation_codes


@pytest.mark.asyncio
async def test_a_paused_worker_cannot_publish_a_repair_after_a_takeover(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    paused = Checkpoint()
    pause_first_call(monkeypatch, generation_service, "finalize_generated_project_revision", paused)
    old_worker = asyncio.ensure_future(run.validate(converted_page_fails))
    try:
        await asyncio.wait_for(paused.reached.wait(), timeout=60)
        await expire_lease(run.factory, run.operation_id)
        new_claim = await claim(run.factory, "new-worker", run.operation_id)
        await run.validate(converted_page_fails, new_claim)
        paused.release.set()
        with pytest.raises(ReconstructionStageTransitionError):
            await old_worker
    finally:
        old_worker.cancel()

    revisions = await run.revisions()
    assert [item.revision_number for item in revisions] == [1, 2]
    assert await run.repairs() == [(1, "applied", "failed_pages_framed")]
    await run.files(revisions[-1])


@pytest.mark.asyncio
async def test_recovery_continues_from_the_repaired_revision(run: Run) -> None:
    class Crash(BaseException):
        pass

    def crash_after_repair(profile: ValidationProfile, files: dict[str, str]) -> list[str]:
        if "SourcePageFrame" in files[_page_path(files)]:
            raise Crash
        return converted_page_fails(profile, files)

    with pytest.raises(Crash):
        await run.validate(crash_after_repair)
    await expire_lease(run.factory, run.operation_id)
    new_claim = await claim(run.factory, "new-worker", run.operation_id)
    broker = await run.validate(converted_page_fails, new_claim)

    assert len(broker.profiles) == 3
    assert [item.revision_number for item in await run.revisions()] == [1, 2]
    async with run.factory() as session:
        await complete_reconstruction_validation_operation(session, new_claim)
        assert await session.scalar(select(OutputPackage.id)) is None
