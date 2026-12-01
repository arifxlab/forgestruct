from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    IngestionSourceType,
    IngestionStatus,
    ProjectStatus,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.models.workspace import Workspace
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def workspace() -> Workspace:
    return Workspace(name="Integrity Test Workspace")


@pytest.fixture
def project(workspace: Workspace) -> Project:
    return Project(
        workspace=workspace,
        name="Integrity Test Project",
    )


async def persist(
    session: AsyncSession,
    *objects: object,
) -> None:
    session.add_all(objects)
    await session.flush()


async def create_project_pair(
    session: AsyncSession,
) -> tuple[Project, Project]:
    workspace = Workspace(name="Ownership Test Workspace")
    first_project = Project(
        workspace=workspace,
        name="Project Alpha",
    )
    second_project = Project(
        workspace=workspace,
        name="Project Beta",
    )

    await persist(session, workspace, first_project, second_project)

    return first_project, second_project


def make_batch(project: Project) -> IngestionBatch:
    return IngestionBatch(
        project=project,
        source_type=IngestionSourceType.SINGLE_FILE,
    )


def make_file_asset(
    project: Project,
    *,
    batch: IngestionBatch | None = None,
    registration_operation: FileRegistrationOperation | None = None,
    filename: str = "document.pdf",
    size_bytes: int = 1024,
    sha256: str = "a" * 64,
    storage_key: str | None = None,
) -> FileAsset:
    return FileAsset(
        project=project,
        ingestion_batch=batch,
        registration_operation=registration_operation,
        original_filename=filename,
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=size_bytes,
        sha256=sha256,
        storage_backend="local",
        storage_key=storage_key or f"test/{uuid4()}.pdf",
        status=FileAssetStatus.REGISTERED,
    )


def make_registration_operation(
    project: Project,
    *,
    status: FileRegistrationStatus = FileRegistrationStatus.PENDING,
    ingestion_batch_id: UUID | None = None,
    idempotency_key: str | None = None,
    staging_key: str | None = None,
    storage_key: str | None = None,
    lease_owner: str | None = None,
    lease_expires_at: datetime | None = None,
    next_attempt_at: datetime | None = None,
) -> FileRegistrationOperation:
    unique_id = uuid4()

    return FileRegistrationOperation(
        project=project,
        ingestion_batch_id=ingestion_batch_id,
        status=status,
        idempotency_key=idempotency_key or f"request-{unique_id}",
        request_fingerprint="f" * 64,
        staging_key=staging_key or f"staging/{unique_id}",
        original_filename="document.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=1024,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=storage_key or f"objects/{unique_id}.pdf",
        lease_owner=lease_owner,
        lease_expires_at=lease_expires_at,
        next_attempt_at=next_attempt_at,
    )


@pytest.mark.asyncio
async def test_workspace_and_project_can_be_persisted(
    db_session: AsyncSession,
    project: Project,
) -> None:
    await persist(db_session, project)

    assert project.id is not None
    assert project.workspace.id is not None
    assert project.status == ProjectStatus.ACTIVE


