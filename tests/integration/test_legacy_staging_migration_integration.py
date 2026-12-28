"""Registrations older than durable storage intents must stay usable after an upgrade.

Each test creates rows and real staged files at the revision just before storage intents were
added, applies the migration chain in its own PostgreSQL schema, and then runs the real services.
"""

import asyncio
import hashlib
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import (
    FileRegistrationStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.file_registration_admission import admit_file_registration
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.registration_staging_recovery import (
    RegistrationStagingRecovery,
    StagingRecoveryResult,
    measure_staging_cleanup_backlog,
)
from backend.app.services.staging_quota import StagingStorageUsageUnknownError
from backend.app.services.storage_write_intents import (
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend
from sqlalchemy import select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

BEFORE_STORAGE_INTENTS = "f3c1a8d7e942"
BEFORE_LEGACY_STAGING_BACKFILL = "b7e91f36c4ad"
CONTENT = b"content staged before the upgrade"
SHA256 = hashlib.sha256(CONTENT).hexdigest()
INCOMPLETE_STATUSES = tuple(
    status for status in FileRegistrationStatus if status != FileRegistrationStatus.COMPLETED
)


async def _chunks(content: bytes) -> AsyncIterator[bytes]:
    yield content


@dataclass
class LegacyDatabase:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    settings: Settings
    staging: LocalDurableStaging
    storage: LocalStorageBackend
    staging_root: Path
    project_id: UUID = field(default_factory=uuid4)

    async def migrate(self, revision: str, *, downgrade: bool = False) -> None:
        def run(connection: Connection) -> None:
            config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
            config.attributes["connection"] = connection
            (command.downgrade if downgrade else command.upgrade)(config, revision)

        async with self.engine.begin() as connection:
            await connection.run_sync(run)

    async def add_registration(
        self,
        status: FileRegistrationStatus,
        *,
        staged: bool = True,
        asset_status: str | None = None,
    ) -> UUID:
        """Insert one registration as older releases stored it; its ID is also its staging key."""

        operation_id = uuid4()
        if staged:
            await self.staging.stage(_chunks(CONTENT), str(operation_id), len(CONTENT))
        parameters = {
            "id": operation_id,
            "project_id": self.project_id,
            "status": status.value,
            "key": str(operation_id),
            "fingerprint": "a" * 64,
            "size": len(CONTENT),
            "sha256": SHA256,
        }
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO file_registration_operations "
                    "(id, project_id, status, idempotency_key, request_fingerprint, staging_key, "
                    "original_filename, original_extension, declared_media_type, size_bytes, "
                    "sha256, storage_backend, storage_key, attempt_count, lease_generation, "
                    "lease_owner, lease_expires_at, next_attempt_at, created_at) "
                    "VALUES (:id, :project_id, CAST(:status AS varchar), :key, :fingerprint, "
                    ":key, 'old.txt', '.txt', 'text/plain', :size, :sha256, 'local', :key, 0, 0, "
                    "CASE WHEN CAST(:status AS varchar) = 'processing' THEN 'old-worker' END, "
                    "CASE WHEN CAST(:status AS varchar) = 'processing' "
                    "THEN now() + interval '1 hour' END, "
                    "CASE WHEN CAST(:status AS varchar) = 'retry_wait' "
                    "THEN now() + interval '1 hour' END, "
                    "now() - interval '30 days')"
                ),
                parameters,
            )
            if asset_status is not None:
                await connection.execute(
                    text(
                        "INSERT INTO file_assets "
                        "(id, project_id, registration_operation_id, original_filename, "
                        "original_extension, declared_media_type, size_bytes, sha256, "
                        "storage_backend, storage_key, status) "
                        "VALUES (:asset_id, :project_id, :id, 'old.txt', '.txt', 'text/plain', "
                        ":size, :sha256, 'local', :key, :asset_status)"
                    ),
                    {**parameters, "asset_id": uuid4(), "asset_status": asset_status},
                )
        return operation_id

    async def intent(self, operation_id: UUID) -> StorageWriteIntent:
        async with self.sessions() as session:
            intent = await session.scalar(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.registration_operation_id == operation_id,
                    StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
                )
            )
            assert intent is not None
            return intent

    async def operation(self, operation_id: UUID) -> FileRegistrationOperation:
        async with self.sessions() as session:
            operation = await session.get(FileRegistrationOperation, operation_id)
            assert operation is not None
            return operation

    def staged_content(self, staging_key: UUID | str) -> bytes | None:
        path = self.staging_root / "ready" / str(staging_key)
        return path.read_bytes() if path.exists() else None

    async def recover(self) -> StagingRecoveryResult:
        return await RegistrationStagingRecovery(
            self.sessions, self.staging, retry_seconds=0
        ).run_once()

    async def admit_new_upload(self) -> FileRegistrationOperation:
        """Reserve, stage, and admit a new file through the same services as the upload API."""

        staging_key = str(uuid4())
        async with self.sessions() as session:
            await reserve_registration_staging_intents(
                session, staging_key, reserved_bytes=len(CONTENT)
            )
            await mark_registration_staging_writing(session, staging_key)
            staged = await self.staging.stage(_chunks(CONTENT), staging_key, len(CONTENT))
            await mark_registration_staging_published(
                session, staging_key, size_bytes=staged.size_bytes
            )
            return await admit_file_registration(
                session,
                self.staging,
                project_id=self.project_id,
                staged_object=staged,
                idempotency_key=staging_key,
                original_filename="new.txt",
                storage_backend="local",
                declared_media_type="text/plain",
            )


