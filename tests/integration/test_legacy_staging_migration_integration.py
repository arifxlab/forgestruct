"""Registrations older than durable storage intents must stay usable after an upgrade.

Each test creates rows and real staged files at the revision just before storage intents were
added, applies the migration chain in its own PostgreSQL schema, and then runs the real services.
"""

import asyncio
import hashlib
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_file_asset_writer
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.services.file_deletion import (
    FileDeletionIntentCoverageError,
    request_file_deletion,
)
from backend.app.services.file_purge import (
    ProjectPurgePendingError,
    purge_file_asset,
    purge_project,
)
from backend.app.services.file_registration_admission import admit_file_registration
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_claim import claim_next_processing_operation
from backend.app.services.project_deletion import request_project_deletion
from backend.app.services.registration_staging_recovery import (
    RegistrationStagingRecovery,
    StagingRecoveryResult,
    measure_staging_cleanup_backlog,
)
from backend.app.services.staging_quota import (
    _STAGING_QUOTA_ADVISORY_LOCK,
    StagingStorageQuotaExceededError,
    StagingStorageUsageUnknownError,
    ensure_staging_storage_capacity,
)
from backend.app.services.storage_write_intents import (
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend
from scripts.storage_write_intent_inventory import (
    CleanupIntentIdentity,
    _reconcile_unknown_intent_sizes,
    cleanup_orphan_intents,
    inventory_local_objects,
)
from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

BEFORE_STORAGE_INTENTS = "f3c1a8d7e942"
BEFORE_LEGACY_STAGING_BACKFILL = "b7e91f36c4ad"
LEGACY_STAGING_BACKFILL = "c4e8a7d15b92"
CONTENT = b"content staged before the upgrade"
SHA256 = hashlib.sha256(CONTENT).hexdigest()
# Older releases knew neither quarantine nor discarding.
INCOMPLETE_STATUSES = tuple(
    status
    for status in FileRegistrationStatus
    if status
    not in (
        FileRegistrationStatus.COMPLETED,
        FileRegistrationStatus.QUARANTINED,
        FileRegistrationStatus.DISCARDED,
    )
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

    def leave_incoming_link(self, operation_id: UUID) -> None:
        """Keep the link that older releases could fail to remove after publication."""

        self.incoming_path(operation_id).hardlink_to(
            self.staging_root / "ready" / str(operation_id)
        )

    async def close_ready_without_accounting(self, operation_id: UUID) -> None:
        """Finish a staging cleanup as releases before incoming accounting did."""

        await self.staging.delete_ready(str(operation_id))
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE storage_write_intents SET state = 'purged', purged_at = now(), "
                    "size_bytes = NULL, updated_at = now() - interval '1 day' "
                    "WHERE registration_operation_id = :id AND object_kind = 'staging_ready'"
                ),
                {"id": operation_id},
            )

    async def forget_incoming_size(self, operation_id: UUID) -> None:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                text(
                    "UPDATE storage_write_intents SET size_bytes = NULL "
                    "WHERE object_key = :key AND object_kind = 'staging_incoming'"
                ),
                {"key": str(operation_id)},
            )
        assert result.rowcount == 1

    async def reconcile_incoming_size(self, operation_id: UUID) -> tuple[int, int]:
        identity = CleanupIntentIdentity(
            "local", StorageWriteIntentObjectKind.STAGING_INCOMING, str(operation_id)
        )
        storage_root = Path(self.settings.storage_local_path).resolve()
        staging_root = Path(self.settings.staging_local_path).resolve()
        return await _reconcile_unknown_intent_sizes(
            self.sessions,
            (identity,),
            inventory_local_objects(storage_root, staging_root),
            storage_root,
            staging_root,
        )

    async def run_worker(self) -> None:
        result = await FileRegistrationWorker(
            session_factory=self.sessions,
            staging=self.staging,
            storage=self.storage,
            settings=self.settings,
            worker_id="after-upgrade",
        ).run_once()
        assert result.outcome == RegistrationWorkerOutcome.COMPLETED

    async def assert_only_leftover_is_counted(self, operation_id: UUID) -> None:
        """The ready copy is gone, the link survives, and uploads see its bytes."""

        assert self.staged_content(operation_id) is None
        assert self.incoming_path(operation_id).stat().st_size == len(CONTENT)
        with pytest.raises(StagingStorageQuotaExceededError):
            await self.reserve_upload(quota_bytes=2 * len(CONTENT) - 1)
        await self.assert_staging_usage(len(CONTENT))
        intents = await self.staging_intents(operation_id)
        assert intents["staging_ready"].state == StorageWriteIntentState.PURGED
        assert intents["staging_incoming"].state == StorageWriteIntentState.RESERVED
        assert intents["staging_incoming"].size_bytes == len(CONTENT)
        assert intents["staging_incoming"].registration_operation_id == operation_id
        assert not intents["staging_incoming"].is_orphan_cleanup

    def staged_content(self, staging_key: UUID | str) -> bytes | None:
        path = self.staging_root / "ready" / str(staging_key)
        return path.read_bytes() if path.exists() else None

    def incoming_path(self, staging_key: UUID | str) -> Path:
        return self.staging_root / "incoming" / f"{staging_key}.part"

    async def add_stored_file(self, *, leftover_incoming: bool = False) -> tuple[UUID, UUID]:
        """Add a registration that an older release completed; return operation and asset IDs."""

        operation_id = await self.add_registration(
            FileRegistrationStatus.COMPLETED, asset_status="available"
        )
        source = self.staging_root / "ready" / str(operation_id)
        await self.storage.store(source, str(operation_id))
        if leftover_incoming:
            # Older releases only logged a failure to remove this link after publication.
            self.leave_incoming_link(operation_id)
        return operation_id, await self.asset_id(operation_id)

    async def asset_id(self, operation_id: UUID) -> UUID:
        async with self.engine.connect() as connection:
            asset_id = await connection.scalar(
                text("SELECT id FROM file_assets WHERE registration_operation_id = :id"),
                {"id": operation_id},
            )
        assert isinstance(asset_id, UUID)
        return asset_id

    async def staging_intents(self, staging_key: UUID | str) -> dict[str, StorageWriteIntent]:
        async with self.sessions() as session:
            intents = (
                await session.scalars(
                    select(StorageWriteIntent).where(
                        StorageWriteIntent.object_key == str(staging_key),
                        StorageWriteIntent.object_kind.in_(
                            (
                                StorageWriteIntentObjectKind.STAGING_INCOMING,
                                StorageWriteIntentObjectKind.STAGING_READY,
                            )
                        ),
                    )
                )
            ).all()
        by_kind = {intent.object_kind.value: intent for intent in intents}
        assert len(by_kind) == len(intents)
        return by_kind

    async def delete_file(self, asset_id: UUID) -> httpx.Response:
        """Call the real delete endpoint against this schema."""

        async def session() -> AsyncGenerator[AsyncSession, None]:
            async with self.sessions() as database_session:
                yield database_session

        original_overrides = app.dependency_overrides.copy()
        app.dependency_overrides[get_db_session] = session
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
        app.dependency_overrides[require_file_asset_writer] = lambda: WorkspaceRole.ADMIN
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.delete(f"/files/{asset_id}")
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(original_overrides)

    async def claim(self, operation_type: ProcessingOperationType) -> ProcessingClaim:
        async with self.sessions() as session:
            claim = await claim_next_processing_operation(
                session, worker_id="purge-worker", lease_seconds=300, settings=self.settings
            )
        assert claim is not None
        assert claim.operation_type == operation_type.value
        return claim

    async def purge(self) -> None:
        claim = await self.claim(ProcessingOperationType.FILE_PURGE)
        await purge_file_asset(claim, self.sessions, self.settings)

    async def assert_purged(self, operation_id: UUID, asset_id: UUID) -> None:
        async with self.sessions() as session:
            asset = await session.get(FileAsset, asset_id)
            assert asset is not None
            assert asset.status == FileAssetStatus.DELETED
            purge = await session.get(ProcessingOperation, asset.deletion_operation_id)
            assert purge is not None
            assert purge.status == ProcessingOperationStatus.COMPLETED
            assert await session.get(FileRegistrationOperation, operation_id) is None
        assert await self.staging_intents(operation_id) == {}
        assert self.staged_content(operation_id) is None
        assert not self.incoming_path(operation_id).exists()
        assert not await self.storage.exists(str(operation_id))

    async def recover(self) -> StagingRecoveryResult:
        return await RegistrationStagingRecovery(
            self.sessions, self.staging, retry_seconds=0
        ).run_once()

    async def assert_staging_usage(self, expected_bytes: int) -> None:
        """Prove the exact usage: one byte fits below a quota and is refused at it."""

        async with self.sessions() as session, session.begin():
            await ensure_staging_storage_capacity(
                session, additional_bytes=1, quota_bytes=expected_bytes + 1
            )
            with pytest.raises(StagingStorageQuotaExceededError):
                await ensure_staging_storage_capacity(
                    session, additional_bytes=1, quota_bytes=max(expected_bytes, 1)
                )

    async def reserve_upload(self, *, quota_bytes: int) -> None:
        async with self.sessions() as session:
            await reserve_registration_staging_intents(
                session, str(uuid4()), reserved_bytes=len(CONTENT), quota_bytes=quota_bytes
            )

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
        await completing.execute(
            text("UPDATE file_registration_operations SET status = 'completed' WHERE id = :id"),
            {"id": operation_id},
        )

        # Later revisions alter this table, so they wait for the open transaction instead.
        await legacy.migrate(LEGACY_STAGING_BACKFILL)

        assert (await legacy.recover()).claimed_count == 0
        await completing.rollback()
    await legacy.migrate("head")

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
    await legacy.migrate("head")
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

    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL, downgrade=True)
    await legacy.migrate("head")

    async with legacy.engine.connect() as connection:
        assert (await connection.execute(snapshot)).all() == before
    assert (await legacy.recover()).recovered == (interrupted,)
    assert legacy.staged_content(pending.staging_key) == CONTENT


