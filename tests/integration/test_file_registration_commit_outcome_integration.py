"""Registration must stay safe when the outcome of its database commit is unknown.

A small TCP proxy sits between the application and PostgreSQL and breaks the connection at the
exact COMMIT that admits or completes a registration, so these tests exercise real lost
acknowledgements and real rollbacks, then check the resulting rows and files. The second half
covers the staging cleanup that a completed registration still owes after such an interruption.
"""

import asyncio
import hashlib
import logging
import signal
from collections.abc import AsyncGenerator, AsyncIterable, Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.authorization import require_project_writer
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine, get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    FileRegistrationStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.project import Project
from backend.app.models.registration_event import RegistrationEvent
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.registration_staging_recovery import (
    RegistrationStagingRecovery,
    delete_completed_registration_staging,
    measure_staging_cleanup_backlog,
)
from backend.app.staging.local import LocalDurableStaging
from backend.app.staging.locking import staging_lock_id
from backend.app.staging.types import StagedObject
from backend.app.storage.local import LocalStorageBackend
from backend.app.workers import registration as registration_worker
from httpx import ASGITransport, AsyncClient, Response
from scripts.storage_write_intent_inventory import cleanup_orphan_intents
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.asyncio(loop_scope="module")

SESSION_FACTORY_PATH = "backend.app.api.file_registration.AsyncSessionFactory"
ADMISSION_INSERT = b"INSERT INTO file_registration_operations"
COMPLETION_INSERT = b"INSERT INTO file_assets"
CLEANUP_FINISH_UPDATE = b"purged_at="
CONTENT = b"accepted document content"


class CommitFault(Enum):
    ACKNOWLEDGEMENT_LOST = auto()
    """PostgreSQL commits, then the connection drops before the client is told."""

    COMMIT_NEVER_ARRIVED = auto()
    """The connection drops before PostgreSQL receives COMMIT, so it rolls back."""

    COMMIT_STILL_IN_FLIGHT = auto()
    """The client loses its connection first; COMMIT reaches PostgreSQL later."""

    ACKNOWLEDGEMENT_WITHHELD = auto()
    """PostgreSQL commits, and the client keeps waiting for the answer."""