@pytest_asyncio.fixture
async def legacy(tmp_path: Path) -> AsyncGenerator[LegacyDatabase, None]:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
        }
    )
    url = make_url(settings.database_url.get_secret_value())
    if settings.app_env != "testing" or "test" not in (url.database or ""):
        pytest.fail("Migration tests require the disposable test database.")

    schema = f"test_legacy_staging_{uuid4().hex}"
    engine = create_async_engine(
        url, poolclass=NullPool, connect_args={"server_settings": {"search_path": schema}}
    )
    database = LegacyDatabase(
        engine=engine,
        sessions=async_sessionmaker(engine, expire_on_commit=False, autoflush=False),
        settings=settings,
        staging=LocalDurableStaging(tmp_path / "staging"),
        storage=LocalStorageBackend(tmp_path / "storage"),
        staging_root=tmp_path / "staging",
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await database.migrate(BEFORE_STORAGE_INTENTS)
        async with engine.begin() as connection:
            workspace_id = uuid4()
            await connection.execute(
                text("INSERT INTO workspaces (id, name) VALUES (:id, 'Legacy')"),
                {"id": workspace_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO projects (id, workspace_id, name, status) "
                    "VALUES (:id, :workspace_id, 'Legacy', 'active')"
                ),
                {"id": database.project_id, "workspace_id": workspace_id},
            )
        yield database
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


@pytest.mark.asyncio
async def test_upgraded_schema_matches_the_model_and_admits_new_uploads(
    legacy: LegacyDatabase,
) -> None:
    # One staged file is already gone, so its size can only come from PostgreSQL.
    registrations = [
        await legacy.add_registration(FileRegistrationStatus.COMPLETED, asset_status="available"),
        await legacy.add_registration(
            FileRegistrationStatus.COMPLETED, asset_status="available", staged=False
        ),
        *[await legacy.add_registration(status) for status in INCOMPLETE_STATUSES],
    ]

    await legacy.migrate("head")

    async with legacy.engine.connect() as connection:
        columns = set(
            await connection.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = 'storage_write_intents'"
                )
            )
        )
    assert columns == {column.name for column in StorageWriteIntent.__table__.columns}
    for operation_id in registrations:
        intent = await legacy.intent(operation_id)
        assert intent.size_bytes == len(CONTENT)
        assert intent.project_id is None
        assert intent.reconstruction_job_id is None

    admitted = await legacy.admit_new_upload()

    assert admitted.status == FileRegistrationStatus.PENDING
    assert (await legacy.intent(admitted.id)).state == StorageWriteIntentState.PUBLISHED


@pytest.mark.asyncio
async def test_recovery_deletes_only_staging_of_historical_completed_registrations(
    legacy: LegacyDatabase,
) -> None:
    completed = await legacy.add_registration(
        FileRegistrationStatus.COMPLETED, asset_status="available"
    )
    already_deleted = await legacy.add_registration(
        FileRegistrationStatus.COMPLETED, asset_status="available", staged=False
    )
    without_asset = await legacy.add_registration(FileRegistrationStatus.COMPLETED)
    incomplete = [await legacy.add_registration(status) for status in INCOMPLETE_STATUSES]
    assert legacy.staged_content(completed) == CONTENT

    await legacy.migrate("head")

    for operation_id in (completed, already_deleted):
        intent = await legacy.intent(operation_id)
        assert intent.state == StorageWriteIntentState.PUBLISHED
        assert intent.published_at == (await legacy.operation(operation_id)).created_at
    async with legacy.sessions() as session:
        assert (await measure_staging_cleanup_backlog(session)).pending_count == 2

    results = await asyncio.gather(*(legacy.recover() for _ in range(4)))

    assert {item for result in results for item in result.recovered} == {
        completed,
        already_deleted,
    }
    assert not any(result.failed for result in results)
    for operation_id in (completed, already_deleted):
        intent = await legacy.intent(operation_id)
        assert intent.state == StorageWriteIntentState.PURGED
        assert intent.purged_at is not None
        assert legacy.staged_content(operation_id) is None
    assert (await legacy.recover()).claimed_count == 0

    for operation_id in (without_asset, *incomplete):
        intent = await legacy.intent(operation_id)
        assert intent.state == StorageWriteIntentState.RESERVED
        assert intent.published_at is None
        assert legacy.staged_content(operation_id) == CONTENT