@pytest.mark.asyncio
@pytest.mark.parametrize("recovered_first", [False, True])
async def test_file_registered_before_the_upgrade_can_be_deleted(
    legacy: LegacyDatabase, recovered_first: bool
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    if recovered_first:
        assert (await legacy.recover()).recovered == (operation_id,)

    first = await legacy.delete_file(asset_id)
    repeated = await legacy.delete_file(asset_id)

    assert first.status_code == 202, first.text
    assert repeated.status_code == 202
    assert repeated.json()["operation_id"] == first.json()["operation_id"]
    intents = await legacy.staging_intents(operation_id)
    assert set(intents) == {"staging_incoming", "staging_ready"}
    assert intents["staging_incoming"].file_asset_id == asset_id
    # Nothing was physically deleted yet, so the leftover link must still be owed.
    assert intents["staging_incoming"].state == StorageWriteIntentState.RESERVED
    assert legacy.incoming_path(operation_id).exists()
    await legacy.admit_new_upload()

    await legacy.purge()

    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_registration_pending_during_the_upgrade_can_be_deleted_after_it_completes(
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
    assert result.outcome == RegistrationWorkerOutcome.COMPLETED
    asset_id = await legacy.asset_id(operation_id)

    response = await legacy.delete_file(asset_id)

    assert response.status_code == 202, response.text
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_concurrent_deletions_of_an_old_file_share_one_purge_and_one_intent_pair(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file()
    await legacy.migrate("head")

    async def delete() -> UUID:
        async with legacy.sessions() as session:
            return (await request_file_deletion(session, asset_id, actor_user_id=uuid4())).id

    async with asyncio.timeout(60):
        purge_ids = await asyncio.gather(*(delete() for _ in range(8)))

    assert len(set(purge_ids)) == 1
    async with legacy.sessions() as session:
        purges = await session.scalar(
            select(func.count())
            .select_from(ProcessingOperation)
            .where(ProcessingOperation.operation_type == ProcessingOperationType.FILE_PURGE)
        )
    assert purges == 1
    assert set(await legacy.staging_intents(operation_id)) == {"staging_incoming", "staging_ready"}
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", INCOMPLETE_STATUSES)
async def test_unfinished_old_registration_is_never_opened_to_deletion(
    legacy: LegacyDatabase, status: FileRegistrationStatus
) -> None:
    protected = await legacy.add_registration(status, asset_status="available")
    protected_asset = await legacy.asset_id(protected)
    unrelated = await legacy.add_registration(status)
    _, deletable_asset = await legacy.add_stored_file()
    await legacy.migrate("head")

    assert (await legacy.delete_file(protected_asset)).status_code == 503
    assert (await legacy.delete_file(deletable_asset)).status_code == 202
    await legacy.purge()

    for operation_id in (protected, unrelated):
        assert (await legacy.operation(operation_id)).status == status
        assert set(await legacy.staging_intents(operation_id)) == {"staging_ready"}
        assert legacy.staged_content(operation_id) == CONTENT


@pytest.mark.asyncio
async def test_failed_deletion_of_an_old_file_changes_nothing_and_can_be_retried(
    legacy: LegacyDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")

    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "ALTER TABLE file_assets ADD CONSTRAINT injected_failure "
                "CHECK (status <> 'deleted')"
            )
        )
    async with legacy.sessions() as session:
        with pytest.raises(IntegrityError, match="injected_failure"):
            await request_file_deletion(session, asset_id, actor_user_id=uuid4())
    assert set(await legacy.staging_intents(operation_id)) == {"staging_ready"}
    assert await legacy.storage.exists(str(operation_id))
    async with legacy.engine.begin() as connection:
        await connection.execute(text("ALTER TABLE file_assets DROP CONSTRAINT injected_failure"))

    assert (await legacy.delete_file(asset_id)).status_code == 202
    claim = await legacy.claim(ProcessingOperationType.FILE_PURGE)
    original_delete = LocalDurableStaging._delete_sync

    def fail_on_incoming(
        staging: LocalDurableStaging, path: Path, *args: object, **kwargs: object
    ) -> None:
        if path.suffix == ".part":
            raise OSError("Injected incoming deletion failure.")
        original_delete(staging, path, *args, **kwargs)  # type: ignore[arg-type]

    with monkeypatch.context() as patch:
        patch.setattr(LocalDurableStaging, "_delete_sync", fail_on_incoming)
        with pytest.raises(OSError, match="Injected incoming"):
            await purge_file_asset(claim, legacy.sessions, legacy.settings)
    incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
    assert incoming.state == StorageWriteIntentState.PURGE_PENDING
    assert legacy.incoming_path(operation_id).exists()

    await purge_file_asset(claim, legacy.sessions, legacy.settings)

    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_old_file_deletion_survives_repeated_migration(legacy: LegacyDatabase) -> None:
    first_operation, first_asset = await legacy.add_stored_file()
    second_operation, second_asset = await legacy.add_stored_file()
    await legacy.migrate("head")
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL, downgrade=True)
    await legacy.migrate("head")

    assert (await legacy.delete_file(first_asset)).status_code == 202
    accepted = await legacy.staging_intents(first_operation)
    # The deletion is on the audit trail, which a downgrade never drops. This is the documented way.
    with pytest.raises(RuntimeError, match="Refusing to drop recorded security audit events"):
        await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL, downgrade=True)
    async with legacy.engine.begin() as connection:
        await connection.execute(text("ALTER TABLE security_audit_events DISABLE TRIGGER USER"))
        await connection.execute(text("DELETE FROM security_audit_events"))
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL, downgrade=True)
    await legacy.migrate("head")
    await legacy.migrate("head")

    reapplied = await legacy.staging_intents(first_operation)
    assert {kind: (item.id, item.state) for kind, item in reapplied.items()} == {
        kind: (item.id, item.state) for kind, item in accepted.items()
    }
    await legacy.purge()
    await legacy.assert_purged(first_operation, first_asset)
    assert (await legacy.delete_file(second_asset)).status_code == 202
    await legacy.purge()
    await legacy.assert_purged(second_operation, second_asset)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        StorageWriteIntentState.RESERVED,
        StorageWriteIntentState.PURGE_PENDING,
        StorageWriteIntentState.PURGED,
    ],
)
async def test_deletion_adopts_an_incoming_intent_recorded_by_the_inventory(
    legacy: LegacyDatabase, state: StorageWriteIntentState
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(
        leftover_incoming=state != StorageWriteIntentState.PURGED
    )
    await legacy.migrate("head")
    async with legacy.sessions() as session, session.begin():
        recorded = StorageWriteIntent(
            backend="local",
            object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
            object_key=str(operation_id),
            size_bytes=len(CONTENT),
            is_orphan_cleanup=state != StorageWriteIntentState.PURGED,
            state=state,
            purged_at=func.now() if state == StorageWriteIntentState.PURGED else None,
        )
        session.add(recorded)

    response = await legacy.delete_file(asset_id)

    assert response.status_code == 202, response.text
    incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
    assert incoming.id == recorded.id
    assert incoming.state == state
    assert incoming.registration_operation_id == operation_id
    assert not incoming.is_orphan_cleanup
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_deletion_never_takes_an_incoming_intent_from_another_registration(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file()
    other = await legacy.add_registration(FileRegistrationStatus.PENDING)
    await legacy.migrate("head")
    async with legacy.sessions() as session, session.begin():
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
                object_key=str(operation_id),
                size_bytes=0,
                registration_operation_id=other,
            )
        )

    assert (await legacy.delete_file(asset_id)).status_code == 503

    incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
    assert incoming.registration_operation_id == other
    assert await legacy.storage.exists(str(operation_id))