@pytest.mark.asyncio
async def test_file_asset_can_exist_without_ingestion_batch(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Standalone Workspace")
    project = Project(workspace=workspace, name="Standalone Project")
    asset = make_file_asset(project)

    await persist(db_session, asset)

    assert asset.id is not None
    assert asset.ingestion_batch_id is None


@pytest.mark.asyncio
async def test_file_asset_accepts_batch_from_same_project(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Valid Batch Workspace")
    project = Project(workspace=workspace, name="Valid Batch Project")
    batch = make_batch(project)
    asset = make_file_asset(project, batch=batch)

    await persist(db_session, asset)

    assert asset.id is not None
    assert asset.ingestion_batch_id == batch.id


@pytest.mark.asyncio
async def test_file_asset_rejects_batch_from_another_project(
    db_session: AsyncSession,
) -> None:
    first_project, second_project = await create_project_pair(db_session)
    batch = make_batch(first_project)

    await persist(db_session, batch)

    asset = make_file_asset(second_project, batch=batch)

    db_session.add(asset)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_file_asset_rejects_negative_size(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Negative Size Workspace")
    project = Project(workspace=workspace, name="Negative Size Project")
    asset = make_file_asset(project, size_bytes=-1)

    db_session.add(asset)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_file_asset_rejects_invalid_sha256_length(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Invalid Hash Workspace")
    project = Project(workspace=workspace, name="Invalid Hash Project")
    asset = make_file_asset(project, sha256="invalid")

    db_session.add(asset)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_file_asset_rejects_blank_filename(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Blank Filename Workspace")
    project = Project(workspace=workspace, name="Blank Filename Project")
    asset = make_file_asset(project, filename="   ")

    db_session.add(asset)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_file_asset_rejects_duplicate_storage_location(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Storage Workspace")
    project = Project(workspace=workspace, name="Storage Project")

    await persist(db_session, workspace, project)

    first_asset = make_file_asset(
        project,
        storage_key="same/object.pdf",
    )
    db_session.add(first_asset)
    await db_session.flush()

    second_asset = make_file_asset(
        project,
        storage_key="same/object.pdf",
    )
    db_session.add(second_asset)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_project_rejects_archived_status_without_timestamp(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Archive Workspace")
    project = Project(
        workspace=workspace,
        name="Invalid Archive Project",
        status=ProjectStatus.ARCHIVED,
        archived_at=None,
    )

    db_session.add(project)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_project_accepts_archived_status_with_timestamp(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Valid Archive Workspace")
    project = Project(
        workspace=workspace,
        name="Valid Archive Project",
        status=ProjectStatus.ARCHIVED,
        archived_at=datetime.now(UTC),
    )

    await persist(db_session, project)

    assert project.archived_at is not None


@pytest.mark.asyncio
async def test_ingestion_batch_rejects_completed_without_timestamp(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Invalid Completion Workspace")
    project = Project(workspace=workspace, name="Invalid Completion Project")
    batch = IngestionBatch(
        project=project,
        source_type=IngestionSourceType.SINGLE_FILE,
        status=IngestionStatus.COMPLETED,
        completed_at=None,
    )

    db_session.add(batch)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_ingestion_batch_accepts_completed_with_timestamp(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Valid Completion Workspace")
    project = Project(workspace=workspace, name="Valid Completion Project")
    batch = IngestionBatch(
        project=project,
        source_type=IngestionSourceType.SINGLE_FILE,
        status=IngestionStatus.COMPLETED,
        completed_at=datetime.now(UTC),
    )

    await persist(db_session, batch)

    assert batch.completed_at is not None


@pytest.mark.asyncio
async def test_database_rejects_invalid_file_asset_status(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Invalid Enum Workspace")
    project = Project(workspace=workspace, name="Invalid Enum Project")

    await persist(db_session, project)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                """
                INSERT INTO file_assets (
                    id,
                    project_id,
                    original_filename,
                    size_bytes,
                    sha256,
                    storage_backend,
                    storage_key,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (
                    :id,
                    :project_id,
                    'invalid.pdf',
                    100,
                    :sha256,
                    'local',
                    :storage_key,
                    'bogus',
                    NOW(),
                    NOW()
                )
                """
            ),
            {
                "id": uuid4(),
                "project_id": project.id,
                "sha256": "b" * 64,
                "storage_key": f"test/{uuid4()}.pdf",
            },
        )

    await db_session.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        FileRegistrationStatus.PENDING,
        FileRegistrationStatus.PROCESSING,
        FileRegistrationStatus.RETRY_WAIT,
        FileRegistrationStatus.COMPLETED,
        FileRegistrationStatus.FAILED,
        FileRegistrationStatus.NEEDS_ATTENTION,
    ],
)
async def test_registration_operation_accepts_all_valid_states(
    db_session: AsyncSession,
    status: FileRegistrationStatus,
) -> None:
    workspace = Workspace(name=f"State Workspace {status.value}")
    project = Project(workspace=workspace, name=f"State Project {status.value}")

    operation = make_registration_operation(
        project,
        status=status,
        lease_owner="worker-1" if status == FileRegistrationStatus.PROCESSING else None,
        lease_expires_at=(
            datetime.now(UTC) if status == FileRegistrationStatus.PROCESSING else None
        ),
        next_attempt_at=(
            datetime.now(UTC) if status == FileRegistrationStatus.RETRY_WAIT else None
        ),
    )

    await persist(db_session, operation)

    assert operation.id is not None
    assert operation.status == status


@pytest.mark.asyncio
async def test_registration_operation_rejects_invalid_status(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Invalid Registration Status Workspace")
    project = Project(
        workspace=workspace,
        name="Invalid Registration Status Project",
    )

    await persist(db_session, project)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                """
                INSERT INTO file_registration_operations (
                    id,
                    project_id,
                    status,
                    idempotency_key,
                    request_fingerprint,
                    staging_key,
                    original_filename,
                    size_bytes,
                    sha256,
                    storage_backend,
                    storage_key,
                    attempt_count,
                    lease_generation,
                    created_at,
                    updated_at
                )
                VALUES (
                    :id,
                    :project_id,
                    'bogus',
                    :idempotency_key,
                    :fingerprint,
                    :staging_key,
                    'invalid.pdf',
                    100,
                    :sha256,
                    'local',
                    :storage_key,
                    0,
                    0,
                    NOW(),
                    NOW()
                )
                """
            ),
            {
                "id": uuid4(),
                "project_id": project.id,
                "idempotency_key": f"invalid-{uuid4()}",
                "fingerprint": "f" * 64,
                "staging_key": f"staging/{uuid4()}",
                "sha256": "a" * 64,
                "storage_key": f"objects/{uuid4()}",
            },
        )

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_processing_without_lease(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Missing Lease Workspace")
    project = Project(workspace=workspace, name="Missing Lease Project")

    operation = make_registration_operation(
        project,
        status=FileRegistrationStatus.PROCESSING,
    )
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_lease_outside_processing(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Unexpected Lease Workspace")
    project = Project(workspace=workspace, name="Unexpected Lease Project")

    operation = make_registration_operation(
        project,
        status=FileRegistrationStatus.PENDING,
        lease_owner="worker-1",
        lease_expires_at=datetime.now(UTC),
    )
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_retry_wait_without_schedule(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Missing Retry Workspace")
    project = Project(workspace=workspace, name="Missing Retry Project")

    operation = make_registration_operation(
        project,
        status=FileRegistrationStatus.RETRY_WAIT,
    )
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_schedule_outside_retry_wait(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Unexpected Retry Workspace")
    project = Project(workspace=workspace, name="Unexpected Retry Project")

    operation = make_registration_operation(
        project,
        status=FileRegistrationStatus.PENDING,
        next_attempt_at=datetime.now(UTC),
    )
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_negative_attempt_count(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Negative Attempt Workspace")
    project = Project(workspace=workspace, name="Negative Attempt Project")

    operation = make_registration_operation(project)
    operation.attempt_count = -1
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_negative_lease_generation(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Negative Generation Workspace")
    project = Project(workspace=workspace, name="Negative Generation Project")

    operation = make_registration_operation(project)
    operation.lease_generation = -1
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_negative_size(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Negative Operation Size Workspace")
    project = Project(workspace=workspace, name="Negative Operation Size Project")

    operation = make_registration_operation(project)
    operation.size_bytes = -1
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_duplicate_project_idempotency_key(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Idempotency Workspace")
    project = Project(workspace=workspace, name="Idempotency Project")

    first = make_registration_operation(
        project,
        idempotency_key="same-request",
    )
    await persist(db_session, first)

    second = make_registration_operation(
        project,
        idempotency_key="same-request",
    )
    db_session.add(second)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_allows_idempotency_key_across_projects(
    db_session: AsyncSession,
) -> None:
    first_project, second_project = await create_project_pair(db_session)

    first = make_registration_operation(
        first_project,
        idempotency_key="shared-request-key",
    )
    second = make_registration_operation(
        second_project,
        idempotency_key="shared-request-key",
    )

    await persist(db_session, first, second)

    assert first.id is not None
    assert second.id is not None


@pytest.mark.asyncio
async def test_registration_operation_rejects_duplicate_staging_key(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Staging Uniqueness Workspace")
    project = Project(workspace=workspace, name="Staging Uniqueness Project")

    first = make_registration_operation(project, staging_key="same-staging-key")
    await persist(db_session, first)

    second = make_registration_operation(project, staging_key="same-staging-key")
    db_session.add(second)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_duplicate_storage_location(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Operation Storage Workspace")
    project = Project(workspace=workspace, name="Operation Storage Project")

    first = make_registration_operation(
        project,
        storage_key="same/object.pdf",
    )
    await persist(db_session, first)

    second = make_registration_operation(
        project,
        storage_key="same/object.pdf",
    )
    db_session.add(second)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_registration_operation_rejects_batch_from_another_project(
    db_session: AsyncSession,
) -> None:
    first_project, second_project = await create_project_pair(db_session)
    batch = make_batch(first_project)

    await persist(db_session, batch)

    operation = make_registration_operation(
        second_project,
        ingestion_batch_id=batch.id,
    )
    db_session.add(operation)

    with pytest.raises(IntegrityError):
        await db_session.flush()

    await db_session.rollback()


@pytest.mark.asyncio
async def test_file_asset_can_reference_registration_operation(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="Operation Relationship Workspace")
    project = Project(workspace=workspace, name="Operation Relationship Project")
    operation = make_registration_operation(project)
    asset = make_file_asset(
        project,
        registration_operation=operation,
    )

    await persist(db_session, asset)

    assert asset.registration_operation_id == operation.id
    assert operation.file_asset is asset


@pytest.mark.asyncio
async def test_file_asset_rejects_duplicate_registration_operation(
    db_session: AsyncSession,
) -> None:
    workspace = Workspace(name="One Asset Workspace")
    project = Project(workspace=workspace, name="One Asset Project")
    operation = make_registration_operation(project)
    first_asset = make_file_asset(
        project,
        registration_operation=operation,
    )
    await persist(db_session, first_asset)

    # Bypass ORM relationship synchronization so PostgreSQL itself
    # receives a second row referencing the same operation.
    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                """
                INSERT INTO file_assets (
                    id,
                    project_id,
                    registration_operation_id,
                    original_filename,
                    original_extension,
                    declared_media_type,
                    size_bytes,
                    sha256,
                    storage_backend,
                    storage_key,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (
                    :id,
                    :project_id,
                    :operation_id,
                    'second.pdf',
                    '.pdf',
                    'application/pdf',
                    100,
                    :sha256,
                    'local',
                    :storage_key,
                    'registered',
                    NOW(),
                    NOW()
                )
                """
            ),
            {
                "id": uuid4(),
                "project_id": project.id,
                "operation_id": operation.id,
                "sha256": "b" * 64,
                "storage_key": f"objects/{uuid4()}.pdf",
            },
        )

    await db_session.rollback()