class CommitFaultProxy:
    """Forward PostgreSQL traffic, breaking the commits of selected transactions."""

    def __init__(self, host: str, port: int) -> None:
        self._upstream = (host, port)
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self.faults: list[CommitFault] = []
        self.insert_statement = ADMISSION_INSERT
        self.broken_commits = 0
        self.committed = asyncio.Event()
        self.release_commit = asyncio.Event()

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        return int(self._server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        assert self._server is not None
        self._server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        server_reader, server_writer = await asyncio.open_connection(*self._upstream)
        responses = asyncio.create_task(self._relay(server_reader, writer))
        try:
            sent = b""
            while data := await reader.read(65536):
                sent += data
                if self.faults and self.insert_statement in sent and b"COMMIT" in data:
                    responses.cancel()
                    with suppress(asyncio.CancelledError):
                        await responses
                    self.broken_commits += 1
                    await self._break(
                        self.faults.pop(0), data, server_reader, server_writer, writer
                    )
                    return
                server_writer.write(data)
                await server_writer.drain()
        except ConnectionError:
            pass
        finally:
            responses.cancel()
            writer.close()
            server_writer.close()
            self._tasks.discard(task)

    async def _break(
        self,
        fault: CommitFault,
        commit: bytes,
        server_reader: asyncio.StreamReader,
        server_writer: asyncio.StreamWriter,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        if fault is CommitFault.COMMIT_NEVER_ARRIVED:
            return
        if fault is CommitFault.COMMIT_STILL_IN_FLIGHT:
            client_writer.close()
            await self.release_commit.wait()
        server_writer.write(commit)
        await server_writer.drain()
        reply = b""
        while b"COMMIT\x00" not in reply:
            chunk = await server_reader.read(65536)
            assert chunk, "PostgreSQL closed the connection without confirming the commit."
            reply += chunk
        self.committed.set()
        if fault is CommitFault.ACKNOWLEDGEMENT_WITHHELD:
            await asyncio.Event().wait()

    @staticmethod
    async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(ConnectionError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        writer.close()


class RecordingStaging(LocalDurableStaging):
    """The real staging backend, remembering the key of each upload."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.root = root
        self.keys: list[str] = []

    async def stage(
        self,
        chunks: AsyncIterable[bytes],
        staging_key: str,
        max_size_bytes: int,
        after_publish: Callable[[StagedObject], Awaitable[None]] | None = None,
    ) -> StagedObject:
        self.keys.append(staging_key)
        return await super().stage(chunks, staging_key, max_size_bytes, after_publish)

    def content(self, staging_key: str) -> bytes | None:
        path = self.root / "ready" / staging_key
        return path.read_bytes() if path.exists() else None


@dataclass
class Registration:
    project_id: UUID
    settings: Settings
    staging: RecordingStaging
    storage: LocalStorageBackend
    proxy: CommitFaultProxy
    proxied_sessions: async_sessionmaker[AsyncSession]
    client: AsyncClient
    key: str = field(default_factory=lambda: f"commit-outcome-{uuid4()}")

    async def upload(self, content: bytes = CONTENT) -> Response:
        return await self.client.post(
            f"/projects/{self.project_id}/files",
            files={"upload": ("report.txt", content, "text/plain")},
            headers={"Idempotency-Key": self.key},
        )

    async def operations(self) -> list[FileRegistrationOperation]:
        async with AsyncSessionFactory() as session:
            return list(
                await session.scalars(
                    select(FileRegistrationOperation).where(
                        FileRegistrationOperation.project_id == self.project_id
                    )
                )
            )

    async def assets(self) -> list[FileAsset]:
        async with AsyncSessionFactory() as session:
            return list(
                await session.scalars(
                    select(FileAsset).where(FileAsset.project_id == self.project_id)
                )
            )

    async def ready_intent(self, staging_key: str) -> StorageWriteIntent:
        async with AsyncSessionFactory() as session:
            intent = await session.scalar(
                select(StorageWriteIntent).where(
                    StorageWriteIntent.object_key == staging_key,
                    StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
                )
            )
            assert intent is not None
            return intent

    def worker(self, sessions: async_sessionmaker[AsyncSession]) -> FileRegistrationWorker:
        return FileRegistrationWorker(
            session_factory=sessions,
            staging=self.staging,
            storage=self.storage,
            settings=self.settings,
            worker_id=f"commit-outcome-{uuid4()}",
        )

    async def assert_accepted(self, response: Response, staging_key: str) -> None:
        """Check that one operation exists, owns its content, and is what the client was told."""

        assert response.status_code == 202, response.text
        (operation,) = await self.operations()
        assert response.json()["id"] == str(operation.id)
        assert operation.status == FileRegistrationStatus.PENDING
        assert operation.staging_key == staging_key
        assert operation.sha256 == hashlib.sha256(CONTENT).hexdigest()
        assert self.staging.content(staging_key) == CONTENT
        intent = await self.ready_intent(staging_key)
        assert intent.state == StorageWriteIntentState.PUBLISHED
        assert intent.registration_operation_id == operation.id

    async def assert_worker_publishes_one_asset(self) -> None:
        result = await self.worker(AsyncSessionFactory).run_once()
        assert result.outcome == RegistrationWorkerOutcome.COMPLETED
        await self.assert_one_published_asset()

    async def assert_one_published_asset(self) -> None:
        (operation,) = await self.operations()
        assert operation.status == FileRegistrationStatus.COMPLETED
        (asset,) = await self.assets()
        assert asset.registration_operation_id == operation.id
        assert asset.status == FileAssetStatus.AVAILABLE
        stored = await self.storage.inspect(asset.storage_key)
        assert stored.sha256 == hashlib.sha256(CONTENT).hexdigest()


@pytest_asyncio.fixture(scope="module", loop_scope="module", autouse=True)
async def dispose_database_engine_after_module() -> AsyncGenerator[None, None]:
    yield
    await dispose_database_engine()


@pytest_asyncio.fixture(loop_scope="module")
async def registration(tmp_path: Path) -> AsyncGenerator[Registration, None]:
    settings = get_settings().model_copy(
        update={
            "storage_local_path": str(tmp_path / "storage"),
            "staging_local_path": str(tmp_path / "staging"),
            "registration_worker_lease_renewal_seconds": 3600,
        }
    )
    async with AsyncSessionFactory() as session, session.begin():
        workspace = Workspace(name=f"Commit Outcome Workspace {uuid4()}")
        project = Project(workspace=workspace, name="Commit Outcome Project")
        session.add_all([workspace, project])
        await session.flush()
        workspace_id, project_id = workspace.id, project.id

    url = make_url(settings.database_url.get_secret_value())
    assert url.host is not None and url.port is not None
    proxy = CommitFaultProxy(url.host, url.port)
    engine = create_async_engine(
        url.set(host="127.0.0.1", port=await proxy.start()), poolclass=NullPool
    )
    sessions = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    staging = RecordingStaging(tmp_path / "staging")

    async def proxied_session() -> AsyncGenerator[AsyncSession, None]:
        async with sessions() as session:
            yield session

    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db_session] = proxied_session
    app.dependency_overrides[require_project_writer] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_staging_backend] = lambda: staging
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            yield Registration(
                project_id=project_id,
                settings=settings,
                staging=staging,
                storage=LocalStorageBackend(tmp_path / "storage"),
                proxy=proxy,
                proxied_sessions=sessions,
                client=client,
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        await engine.dispose()
        await proxy.stop()
        async with AsyncSessionFactory() as session, session.begin():
            operation_ids = select(FileRegistrationOperation.id).where(
                FileRegistrationOperation.project_id == project_id
            )
            await session.execute(
                delete(StorageWriteIntent).where(
                    StorageWriteIntent.registration_operation_id.in_(operation_ids)
                    | StorageWriteIntent.object_key.in_(staging.keys)
                )
            )
            await session.execute(delete(FileAsset).where(FileAsset.project_id == project_id))
            await session.execute(
                delete(FileRegistrationOperation).where(
                    FileRegistrationOperation.project_id == project_id
                )
            )
            await session.execute(
                delete(RegistrationEvent).where(RegistrationEvent.project_id == project_id)
            )
            await session.execute(
                delete(IngestionBatch).where(IngestionBatch.project_id == project_id)
            )
            await session.execute(delete(Project).where(Project.id == project_id))
            await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest_asyncio.fixture(loop_scope="module")
async def unreachable_sessions() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Sessions for a database that refuses every connection."""

    async def refuse(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(refuse, "127.0.0.1", 0)
    url = make_url(get_settings().database_url.get_secret_value()).set(
        host="127.0.0.1", port=server.sockets[0].getsockname()[1]
    )
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        yield async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    finally:
        await engine.dispose()
        server.close()


async def wait_until_lock_is_contended(staging_key: str) -> None:
    """Wait until another session is queued behind the admission's staging lock."""

    lock_id = staging_lock_id(staging_key) & 0xFFFFFFFFFFFFFFFF
    query = text(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
        "AND classid::bigint = :high AND objid::bigint = :low"
    )
    async with asyncio.timeout(10), AsyncSessionFactory() as session:
        while not await session.scalar(query, {"high": lock_id >> 32, "low": lock_id & 0xFFFFFFFF}):
            await asyncio.sleep(0.02)


async def test_confirmed_commit_keeps_staged_content(registration: Registration) -> None:
    response = await registration.upload()

    assert registration.proxy.broken_commits == 0
    await registration.assert_accepted(response, registration.staging.keys[0])
    await registration.assert_worker_publishes_one_asset()


async def test_lost_acknowledgement_recovers_the_committed_registration(
    registration: Registration,
) -> None:
    registration.proxy.faults = [CommitFault.ACKNOWLEDGEMENT_LOST]

    response = await registration.upload()

    assert registration.proxy.broken_commits == 1
    await registration.assert_accepted(response, registration.staging.keys[0])
    await registration.assert_worker_publishes_one_asset()


async def test_rolled_back_commit_cleans_up_and_the_same_key_can_register_again(
    registration: Registration,
) -> None:
    registration.proxy.faults = [CommitFault.COMMIT_NEVER_ARRIVED]

    failed = await registration.upload()

    assert registration.proxy.broken_commits == 1
    assert failed.status_code == 500
    assert await registration.operations() == []
    abandoned_key = registration.staging.keys[0]
    assert registration.staging.content(abandoned_key) is None
    assert (await registration.ready_intent(abandoned_key)).state == StorageWriteIntentState.PURGED

    retried = await registration.upload()

    await registration.assert_accepted(retried, registration.staging.keys[1])
    await registration.assert_worker_publishes_one_asset()


async def test_reconciliation_waits_for_a_commit_that_is_still_in_flight(
    registration: Registration,
) -> None:
    registration.proxy.faults = [CommitFault.COMMIT_STILL_IN_FLIGHT]

    upload = asyncio.create_task(registration.upload())
    async with asyncio.timeout(10):
        while not registration.proxy.broken_commits:
            await asyncio.sleep(0.02)
    await wait_until_lock_is_contended(registration.staging.keys[0])
    assert await registration.operations() == []
    registration.proxy.release_commit.set()

    await registration.assert_accepted(await upload, registration.staging.keys[0])


async def test_commit_that_outlasts_the_outcome_check_keeps_content(
    registration: Registration,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.app.api.file_registration._OUTCOME_CHECK_TIMEOUT_SECONDS", 0.5, raising=False
    )
    registration.proxy.faults = [CommitFault.COMMIT_STILL_IN_FLIGHT]

    unknown = await registration.upload()

    accepted_key = registration.staging.keys[0]
    assert unknown.status_code == 503
    assert await registration.operations() == []
    assert registration.staging.content(accepted_key) == CONTENT

    registration.proxy.release_commit.set()
    async with asyncio.timeout(10):
        await registration.proxy.committed.wait()
    await registration.assert_accepted(await registration.upload(), accepted_key)
    await registration.assert_worker_publishes_one_asset()


async def test_unknown_outcome_keeps_content_and_a_retry_finds_the_registration(
    registration: Registration,
    unreachable_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registration.proxy.faults = [CommitFault.ACKNOWLEDGEMENT_LOST]
    with monkeypatch.context() as patch:
        patch.setattr(SESSION_FACTORY_PATH, unreachable_sessions, raising=False)
        unknown = await registration.upload()

    accepted_key = registration.staging.keys[0]
    assert unknown.status_code == 503
    assert int(unknown.headers["Retry-After"]) > 0
    assert registration.staging.content(accepted_key) == CONTENT

    retried = await registration.upload()

    await registration.assert_accepted(retried, accepted_key)
    assert registration.staging.content(registration.staging.keys[1]) is None
    await registration.assert_worker_publishes_one_asset()


async def test_repeated_unknown_outcomes_create_one_registration_and_lose_nothing(
    registration: Registration,
    unreachable_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registration.proxy.faults = [
        CommitFault.COMMIT_NEVER_ARRIVED,
        CommitFault.ACKNOWLEDGEMENT_LOST,
    ]
    with monkeypatch.context() as patch:
        patch.setattr(SESSION_FACTORY_PATH, unreachable_sessions, raising=False)
        responses = [await registration.upload(), await registration.upload()]

    abandoned_key, accepted_key = registration.staging.keys
    assert [response.status_code for response in responses] == [503, 503]
    assert registration.staging.content(abandoned_key) == CONTENT
    assert registration.staging.content(accepted_key) == CONTENT

    await registration.assert_accepted(await registration.upload(), accepted_key)

    # The upload that really rolled back stays reclaimable; the accepted one is not a candidate.
    cleanup = await cleanup_orphan_intents(
        AsyncSessionFactory,
        registration.settings,
        dry_run=False,
        minimum_age=timedelta(0),
    )
    assert abandoned_key in {identity.object_key for identity in cleanup.purged}
    assert registration.staging.content(abandoned_key) is None
    assert registration.staging.content(accepted_key) == CONTENT
    await registration.assert_worker_publishes_one_asset()


async def test_cancellation_during_commit_keeps_content(registration: Registration) -> None:
    registration.proxy.faults = [CommitFault.ACKNOWLEDGEMENT_WITHHELD]

    upload = asyncio.create_task(registration.upload())
    async with asyncio.timeout(10):
        await registration.proxy.committed.wait()
    upload.cancel()
    with pytest.raises(asyncio.CancelledError):
        await upload

    accepted_key = registration.staging.keys[0]
    assert registration.staging.content(accepted_key) == CONTENT
    await registration.assert_accepted(await registration.upload(), accepted_key)


async def test_worker_completion_with_lost_acknowledgement_creates_one_asset(
    registration: Registration,
) -> None:
    await registration.assert_accepted(await registration.upload(), registration.staging.keys[0])
    registration.proxy.insert_statement = COMPLETION_INSERT
    registration.proxy.faults = [CommitFault.ACKNOWLEDGEMENT_LOST]

    result = await registration.worker(registration.proxied_sessions).run_once()

    assert registration.proxy.broken_commits == 1
    assert result.outcome == RegistrationWorkerOutcome.LEASE_LOST
    await registration.assert_one_published_asset()
    idle = await registration.worker(AsyncSessionFactory).run_once()
    assert idle.outcome == RegistrationWorkerOutcome.NO_WORK
    await registration.assert_one_published_asset()


class WorkerCrash(BaseException):
    """Stands in for a killed process: no handler in the worker may absorb it."""


class CrashingStaging(RecordingStaging):
    """The real staging backend, with the process dying at one point of the cleanup."""

    def __init__(self, root: Path, crash_point: str) -> None:
        super().__init__(root)
        self._crash_point = crash_point

    async def delete_ready_with_intent(
        self,
        staging_key: str,
        before_delete: Callable[[], Awaitable[bool]],
        after_delete: Callable[[], Awaitable[None]],
    ) -> bool:
        if self._crash_point == "before_cleanup":
            raise WorkerCrash

        async def crash_after_begin() -> bool:
            await before_delete()
            raise WorkerCrash

        async def crash_before_finish() -> None:
            raise WorkerCrash

        if self._crash_point == "after_begin":
            return await super().delete_ready_with_intent(
                staging_key, crash_after_begin, after_delete
            )
        return await super().delete_ready_with_intent(
            staging_key, before_delete, crash_before_finish
        )


def staging_recovery(
    registration: Registration,
    sessions: async_sessionmaker[AsyncSession] = AsyncSessionFactory,
    batch_size: int = 50,
) -> RegistrationStagingRecovery:
    return RegistrationStagingRecovery(
        sessions, registration.staging, retry_seconds=300, batch_size=batch_size
    )


async def make_cleanup_due(staging_key: str, year: int = 2000) -> None:
    """Age one intent past the retry delay; the shared test database may hold other rows."""

    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(StorageWriteIntent)
            .where(
                StorageWriteIntent.object_key == staging_key,
                StorageWriteIntent.object_kind == StorageWriteIntentObjectKind.STAGING_READY,
            )
            .values(updated_at=datetime(year, 1, 1, tzinfo=UTC))
        )


async def complete_without_cleanup(registration: Registration) -> tuple[UUID, str]:
    """Commit a completion whose acknowledgement is lost, leaving its staged copy behind."""

    response = await registration.upload()
    staging_key = registration.staging.keys[-1]
    registration.proxy.insert_statement = COMPLETION_INSERT
    registration.proxy.faults = [CommitFault.ACKNOWLEDGEMENT_LOST]
    result = await registration.worker(registration.proxied_sessions).run_once()

    assert result.outcome == RegistrationWorkerOutcome.LEASE_LOST
    assert registration.staging.content(staging_key) == CONTENT
    intent = await registration.ready_intent(staging_key)
    assert intent.state == StorageWriteIntentState.PUBLISHED
    return UUID(response.json()["id"]), staging_key


async def assert_staging_purged(registration: Registration, staging_key: str) -> None:
    assert registration.staging.content(staging_key) is None
    intent = await registration.ready_intent(staging_key)
    assert intent.state == StorageWriteIntentState.PURGED
    assert intent.purged_at is not None


async def test_recovery_cleans_up_after_a_lost_completion_acknowledgement(
    registration: Registration,
) -> None:
    operation_id, staging_key = await complete_without_cleanup(registration)
    recovery = staging_recovery(registration)

    # A cleanup that has only just become due still belongs to the worker that completed it.
    assert operation_id not in (await recovery.run_once()).recovered
    assert registration.staging.content(staging_key) == CONTENT

    await make_cleanup_due(staging_key)
    assert operation_id in (await recovery.run_once()).recovered
    await assert_staging_purged(registration, staging_key)
    await registration.assert_one_published_asset()

    await make_cleanup_due(staging_key)
    repeated = await recovery.run_once()
    assert operation_id not in repeated.recovered + repeated.skipped + repeated.failed
    await registration.assert_one_published_asset()


@pytest.mark.parametrize("crash_point", ["before_cleanup", "after_begin", "after_delete"])
async def test_recovery_finishes_cleanup_after_a_worker_crash(
    registration: Registration, crash_point: str
) -> None:
    response = await registration.upload()
    operation_id = UUID(response.json()["id"])
    staging_key = registration.staging.keys[0]
    worker = FileRegistrationWorker(
        session_factory=AsyncSessionFactory,
        staging=CrashingStaging(registration.staging.root, crash_point),
        storage=registration.storage,
        settings=registration.settings,
        worker_id=f"crashing-{uuid4()}",
    )

    with pytest.raises(WorkerCrash):
        await worker.run_once()

    interrupted = await registration.ready_intent(staging_key)
    assert interrupted.state == (
        StorageWriteIntentState.PUBLISHED
        if crash_point == "before_cleanup"
        else StorageWriteIntentState.PURGE_PENDING
    )
    assert (registration.staging.content(staging_key) is None) == (crash_point == "after_delete")

    await make_cleanup_due(staging_key)
    assert operation_id in (await staging_recovery(registration).run_once()).recovered
    await assert_staging_purged(registration, staging_key)
    await registration.assert_one_published_asset()


async def test_failed_cleanup_is_reported_retried_later_and_does_not_block_others(
    registration: Registration, caplog: pytest.LogCaptureFixture
) -> None:
    failing_id, failing_key = await complete_without_cleanup(registration)
    registration.key = f"commit-outcome-{uuid4()}"
    healthy_id, healthy_key = await complete_without_cleanup(registration)
    await make_cleanup_due(failing_key, year=2000)
    await make_cleanup_due(healthy_key, year=2001)

    # The backend refuses to delete anything that is not a regular file.
    failing_path = registration.staging.root / "ready" / failing_key
    failing_path.unlink()
    failing_path.mkdir()
    async with AsyncSessionFactory() as session:
        before = await measure_staging_cleanup_backlog(session)

    recovery = staging_recovery(registration, batch_size=1)
    with caplog.at_level(logging.WARNING):
        first = await recovery.run_once()
    second = await recovery.run_once()

    assert first.failed == (failing_id,)
    assert second.recovered == (healthy_id,)
    await assert_staging_purged(registration, healthy_key)
    (record,) = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "registration_staging_cleanup_recovery_failed"
    ]
    assert record.operation_id == str(failing_id)
    failed_intent = await registration.ready_intent(failing_key)
    assert failed_intent.state == StorageWriteIntentState.PURGE_PENDING
    async with AsyncSessionFactory() as session:
        after = await measure_staging_cleanup_backlog(session)
    assert after.pending_count == before.pending_count - 1
    assert after.oldest_age_seconds is not None and after.oldest_age_seconds > 0

    # Every failure, not only the first, waits for the retry delay before the next attempt.
    for _ in range(2):
        waiting = await staging_recovery(registration).run_once()
        assert failing_id not in waiting.recovered + waiting.skipped + waiting.failed
        await make_cleanup_due(failing_key)
        assert failing_id in (await staging_recovery(registration).run_once()).failed

    failing_path.rmdir()
    await make_cleanup_due(failing_key)
    assert failing_id in (await staging_recovery(registration).run_once()).recovered
    await assert_staging_purged(registration, failing_key)


@pytest.mark.parametrize(
    ("fault", "state"),
    [
        (CommitFault.ACKNOWLEDGEMENT_LOST, StorageWriteIntentState.PURGED),
        (CommitFault.COMMIT_NEVER_ARRIVED, StorageWriteIntentState.PURGE_PENDING),
    ],
)
async def test_recovery_survives_an_unknown_outcome_of_its_own_commit(
    registration: Registration, fault: CommitFault, state: StorageWriteIntentState
) -> None:
    operation_id, staging_key = await complete_without_cleanup(registration)
    await make_cleanup_due(staging_key)
    registration.proxy.insert_statement = CLEANUP_FINISH_UPDATE
    registration.proxy.faults = [fault]

    interrupted = await staging_recovery(
        registration, registration.proxied_sessions, batch_size=1
    ).run_once()

    assert registration.proxy.faults == []
    assert interrupted.failed == (operation_id,)
    assert (await registration.ready_intent(staging_key)).state == state

    await make_cleanup_due(staging_key)
    await staging_recovery(registration).run_once()
    await assert_staging_purged(registration, staging_key)
    await registration.assert_one_published_asset()


async def test_recovery_ignores_a_completion_that_has_not_committed(
    registration: Registration,
) -> None:
    response = await registration.upload()
    operation_id = UUID(response.json()["id"])
    staging_key = registration.staging.keys[0]
    registration.proxy.insert_statement = COMPLETION_INSERT
    registration.proxy.faults = [CommitFault.COMMIT_STILL_IN_FLIGHT]

    # The worker's failure transition waits for the row lock of its own unfinished commit.
    working = asyncio.create_task(registration.worker(registration.proxied_sessions).run_once())
    try:
        async with asyncio.timeout(10):
            while not registration.proxy.broken_commits:
                await asyncio.sleep(0.02)
        early = await staging_recovery(registration).run_once()
        assert operation_id not in early.recovered + early.skipped + early.failed
        async with asyncio.timeout(10):
            assert not await delete_completed_registration_staging(
                AsyncSessionFactory, registration.staging, operation_id, staging_key
            )
        assert registration.staging.content(staging_key) == CONTENT
    finally:
        registration.proxy.release_commit.set()

    async with asyncio.timeout(10):
        assert (await working).outcome == RegistrationWorkerOutcome.LEASE_LOST
    await make_cleanup_due(staging_key)
    assert operation_id in (await staging_recovery(registration).run_once()).recovered
    await assert_staging_purged(registration, staging_key)
    await registration.assert_one_published_asset()


@pytest.mark.parametrize(
    "status",
    [status for status in FileRegistrationStatus if status not in ("completed", "discarded")],
)
async def test_recovery_never_deletes_content_of_an_incomplete_registration(
    registration: Registration, status: FileRegistrationStatus
) -> None:
    response = await registration.upload()
    operation_id = UUID(response.json()["id"])
    staging_key = registration.staging.keys[0]
    processing = status == FileRegistrationStatus.PROCESSING
    expired = func.clock_timestamp() - timedelta(hours=1)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            update(FileRegistrationOperation)
            .where(FileRegistrationOperation.id == operation_id)
            .values(
                status=status,
                scan_status="infected" if status == "quarantined" else "not_scanned",
                lease_owner="another-worker" if processing else None,
                lease_expires_at=expired if processing else None,
                next_attempt_at=expired if status == FileRegistrationStatus.RETRY_WAIT else None,
            )
        )
    await make_cleanup_due(staging_key)

    result = await staging_recovery(registration).run_once()

    assert operation_id not in result.recovered + result.skipped + result.failed
    # The recheck under the staging gate refuses too, should a stale claim ever get that far.
    assert not await delete_completed_registration_staging(
        AsyncSessionFactory, registration.staging, operation_id, staging_key
    )
    assert registration.staging.content(staging_key) == CONTENT
    intent = await registration.ready_intent(staging_key)
    assert intent.state == StorageWriteIntentState.PUBLISHED


async def test_concurrent_recoveries_handle_each_cleanup_once(registration: Registration) -> None:
    operation_id, staging_key = await complete_without_cleanup(registration)
    await make_cleanup_due(staging_key)

    results = await asyncio.gather(*(staging_recovery(registration).run_once() for _ in range(4)))

    handled = [
        handled_id
        for result in results
        for handled_id in result.recovered + result.skipped + result.failed
        if handled_id == operation_id
    ]
    assert handled == [operation_id]
    await assert_staging_purged(registration, staging_key)


async def test_running_worker_process_recovers_interrupted_cleanup(
    registration: Registration, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, staging_key = await complete_without_cleanup(registration)
    await make_cleanup_due(staging_key)

    class IdleWorker:
        async def run_once(self) -> None:
            """Leave registrations of other tests in the shared database alone."""

    monkeypatch.setattr(registration_worker, "get_settings", lambda: registration.settings)
    monkeypatch.setattr(registration_worker, "configure_logging", lambda _level: None)
    monkeypatch.setattr(
        registration_worker, "FileRegistrationWorker", lambda **_kwargs: IdleWorker()
    )

    running = asyncio.create_task(registration_worker.run_worker())
    try:
        async with asyncio.timeout(15):
            while (
                await registration.ready_intent(staging_key)
            ).state != StorageWriteIntentState.PURGED:
                assert not running.done()
                await asyncio.sleep(0.05)
    finally:
        if not running.done():
            signal.raise_signal(signal.SIGINT)
        async with asyncio.timeout(15):
            await running

    await assert_staging_purged(registration, staging_key)
    await registration.assert_one_published_asset()