@pytest.mark.asyncio
async def test_current_registrations_keep_strict_deletion_coverage(legacy: LegacyDatabase) -> None:
    await legacy.migrate("head")
    worker = FileRegistrationWorker(
        session_factory=legacy.sessions,
        staging=legacy.staging,
        storage=legacy.storage,
        settings=legacy.settings,
        worker_id="current",
    )
    intact, damaged = [(await legacy.admit_new_upload()).id for _ in range(2)]
    for _ in range(2):
        assert (await worker.run_once()).outcome == RegistrationWorkerOutcome.COMPLETED
    intact_asset = await legacy.asset_id(intact)
    damaged_asset = await legacy.asset_id(damaged)
    intact_key = (await legacy.operation(intact)).staging_key
    damaged_key = (await legacy.operation(damaged)).staging_key
    assert intact_key is not None and damaged_key is not None
    before = await legacy.staging_intents(intact_key)
    assert before["staging_incoming"].state == StorageWriteIntentState.PURGED

    assert (await legacy.delete_file(intact_asset)).status_code == 202

    after = await legacy.staging_intents(intact_key)
    assert {kind: item.id for kind, item in after.items()} == {
        kind: item.id for kind, item in before.items()
    }
    assert after["staging_incoming"].state == StorageWriteIntentState.PURGED
    await legacy.purge()
    await legacy.assert_purged(intact, intact_asset)

    # A current upload always records both intents, so a missing one is damage, not history.
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "DELETE FROM storage_write_intents "
                "WHERE object_key = :key AND object_kind = 'staging_incoming'"
            ),
            {"key": damaged_key},
        )
    async with legacy.sessions() as session:
        with pytest.raises(FileDeletionIntentCoverageError):
            await request_file_deletion(session, damaged_asset, actor_user_id=uuid4())
    assert set(await legacy.staging_intents(damaged_key)) == {"staging_ready"}


