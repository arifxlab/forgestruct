"""Downloads of files and of reconstruction archives, sent to clients that read slowly."""

import asyncio
import hashlib
import tempfile
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from backend.app.api import reconstruction as reconstruction_api
from backend.app.core.auth import create_access_token, get_auth_db_session
from backend.app.core.config import get_settings
from backend.app.core.transfer_admission import DownloadAdmissionMiddleware, TransferSlots
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import ProcessingOperationType, WorkspaceRole
from backend.app.models.user import User
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services.reconstruction_packaging_service import (
    create_reconstruction_output_package,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool
from starlette.types import ASGIApp, Message, Scope
from tests.integration.stored_files import store_file
from tests.integration.test_paused_worker_fencing_integration import (
    admit_job_operation,
    claim,
    pass_generated_validation,
)
from tests.integration.test_project_deletion_integration import make_generation_ready_job
from tests.integration.test_reconstruction_workflow_integration import (  # noqa: F401
    reconstruction_session,
)

FILE_CONTENT = bytes(range(256)) * 4096  # 1 MiB


@dataclass
class Downloads:
    file: str
    revision: str
    package: str
    sha256: dict[str, str]
    owner: UUID
    member: UUID
    outsider: UUID
    pool: AsyncAdaptedQueuePool
    slots: TransferSlots
    temporary: Path

    @property
    def paths(self) -> tuple[str, str, str]:
        return self.file, self.revision, self.package


@pytest_asyncio.fixture
async def downloads(
    reconstruction_session: AsyncSession,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[Downloads, None]:
    project, job, _asset, storage, settings = await make_generation_ready_job(
        reconstruction_session, tmp_path
    )
    bind = reconstruction_session.bind
    assert isinstance(bind, AsyncEngine)
    factory = async_sessionmaker(bind, expire_on_commit=False)
    await pass_generated_validation(factory, job.id, settings)
    operation_id = await admit_job_operation(
        factory,
        project_id=project.id,
        job_id=job.id,
        operation_type=ProcessingOperationType.RECONSTRUCTION_PACKAGING,
    )
    package = await create_reconstruction_output_package(
        factory, await claim(factory, "packager", operation_id), settings=settings
    )
    source = tmp_path / "large.bin"
    source.write_bytes(FILE_CONTENT)
    member, outsider = (
        User(id=uuid4(), email=f"{uuid4()}@example.test", password_hash="unused") for _ in range(2)
    )
    async with factory() as session:
        asset = await store_file(
            session,
            storage,
            source,
            project_id=project.id,
            original_filename="large.bin",
            declared_media_type="application/octet-stream",
        )
        owner = await session.scalar(
            select(WorkspaceMembership.user_id).where(
                WorkspaceMembership.workspace_id == project.workspace_id
            )
        )
        assert owner is not None
        session.add_all([member, outsider])
        await session.flush()
        session.add(
            WorkspaceMembership(
                workspace_id=project.workspace_id, user_id=member.id, role=WorkspaceRole.VIEWER
            )
        )
        await session.commit()

    # A real pool, unlike that of the fixture, shows who still holds a connection.
    async with factory() as session:
        schema = await session.scalar(select(func.current_schema()))
    engine = create_async_engine(
        get_settings().database_url.get_secret_value(),
        connect_args={"server_settings": {"search_path": schema}},
    )
    pooled = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    assert isinstance(engine.pool, AsyncAdaptedQueuePool)

    async def session_from_pool() -> AsyncGenerator[AsyncSession, None]:
        async with pooled() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db_session, session_from_pool)
    monkeypatch.setitem(app.dependency_overrides, get_auth_db_session, session_from_pool)
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    monkeypatch.setattr(reconstruction_api, "AsyncSessionFactory", pooled)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))

    slots = TransferSlots(3, per_user_limit=2, wait_seconds=0.2)
    if app.middleware_stack is None:
        app.middleware_stack = app.build_middleware_stack()
    layer: ASGIApp = app.middleware_stack
    while not isinstance(layer, DownloadAdmissionMiddleware):
        layer = layer.app  # type: ignore[attr-defined]
    monkeypatch.setattr(layer, "slots", slots)

    jobs = f"/projects/{project.id}/reconstruction-projects/{job.reconstruction_project_id}/jobs"
    revision = f"{jobs}/{job.id}/generated-revisions/{package.generated_project_revision_id}"
    paths = (
        f"/files/{asset.id}/content",
        f"{revision}/archive",
        f"{jobs}/{job.id}/output-packages/{package.id}/archive",
    )
    try:
        yield Downloads(
            *paths,
            sha256={
                paths[0]: hashlib.sha256(FILE_CONTENT).hexdigest(),
                paths[1]: package.package_manifest["lineage"]["generated_archive_sha256"],
                paths[2]: package.package_sha256,
            },
            owner=owner,
            member=member.id,
            outsider=outsider.id,
            pool=engine.pool,
            slots=slots,
            temporary=temporary,
        )
    finally:
        await engine.dispose()


