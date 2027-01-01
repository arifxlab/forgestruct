"""People can cancel, retry and inspect a reconstruction run through the API."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

import pytest
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ReconstructionMode,
    ReconstructionRepairStatus,
    SecurityAuditAction,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.reconstruction import (
    GeneratedProjectValidationResult,
    ReconstructionJob,
    ReconstructionRepairAttempt,
)
from backend.app.models.security_audit_event import SecurityAuditEvent
from backend.app.models.user import User
from backend.app.models.workspace_membership import WorkspaceMembership
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.integration.test_project_deletion_integration import make_generation_ready_job
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    make_job,
    reconstruction_session,
)


class Api:
    """One owner with one queued run, and a client that acts as `user`."""

    client: AsyncClient
    session: AsyncSession
    user: User
    session_url: str
    job: ReconstructionJob
    asset: FileAsset

    @property
    def job_url(self) -> str:
        return f"{self.session_url}/jobs/{self.job.id}"

    def request(self, **changes: object) -> dict[str, object]:
        return {
            "strategy": "faithful",
            "reconstruction_mode": "reconstruction",
            "sources": [
                {"file_asset_id": str(self.asset.id), "source_path": "index.html", "role": "page"}
            ],
            **changes,
        }


@pytest.fixture
async def api(reconstruction_session: AsyncSession) -> AsyncGenerator[Api, None]:  # noqa: F811
    state = Api()
    state.session = reconstruction_session
    state.job, parent, state.asset = await make_job(reconstruction_session)
    owner = await reconstruction_session.get(User, parent.created_by_user_id)
    assert owner is not None
    state.user = owner
    state.session_url = f"/projects/{parent.project_id}/reconstruction-projects/{parent.id}"
    await reconstruction_session.commit()

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        factory = async_sessionmaker(
            bind=reconstruction_session.bind, expire_on_commit=False, autoflush=False
        )
        async with factory() as request_session:
            yield request_session

    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_auth_db_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: state.user
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            state.client = client
            yield state
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.asyncio
async def test_a_writer_cancels_a_run_once_and_its_queued_work_stops(api: Api) -> None:
    canceled = await api.client.post(f"{api.job_url}/cancel")

    assert canceled.status_code == 200, canceled.text
    assert (canceled.json()["status"], canceled.json()["outcome"]) == ("canceled", "canceled")
    operation = await api.session.scalar(
        select(ProcessingOperation).where(ProcessingOperation.reconstruction_job_id == api.job.id)
    )
    assert operation is not None
    assert operation.status not in {
        ProcessingOperationStatus.PENDING,
        ProcessingOperationStatus.PROCESSING,
        ProcessingOperationStatus.RETRY_WAIT,
    }
    assert (await api.client.post(f"{api.job_url}/cancel")).status_code == 409


@pytest.mark.asyncio
async def test_a_retry_is_a_new_run_with_the_same_inputs(api: Api) -> None:
    assert (await api.client.post(f"{api.job_url}/retry")).status_code == 409, "still queued"
    await api.client.post(f"{api.job_url}/cancel")

    retried = await api.client.post(f"{api.job_url}/retry")

    assert retried.status_code == 201, retried.text
    before = (await api.client.get(api.job_url)).json()
    after = retried.json()
    assert after["id"] != before["id"]
    assert (after["status"], before["status"]) == ("queued", "canceled")
    same = ("manifest_sha256", "strategy", "reconstruction_mode", "sources", "ai_repair_enabled")
    assert [after[name] for name in same] == [before[name] for name in same]


@pytest.mark.asyncio
async def test_a_retry_needs_the_original_source_files(api: Api) -> None:
    await api.client.post(f"{api.job_url}/cancel")
    api.asset.status = FileAssetStatus.FAILED
    await api.session.commit()

    assert (await api.client.post(f"{api.job_url}/retry")).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["cancel", "retry"])
async def test_only_a_writer_of_the_project_controls_a_run(api: Api, action: str) -> None:
    other_session = api.session_url.rsplit("/", 1)[0] + f"/{uuid4()}"
    wrong_parent = await api.client.post(f"{other_session}/jobs/{api.job.id}/{action}")
    assert wrong_parent.status_code == 404

    membership = await api.session.scalar(
        select(WorkspaceMembership).where(WorkspaceMembership.user_id == api.user.id)
    )
    assert membership is not None
    membership.role = WorkspaceRole.VIEWER
    await api.session.commit()
    assert (await api.client.post(f"{api.job_url}/{action}")).status_code == 403

    outsider = User(email=f"outsider-{uuid4()}@example.com", password_hash="test-hash")
    api.session.add(outsider)
    await api.session.commit()
    api.user = outsider
    assert (await api.client.post(f"{api.job_url}/{action}")).status_code == 404
    job = await api.session.get(ReconstructionJob, api.job.id, populate_existing=True)
    assert job is not None and job.status.value == "queued"


async def _consent_events(api: Api) -> list[UUID | None]:
    return list(
        await api.session.scalars(
            select(SecurityAuditEvent.actor_user_id).where(
                SecurityAuditEvent.action == SecurityAuditAction.RECONSTRUCTION_AI_REPAIR_ALLOWED
            )
        )
    )


@pytest.mark.asyncio
async def test_ai_repair_is_off_unless_a_person_allows_it_and_that_choice_is_audited(
    api: Api,
) -> None:
    default = await api.client.post(f"{api.session_url}/jobs", json=api.request())
    assert default.status_code == 201, default.text
    assert default.json()["ai_repair_enabled"] is False
    assert await _consent_events(api) == []

    allowed = await api.client.post(
        f"{api.session_url}/jobs", json=api.request(ai_repair_enabled=True)
    )
    assert allowed.json()["ai_repair_enabled"] is True
    assert await _consent_events(api) == [api.user.id]

    job_url = f"{api.session_url}/jobs/{allowed.json()['id']}"
    await api.client.post(f"{job_url}/cancel")
    assert (await api.client.post(f"{job_url}/retry")).json()["ai_repair_enabled"] is True
    assert await _consent_events(api) == [api.user.id, api.user.id]


@pytest.mark.asyncio
async def test_an_analysis_only_run_cannot_allow_ai_repair(api: Api) -> None:
    response = await api.client.post(
        f"{api.session_url}/jobs",
        json=api.request(
            reconstruction_mode=ReconstructionMode.ANALYSIS_ONLY.value, ai_repair_enabled=True
        ),
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_validation_results_and_repairs_can_be_read(
    api: Api,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    from backend.app.services.reconstruction_generation_service import (
        generate_reconstruction_project,
    )

    project, job, _asset, _storage, settings = await make_generation_ready_job(
        api.session, tmp_path_factory.mktemp("storage")
    )
    job_id, project_id, parent_id = job.id, project.id, job.reconstruction_project_id
    factory = async_sessionmaker(api.session.bind, expire_on_commit=False)
    revision = await generate_reconstruction_project(factory, job_id, settings=settings)
    api.session.add(
        GeneratedProjectValidationResult(
            parent_project_id=project_id,
            reconstruction_job_id=job_id,
            generated_project_revision_id=revision.id,
            validation_attempt_number=1,
            execution_id=uuid4(),
            profile="generated_project_typecheck",
            profile_version="generated-project-profile-v2",
            runtime_version="docker-runtime-test-v1",
            source_manifest_sha256=revision.source_manifest_sha256,
            archive_sha256=revision.archive_sha256,
            input_sha256="b" * 64,
            status="failed",
            exit_code=1,
            cleanup_succeeded=True,
            diagnostics=["src/pages/home.tsx:4:7: A type error."],
        )
    )
    api.session.add(
        ReconstructionRepairAttempt(
            parent_project_id=project_id,
            reconstruction_job_id=job_id,
            attempt_number=1,
            source_revision_id=revision.id,
            resulting_revision_id=None,
            status=ReconstructionRepairStatus.FAILED,
            reason_code="ai_repair_unsafe_content",
            triggering_findings=["src/pages/home.tsx:4:7: A type error."],
        )
    )
    await api.session.commit()
    url = f"/projects/{project_id}/reconstruction-projects/{parent_id}/jobs/{job_id}"

    assert (await api.client.get(f"{url}/validation-results")).status_code == 404, "not a member"
    owner = await api.session.scalar(
        select(User)
        .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
        .where(WorkspaceMembership.workspace_id == project.workspace_id)
    )
    assert owner is not None
    api.user = owner

    [result] = (await api.client.get(f"{url}/validation-results")).json()
    assert result["generated_project_revision_id"] == str(revision.id)
    assert (result["status"], result["diagnostics"]) == (
        "failed",
        ["src/pages/home.tsx:4:7: A type error."],
    )
    [repair] = (await api.client.get(f"{url}/repair-attempts")).json()
    assert (repair["status"], repair["reason_code"]) == ("failed", "ai_repair_unsafe_content")
    wrong = f"{url.rsplit('/', 1)[0]}/{uuid4()}/repair-attempts"
    assert (await api.client.get(wrong)).status_code == 404