@pytest.mark.asyncio
async def test_project_with_an_old_file_can_be_deleted(legacy: LegacyDatabase) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    async with legacy.sessions() as session:
        await request_project_deletion(session, legacy.project_id, actor_user_id=uuid4())
    project_claim = await legacy.claim(ProcessingOperationType.PROJECT_PURGE)

    with pytest.raises(ProjectPurgePendingError):
        await purge_project(project_claim, legacy.sessions, legacy.settings)
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)
    await purge_project(project_claim, legacy.sessions, legacy.settings)

    async with legacy.sessions() as session:
        purge = await session.get(ProcessingOperation, project_claim.operation_id)
        assert purge is not None
        assert purge.status == ProcessingOperationStatus.COMPLETED


@pytest.mark.asyncio
async def test_leftover_incoming_file_of_a_recovered_registration_counts_against_the_quota(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    await legacy.assert_staging_usage(len(CONTENT))
    assert (await legacy.recover()).recovered == (operation_id,)
    ready = (await legacy.staging_intents(operation_id))["staging_ready"]
    assert ready.state == StorageWriteIntentState.PURGED
    assert legacy.staged_content(operation_id) is None

    assert (await legacy.delete_file(asset_id)).status_code == 202

    # The link is now the only staged copy, so the quota must count the bytes it keeps on disk.
    surviving_bytes = legacy.incoming_path(operation_id).stat().st_size
    assert surviving_bytes == len(CONTENT)
    with pytest.raises(StagingStorageQuotaExceededError):
        await legacy.reserve_upload(quota_bytes=surviving_bytes + len(CONTENT) - 1)
    await legacy.assert_staging_usage(surviving_bytes)
    incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
    assert incoming.size_bytes == surviving_bytes

    await legacy.purge()

    await legacy.assert_purged(operation_id, asset_id)
    await legacy.reserve_upload(quota_bytes=len(CONTENT))
    await legacy.assert_staging_usage(len(CONTENT))


@pytest.mark.asyncio
async def test_active_incoming_and_ready_pair_of_an_old_file_is_counted_once(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    assert (await legacy.delete_file(asset_id)).status_code == 202

    intents = await legacy.staging_intents(operation_id)
    assert {kind: (item.state, item.size_bytes) for kind, item in intents.items()} == {
        "staging_incoming": (StorageWriteIntentState.RESERVED, len(CONTENT)),
        "staging_ready": (StorageWriteIntentState.PUBLISHED, len(CONTENT)),
    }
    await legacy.assert_staging_usage(len(CONTENT))
    # A current upload also reserves both paths and must add its size once.
    await legacy.reserve_upload(quota_bytes=2 * len(CONTENT))
    await legacy.assert_staging_usage(2 * len(CONTENT))


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded_size", [None, 0, len(CONTENT) + 1])
async def test_untrustworthy_old_staging_size_stays_unknown_until_the_purge(
    legacy: LegacyDatabase, recorded_size: int | None
) -> None:
    """A ready intent purged before sizes existed has none; one that disagrees proves nothing."""

    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate(BEFORE_LEGACY_STAGING_BACKFILL)
    await legacy.staging.delete_ready(str(operation_id))
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE storage_write_intents SET state = 'purged', purged_at = now(), "
                "size_bytes = CAST(:size AS bigint) "
                "WHERE registration_operation_id = :id AND object_kind = 'staging_ready'"
            ),
            {"id": operation_id, "size": recorded_size},
        )
    await legacy.migrate("head")

    assert (await legacy.delete_file(asset_id)).status_code == 202

    incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
    assert incoming.size_bytes is None
    with pytest.raises(StagingStorageUsageUnknownError):
        await legacy.reserve_upload(quota_bytes=1024 * len(CONTENT))

    await legacy.purge()

    await legacy.assert_purged(operation_id, asset_id)
    await legacy.reserve_upload(quota_bytes=len(CONTENT))