@dataclass
class SlowClient:
    """Accepts the headers of a response, and its body only once the test allows it."""

    path: str
    user_id: UUID
    status: int = 0
    body: bytearray = field(default_factory=bytearray)
    headers: dict[bytes, bytes] = field(default_factory=dict)
    answered: asyncio.Event = field(default_factory=asyncio.Event)
    reading: asyncio.Event = field(default_factory=asyncio.Event)
    is_gone: bool = False

    async def _send(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.headers = dict(message["headers"])
            self.answered.set()
            return
        await self.reading.wait()
        if self.is_gone:
            raise OSError("The client disconnected.")
        self.body += message.get("body", b"")

    async def download(self) -> None:
        async def receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        token = create_access_token(self.user_id)
        scope: Scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": self.path,
            "raw_path": self.path.encode(),
            "root_path": "",
            "query_string": b"",
            "headers": [
                (b"host", b"localhost"),
                (b"authorization", f"Bearer {token}".encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("localhost", 80),
        }
        await app(scope, receive, self._send)


async def _start(path: str, user_id: UUID) -> tuple[SlowClient, asyncio.Task[None]]:
    client = SlowClient(path, user_id)
    task = asyncio.create_task(client.download())
    await asyncio.wait_for(client.answered.wait(), timeout=30)
    return client, task


async def _fetch(path: str, user_id: UUID) -> SlowClient:
    client = SlowClient(path, user_id)
    client.reading.set()
    await client.download()
    return client


async def test_slow_downloads_share_the_limits_and_hold_no_database_connection(
    downloads: Downloads,
) -> None:
    held = [
        await _start(downloads.file, downloads.owner),
        await _start(downloads.package, downloads.owner),
    ]
    refused = [await _fetch(path, downloads.owner) for path in downloads.paths]
    assert [client.status for client in refused] == [503, 503, 503]
    assert refused[0].headers[b"retry-after"] == b"30"

    held.append(await _start(downloads.revision, downloads.member))
    assert (await _fetch(downloads.file, downloads.member)).status == 503
    assert downloads.slots.in_use == 3
    assert downloads.pool.checkedout() == 0
    assert len(list(downloads.temporary.iterdir())) == 3

    for client, _ in held:
        client.reading.set()
    await asyncio.gather(*(task for _, task in held))
    for client, _ in held:
        assert client.status == 200
        assert hashlib.sha256(client.body).hexdigest() == downloads.sha256[client.path]
    assert downloads.slots.in_use == 0
    assert list(downloads.temporary.iterdir()) == []


@pytest.mark.parametrize("ending", ["cancelled", "disconnected"])
async def test_an_interrupted_archive_download_returns_its_slot_and_its_space(
    downloads: Downloads, ending: str
) -> None:
    for path in downloads.paths:
        client, task = await _start(path, downloads.owner)
        assert downloads.slots.in_use == 1
        if ending == "cancelled":
            task.cancel()
        else:
            client.is_gone = True
            client.reading.set()
        await asyncio.wait({task}, timeout=30)

        assert task.done()
        assert downloads.slots.in_use == 0
        assert downloads.pool.checkedout() == 0
        assert list(downloads.temporary.iterdir()) == []


async def test_archives_stay_invisible_to_other_tenants_and_a_damaged_one_is_not_sent(
    downloads: Downloads, tmp_path: Path
) -> None:
    for path in downloads.paths:
        assert (await _fetch(path, downloads.outsider)).status == 404

    for stored in (tmp_path / "storage").rglob("*"):
        if stored.is_file():
            content = bytearray(stored.read_bytes())
            content[len(content) // 2] ^= 1
            stored.write_bytes(content)
    for path in downloads.paths:
        client = SlowClient(path, downloads.owner)
        client.reading.set()
        await asyncio.wait({asyncio.create_task(client.download())})
        assert client.status in {409, 500}
    assert downloads.slots.in_use == 0
    assert list(downloads.temporary.iterdir()) == []