@pytest.mark.asyncio
async def test_completion_that_is_not_committed_during_the_upgrade_keeps_its_content(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(
        FileRegistrationStatus.PENDING, asset_status="available"
    )
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL)

    async with legacy.sessions() as completing, asyncio.timeout(60):
        operation = await completing.get(FileRegistrationOperation, operation_id)
        assert operation is not None
        operation.status = FileRegistrationStatus.COMPLETED
        await completing.flush()

        await legacy.migrate("head")

        assert (await legacy.recover()).claimed_count == 0
        await completing.rollback()

    assert (await legacy.recover()).claimed_count == 0
    assert (await legacy.operation(operation_id)).status == FileRegistrationStatus.PENDING
    assert (await legacy.intent(operation_id)).state == StorageWriteIntentState.RESERVED
    assert legacy.staged_content(operation_id) == CONTENT


@pytest.mark.asyncio
async def test_pending_registration_from_before_the_upgrade_still_completes(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    await legacy.migrate("head")

    result = await FileRegistrationWorker(
        session_factory=legacy.sessions,
        staging=legacy.staging,
        storage=legacy.storage,
        settings=legacy.settings,
        worker_id="after-upgrade",
    ).run_once()

    assert result.operation_id == operation_id
    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    assert (await legacy.storage.inspect(str(operation_id))).sha256 == SHA256
    assert (await legacy.intent(operation_id)).state == StorageWriteIntentState.PURGED
    assert legacy.staged_content(operation_id) is None


@pytest.mark.asyncio
async def test_size_of_a_file_deleted_before_the_upgrade_is_not_invented(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(
        FileRegistrationStatus.COMPLETED, asset_status="deleted"
    )

    await legacy.migrate("head")

    # Its registration was scrubbed, and its purge operation owns the remaining objects.
    intent = await legacy.intent(operation_id)
    assert intent.state == StorageWriteIntentState.RESERVED
    assert intent.size_bytes is None
    assert (await legacy.recover()).claimed_count == 0
    assert legacy.staged_content(operation_id) == CONTENT
    with pytest.raises(StagingStorageUsageUnknownError):
        await legacy.admit_new_upload()


@pytest.mark.asyncio
async def test_backfill_leaves_current_intents_alone_and_can_be_reapplied(
    legacy: LegacyDatabase,
) -> None:
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL)
    pending = await legacy.admit_new_upload()
    cleaned, interrupted = [(await legacy.admit_new_upload()).id for _ in range(2)]
    assert pending.staging_key is not None
    async with legacy.engine.begin() as connection:
        for operation_id, state in ((cleaned, "purged"), (interrupted, "purge_pending")):
            await connection.execute(
                text(
                    "INSERT INTO file_assets (id, project_id, registration_operation_id, "
                    "original_filename, size_bytes, sha256, storage_backend, storage_key, status) "
                    "SELECT gen_random_uuid(), project_id, id, original_filename, size_bytes, "
                    "sha256, storage_backend, storage_key, 'available' "
                    "FROM file_registration_operations WHERE id = :id"
                ),
                {"id": operation_id},
            )
            await connection.execute(
                text("UPDATE file_registration_operations SET status = 'completed' WHERE id = :id"),
                {"id": operation_id},
            )
            await connection.execute(
                text(
                    "UPDATE storage_write_intents SET state = CAST(:state AS varchar), "
                    "purged_at = CASE WHEN CAST(:state AS varchar) = 'purged' THEN now() END "
                    "WHERE registration_operation_id = :id AND object_kind = 'staging_ready'"
                ),
                {"id": operation_id, "state": state},
            )
    snapshot = text("SELECT * FROM storage_write_intents ORDER BY id")
    async with legacy.engine.connect() as connection:
        before = (await connection.execute(snapshot)).all()

    await legacy.migrate("head")
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL, downgrade=True)
    await legacy.migrate("head")

    async with legacy.engine.connect() as connection:
        assert (await connection.execute(snapshot)).all() == before
    assert (await legacy.recover()).recovered == (interrupted,)
    assert legacy.staged_content(pending.staging_key) == CONTENT