@pytest.mark.asyncio
async def test_unknown_size_can_be_reconciled_from_the_leftover_file(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    assert (await legacy.recover()).recovered == (operation_id,)
    await legacy.forget_incoming_size(operation_id)
    with pytest.raises(StagingStorageUsageUnknownError):
        await legacy.reserve_upload(quota_bytes=1024 * len(CONTENT))

    assert await legacy.reconcile_incoming_size(operation_id) == (1, 0)

    await legacy.assert_only_leftover_is_counted(operation_id)
    await legacy.forget_incoming_size(operation_id)
    assert (await legacy.delete_file(asset_id)).status_code == 202
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)
    await legacy.reserve_upload(quota_bytes=len(CONTENT))


@pytest.mark.asyncio
async def test_concurrent_deletion_and_staging_recovery_stay_consistent(
    legacy: LegacyDatabase,
) -> None:
    files = [await legacy.add_stored_file(leftover_incoming=True) for _ in range(6)]
    await legacy.migrate("head")

    async def delete(asset_id: UUID) -> UUID:
        async with legacy.sessions() as session:
            return (await request_file_deletion(session, asset_id, actor_user_id=uuid4())).id

    async with asyncio.timeout(60):
        deletions = asyncio.gather(*(delete(asset_id) for _, asset_id in files for _ in range(2)))
        recoveries = asyncio.gather(*(legacy.recover() for _ in range(4)))
        purge_ids = await deletions
        results = await recoveries

    assert not any(result.failed for result in results)
    assert len(set(purge_ids)) == len(files)
    for operation_id, _ in files:
        intents = await legacy.staging_intents(operation_id)
        assert set(intents) == {"staging_incoming", "staging_ready"}
        assert intents["staging_incoming"].state == StorageWriteIntentState.RESERVED
        assert intents["staging_incoming"].size_bytes == len(CONTENT)
        assert legacy.incoming_path(operation_id).exists()
    # Whichever side won for each file, its surviving bytes count exactly once.
    await legacy.assert_staging_usage(len(files) * len(CONTENT))

    for _ in files:
        await legacy.purge()
    for operation_id, asset_id in files:
        await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("closed_by", ["recovery", "worker", "orphan_cleanup"])
async def test_closing_the_ready_copy_accounts_for_the_leftover_before_any_deletion(
    legacy: LegacyDatabase, closed_by: str
) -> None:
    if closed_by == "worker":
        operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
        legacy.leave_incoming_link(operation_id)
    else:
        operation_id, _ = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")

    if closed_by == "recovery":
        assert (await legacy.recover()).recovered == (operation_id,)
    elif closed_by == "worker":
        await legacy.run_worker()
    else:
        result = await cleanup_orphan_intents(
            legacy.sessions, legacy.settings, dry_run=False, minimum_age=timedelta(0)
        )
        assert [item.object_kind for item in result.purged] == ["staging_ready"]

    await legacy.assert_only_leftover_is_counted(operation_id)
    # Nobody deleted the file, so its permanent copy and registration are untouched.
    assert await legacy.storage.exists(str(operation_id))
    assert (await legacy.operation(operation_id)).status == FileRegistrationStatus.COMPLETED


@pytest.mark.asyncio
async def test_operator_cleanup_deletes_the_leftover_and_releases_its_quota(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    await legacy.recover()

    result = await cleanup_orphan_intents(
        legacy.sessions, legacy.settings, dry_run=False, minimum_age=timedelta(days=1)
    )

    assert [item.object_kind for item in result.purged] == ["staging_incoming"]
    assert not legacy.incoming_path(operation_id).exists()
    assert await legacy.storage.exists(str(operation_id))
    await legacy.reserve_upload(quota_bytes=len(CONTENT))
    assert (await legacy.delete_file(asset_id)).status_code == 202
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("survives", [True, False])
@pytest.mark.parametrize(
    "status", [FileRegistrationStatus.COMPLETED, FileRegistrationStatus.FAILED]
)
async def test_uploads_wait_until_an_earlier_cleanup_is_checked_for_a_leftover(
    legacy: LegacyDatabase, status: FileRegistrationStatus, survives: bool
) -> None:
    operation_id = await legacy.add_registration(status)
    if survives:
        legacy.leave_incoming_link(operation_id)
    await legacy.migrate("head")
    await legacy.close_ready_without_accounting(operation_id)

    # PostgreSQL cannot tell whether the link survived, so usage is unknown until recovery looks.
    with pytest.raises(StagingStorageUsageUnknownError):
        await legacy.reserve_upload(quota_bytes=1024 * len(CONTENT))
    async with legacy.sessions() as session:
        assert (await measure_staging_cleanup_backlog(session)).pending_count == 1

    assert (await legacy.recover()).claimed_count == 1

    if survives:
        await legacy.assert_only_leftover_is_counted(operation_id)
    else:
        incoming = (await legacy.staging_intents(operation_id))["staging_incoming"]
        assert incoming.state == StorageWriteIntentState.PURGED
        await legacy.reserve_upload(quota_bytes=len(CONTENT))
    assert (await legacy.operation(operation_id)).status == status
    assert (await legacy.recover()).claimed_count == 0
    async with legacy.sessions() as session:
        assert (await measure_staging_cleanup_backlog(session)).pending_count == 0


@pytest.mark.asyncio
async def test_leftover_marked_removed_without_deletion_is_counted_again(
    legacy: LegacyDatabase,
) -> None:
    """The worker closes a recorded incoming intent when it verifies the ready copy."""

    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    legacy.leave_incoming_link(operation_id)
    await legacy.migrate("head")
    async with legacy.sessions() as session, session.begin():
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
                object_key=str(operation_id),
                size_bytes=len(CONTENT),
                is_orphan_cleanup=True,
            )
        )

    await legacy.run_worker()

    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_registration_with_only_a_leftover_and_a_permanent_copy_still_completes(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    legacy.leave_incoming_link(operation_id)
    await legacy.storage.store(legacy.staging_root / "ready" / str(operation_id), str(operation_id))
    await legacy.staging.delete_ready(str(operation_id))
    await legacy.migrate("head")

    await legacy.run_worker()

    await legacy.assert_only_leftover_is_counted(operation_id)
    asset_id = await legacy.asset_id(operation_id)
    assert (await legacy.delete_file(asset_id)).status_code == 202
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_registration_that_lost_its_ready_copy_still_counts_the_leftover(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    legacy.leave_incoming_link(operation_id)
    await legacy.staging.delete_ready(str(operation_id))
    await legacy.migrate("head")

    result = await FileRegistrationWorker(
        session_factory=legacy.sessions,
        staging=legacy.staging,
        storage=legacy.storage,
        settings=legacy.settings,
        worker_id="after-upgrade",
    ).run_once()

    assert result.outcome != RegistrationWorkerOutcome.COMPLETED
    assert (await legacy.operation(operation_id)).status != FileRegistrationStatus.COMPLETED
    await legacy.assert_only_leftover_is_counted(operation_id)


async def _wait_for_blocked_quota_locks(legacy: LegacyDatabase, count: int) -> None:
    """Wait until PostgreSQL shows this many transactions queued for the staging quota lock."""

    query = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
        "AND (classid::bigint << 32) + objid::bigint = :lock"
    )
    async with asyncio.timeout(30):
        while True:
            async with legacy.engine.connect() as connection:
                if await connection.scalar(query, {"lock": _STAGING_QUOTA_ADVISORY_LOCK}) == count:
                    return
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_recovery_and_upload_admission_share_the_quota_lock(legacy: LegacyDatabase) -> None:
    operation_id, _ = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")

    async with legacy.engine.connect() as holder:
        transaction = await holder.begin()
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": _STAGING_QUOTA_ADVISORY_LOCK}
        )
        recovery = asyncio.create_task(legacy.recover())
        try:
            await _wait_for_blocked_quota_locks(legacy, 1)
            # Recovery has written its record but cannot commit it or delete anything yet.
            assert set(await legacy.staging_intents(operation_id)) == {"staging_ready"}
            assert legacy.staged_content(operation_id) == CONTENT
            upload = asyncio.create_task(legacy.reserve_upload(quota_bytes=2 * len(CONTENT) - 1))
            await _wait_for_blocked_quota_locks(legacy, 2)
        finally:
            await transaction.rollback()
        async with asyncio.timeout(30):
            result = await recovery
            with pytest.raises(StagingStorageQuotaExceededError):
                await upload

    assert result.recovered == (operation_id,)
    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_deletion_that_adds_the_missing_record_takes_the_quota_lock(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")

    async def delete() -> None:
        async with legacy.sessions() as session:
            await request_file_deletion(session, asset_id, actor_user_id=uuid4())

    async with legacy.engine.connect() as holder:
        transaction = await holder.begin()
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": _STAGING_QUOTA_ADVISORY_LOCK}
        )
        deletion = asyncio.create_task(delete())
        try:
            await _wait_for_blocked_quota_locks(legacy, 1)
            assert set(await legacy.staging_intents(operation_id)) == {"staging_ready"}
        finally:
            await transaction.rollback()
        async with asyncio.timeout(30):
            await deletion

    await legacy.assert_staging_usage(len(CONTENT))
    await legacy.purge()
    await legacy.assert_purged(operation_id, asset_id)


@pytest.mark.asyncio
async def test_recovery_waits_for_a_deletion_before_locking_anything_it_needs(
    legacy: LegacyDatabase,
) -> None:
    """A deletion locks the file first, then needs its registration and staging intents."""

    operation_id, asset_id = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )

    async with legacy.engine.connect() as deletion:
        transaction = await deletion.begin()
        await deletion.execute(
            text("SELECT id FROM file_assets WHERE id = :id FOR UPDATE"), {"id": asset_id}
        )
        recovery = asyncio.create_task(legacy.recover())
        try:
            async with asyncio.timeout(30):
                while True:
                    async with legacy.engine.connect() as connection:
                        if await connection.scalar(waiting):
                            break
                    await asyncio.sleep(0.02)
            for statement in (
                "SELECT id FROM file_registration_operations WHERE id = :id FOR UPDATE NOWAIT",
                "SELECT id FROM storage_write_intents WHERE registration_operation_id = :id "
                "FOR UPDATE NOWAIT",
            ):
                await deletion.execute(text(statement), {"id": operation_id})
        finally:
            await transaction.rollback()
        async with asyncio.timeout(30):
            assert (await recovery).recovered == (operation_id,)

    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_recovery_and_deletion_of_the_same_files_do_not_deadlock(
    legacy: LegacyDatabase,
) -> None:
    files = [await legacy.add_stored_file(leftover_incoming=True) for _ in range(12)]
    await legacy.migrate("head")

    async def delete(asset_id: UUID) -> None:
        async with legacy.sessions() as session:
            await request_file_deletion(session, asset_id, actor_user_id=uuid4())

    async with asyncio.timeout(60):
        recoveries = asyncio.gather(*(legacy.recover() for _ in range(3)))
        await asyncio.gather(*(delete(asset_id) for _, asset_id in reversed(files)))
        results = await recoveries

    assert not any(result.failed for result in results)
    await legacy.assert_staging_usage(len(files) * len(CONTENT))
    for operation_id, _ in files:
        intents = await legacy.staging_intents(operation_id)
        assert intents["staging_incoming"].state == StorageWriteIntentState.RESERVED
        assert intents["staging_incoming"].size_bytes == len(CONTENT)


@pytest.mark.asyncio
@pytest.mark.parametrize("paused_at", ["before_file_deletion", "after_file_deletion"])
async def test_upload_during_recovery_still_sees_the_leftover(
    legacy: LegacyDatabase, paused_at: str
) -> None:
    operation_id, _ = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    paused, resume = asyncio.Event(), asyncio.Event()

    class PausingStaging(LocalDurableStaging):
        async def delete_ready_with_intent(
            self,
            staging_key: str,
            before_delete: Callable[[], Awaitable[bool]],
            after_delete: Callable[[], Awaitable[None]],
        ) -> bool:
            async def pause() -> None:
                paused.set()
                await resume.wait()

            async def before() -> bool:
                proceed = await before_delete()
                if paused_at == "before_file_deletion":
                    await pause()
                return proceed

            async def after() -> None:
                if paused_at == "after_file_deletion":
                    await pause()
                await after_delete()

            return await super().delete_ready_with_intent(staging_key, before, after)

    recovery = asyncio.create_task(
        RegistrationStagingRecovery(
            legacy.sessions, PausingStaging(legacy.staging_root), retry_seconds=0
        ).run_once()
    )
    async with asyncio.timeout(30):
        await paused.wait()
        assert legacy.incoming_path(operation_id).exists()
        with pytest.raises(StagingStorageQuotaExceededError):
            await legacy.reserve_upload(quota_bytes=2 * len(CONTENT) - 1)
        await legacy.assert_staging_usage(len(CONTENT))
        resume.set()
        assert (await recovery).recovered == (operation_id,)
    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_no_competing_upload_is_admitted_while_many_leftovers_are_recovered(
    legacy: LegacyDatabase,
) -> None:
    files = [await legacy.add_stored_file(leftover_incoming=True) for _ in range(8)]
    await legacy.migrate("head")
    quota_bytes = (len(files) + 1) * len(CONTENT) - 1
    done = asyncio.Event()

    async def compete() -> int:
        attempts = 0
        while not done.is_set() or attempts == 0:
            with pytest.raises(StagingStorageQuotaExceededError):
                await legacy.reserve_upload(quota_bytes=quota_bytes)
            attempts += 1
        return attempts

    async with asyncio.timeout(60):
        uploads = [asyncio.create_task(compete()) for _ in range(3)]
        results = await asyncio.gather(*(legacy.recover() for _ in range(3)))
        done.set()
        assert sum(await asyncio.gather(*uploads)) >= 3

    assert not any(result.failed for result in results)
    assert sum(len(result.recovered) for result in results) == len(files)
    await legacy.assert_staging_usage(len(files) * len(CONTENT))


@pytest.mark.asyncio
async def test_recovery_that_cannot_record_the_leftover_keeps_the_ready_copy(
    legacy: LegacyDatabase,
) -> None:
    operation_id, _ = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "ALTER TABLE storage_write_intents ADD CONSTRAINT injected_failure "
                "CHECK (object_kind <> 'staging_incoming')"
            )
        )

    assert (await legacy.recover()).failed == (operation_id,)

    intents = await legacy.staging_intents(operation_id)
    assert {kind: item.state for kind, item in intents.items()} == {
        "staging_ready": StorageWriteIntentState.PUBLISHED
    }
    assert legacy.staged_content(operation_id) == CONTENT
    await legacy.assert_staging_usage(len(CONTENT))
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text("ALTER TABLE storage_write_intents DROP CONSTRAINT injected_failure")
        )
    assert (await legacy.recover()).recovered == (operation_id,)
    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_failed_ready_deletion_keeps_the_pair_counted_once_until_the_retry(
    legacy: LegacyDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, _ = await legacy.add_stored_file(leftover_incoming=True)
    await legacy.migrate("head")

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("Injected ready deletion failure.")

    with monkeypatch.context() as patch:
        patch.setattr(LocalDurableStaging, "_delete_sync", fail)
        assert (await legacy.recover()).failed == (operation_id,)
    assert legacy.staged_content(operation_id) == CONTENT
    await legacy.assert_staging_usage(len(CONTENT))

    assert (await legacy.recover()).recovered == (operation_id,)
    await legacy.assert_only_leftover_is_counted(operation_id)


@pytest.mark.asyncio
async def test_project_deletion_removes_the_leftover_of_an_unfinished_old_registration(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.NEEDS_ATTENTION)
    legacy.leave_incoming_link(operation_id)
    await legacy.migrate("head")
    async with legacy.sessions() as session:
        await request_project_deletion(session, legacy.project_id, actor_user_id=uuid4())
    claim = await legacy.claim(ProcessingOperationType.PROJECT_PURGE)

    await purge_project(claim, legacy.sessions, legacy.settings)

    assert await legacy.staging_intents(operation_id) == {}
    assert legacy.staged_content(operation_id) is None
    assert not legacy.incoming_path(operation_id).exists()


@pytest.mark.asyncio
async def test_file_management_upgrade_keeps_old_rows_and_can_be_reverted(
    legacy: LegacyDatabase,
) -> None:
    operation_id, asset_id = await legacy.add_stored_file()
    await legacy.migrate(LEGACY_STAGING_BACKFILL)
    rows = text(
        "SELECT o.status, o.sha256, a.status, a.sha256, a.storage_key "
        "FROM file_registration_operations o JOIN file_assets a "
        "ON a.registration_operation_id = o.id"
    )
    async with legacy.engine.connect() as connection:
        before = (await connection.execute(rows)).all()
    for _ in range(2):
        await legacy.migrate("head")
        async with legacy.engine.connect() as connection:
            assert (await connection.execute(rows)).all() == before
            # An old file is never presented as clean.
            assert await connection.scalar(text("SELECT scan_status FROM file_assets")) == (
                "not_scanned"
            )
        await legacy.migrate(LEGACY_STAGING_BACKFILL, downgrade=True)
    async with legacy.engine.connect() as connection:
        assert (await connection.execute(rows)).all() == before
    assert (await legacy.asset_id(operation_id)) == asset_id


@pytest.mark.asyncio
async def test_downgrade_refuses_to_release_quarantined_content(legacy: LegacyDatabase) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    await legacy.migrate("head")
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE file_registration_operations SET status = 'quarantined', "
                "scan_status = 'infected', scan_engine = 'ClamAV', scan_signature = 'Eicar', "
                "scanned_at = now() WHERE id = :id"
            ),
            {"id": operation_id},
        )
    with pytest.raises(RuntimeError, match="Quarantined"):
        await legacy.migrate(LEGACY_STAGING_BACKFILL, downgrade=True)
    assert (await legacy.operation(operation_id)).status == FileRegistrationStatus.QUARANTINED


@pytest.mark.asyncio
async def test_project_deletion_removes_batches_events_and_quarantined_content(
    legacy: LegacyDatabase,
) -> None:
    operation_id = await legacy.add_registration(FileRegistrationStatus.PENDING)
    await legacy.migrate("head")
    async with legacy.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO ingestion_batches (id, project_id, source_type, status) "
                "VALUES (:id, :project_id, 'directory', 'processing')"
            ),
            {"id": operation_id, "project_id": legacy.project_id},
        )
        await connection.execute(
            text(
                "UPDATE file_registration_operations SET status = 'quarantined', "
                "scan_status = 'infected', scan_engine = 'ClamAV', scan_signature = 'Eicar', "
                "scanned_at = now(), ingestion_batch_id = :id, relative_path = 'a/old.txt' "
                "WHERE id = :id"
            ),
            {"id": operation_id},
        )
        await connection.execute(
            text(
                "INSERT INTO registration_events "
                "(id, operation_id, project_id, action, previous_status, new_status) "
                "VALUES (gen_random_uuid(), :id, :project_id, 'quarantined', 'processing', "
                "'quarantined')"
            ),
            {"id": operation_id, "project_id": legacy.project_id},
        )
    async with legacy.sessions() as session:
        await request_project_deletion(session, legacy.project_id, actor_user_id=uuid4())
    claim = await legacy.claim(ProcessingOperationType.PROJECT_PURGE)

    await purge_project(claim, legacy.sessions, legacy.settings)

    assert legacy.staged_content(operation_id) is None
    async with legacy.engine.connect() as connection:
        for table in ("ingestion_batches", "file_registration_operations", "registration_events"):
            assert await connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
