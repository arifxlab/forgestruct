"""Download large files through the real reverse proxy with clients that read slowly.

Run it inside the API container of a disposable Compose stack with APP_ENV=testing:

    docker compose exec -T api python -m scripts.verify_proxy_downloads

It adds two users, a project and one stored file to the database of that stack.
"""

import asyncio
import hashlib
import os
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from backend.app.core.auth import create_access_token
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import (
    FileAssetStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.storage.factory import create_storage_backend_for

PROXY_HOST, PROXY_PORT = "web", 8080
# Larger than the 32 MiB temporary volume of the proxy and than all socket buffers on the way.
FILE_BYTES = 48 * 1024 * 1024
BLOCK_BYTES = 64 * 1024
# The proxy drops a client that accepts nothing for 60 seconds.
STALLED_CLIENT_SECONDS = 150


class CheckFailedError(RuntimeError):
    """Raised when the deployment does not behave as documented."""


def check(name: str, passed: bool, observed: object) -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {name}: {observed}", flush=True)
    if not passed:
        raise CheckFailedError(name)


@dataclass
class Download:
    """One response whose body is read only as fast as the caller asks."""

    status: int
    length: int
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter

    async def read(self, *, bytes_per_second: int | None = None) -> str:
        """Read the rest of the body and return its SHA-256."""

        digest = hashlib.sha256()
        received = 0
        started = time.monotonic()
        while received < self.length:
            block = await self.reader.read(BLOCK_BYTES)
            if not block:
                raise CheckFailedError(f"body ended after {received} of {self.length} bytes")
            digest.update(block)
            received += len(block)
            if bytes_per_second:
                ahead = received / bytes_per_second - (time.monotonic() - started)
                await asyncio.sleep(max(0.0, ahead))
        self.abort()
        return digest.hexdigest()

    def abort(self) -> None:
        self.writer.transport.abort()


async def open_download(path: str, user_id: UUID) -> Download:
    # A small receive buffer, so that a client that stops reading is felt by the proxy.
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, BLOCK_BYTES)
    connection.setblocking(False)
    address = await asyncio.to_thread(socket.gethostbyname, PROXY_HOST)
    await asyncio.get_running_loop().sock_connect(connection, (address, PROXY_PORT))
    reader, writer = await asyncio.open_connection(sock=connection, limit=BLOCK_BYTES)
    writer.write(
        f"GET /api{path} HTTP/1.1\r\n"
        f"Host: {PROXY_HOST}\r\n"
        f"Authorization: Bearer {create_access_token(user_id)}\r\n"
        "Connection: close\r\n\r\n".encode()
    )
    head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=60)).decode()
    status_line, *header_lines = head.split("\r\n")
    headers = {
        name.lower(): value.strip()
        for name, _, value in (line.partition(":") for line in header_lines if line)
    }
    length = int(headers.get("content-length", 0))
    return Download(int(status_line.split()[1]), length, reader, writer)


async def prepare(settings: Settings) -> tuple[str, str, UUID, UUID]:
    """Store one large file and return its path, its hash and two members who may read it."""

    first, second = (
        User(id=uuid4(), email=f"proxy-{uuid4()}@example.test", password_hash="unused")
        for _ in range(2)
    )
    workspace = Workspace(id=uuid4(), name="Proxy downloads")
    project = Project(id=uuid4(), workspace_id=workspace.id, name="Proxy downloads")
    storage_key = str(uuid4())
    content = os.urandom(FILE_BYTES)
    sha256 = hashlib.sha256(content).hexdigest()
    with TemporaryDirectory() as directory:
        source = Path(directory) / "large.bin"
        source.write_bytes(content)
        await create_storage_backend_for("local", settings).store(source, storage_key)
    asset = FileAsset(
        id=uuid4(),
        project_id=project.id,
        original_filename="large.bin",
        size_bytes=FILE_BYTES,
        sha256=sha256,
        storage_backend="local",
        storage_key=storage_key,
        status=FileAssetStatus.AVAILABLE,
    )
    async with AsyncSessionFactory() as session, session.begin():
        session.add_all([first, second, workspace])
        await session.flush()
        session.add(project)
        session.add_all(
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.VIEWER
            )
            for user in (first, second)
        )
        await session.flush()
        session.add(asset)
        await session.flush()
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=storage_key,
                size_bytes=FILE_BYTES,
                file_asset_id=asset.id,
                state=StorageWriteIntentState.PUBLISHED,
            )
        )
    return f"/files/{asset.id}/content", sha256, first.id, second.id


async def verify(settings: Settings) -> None:
    path, sha256, busy, other = await prepare(settings)
    limit = settings.api_max_concurrent_downloads_per_user

    async def fill() -> list[Download]:
        held = [await open_download(path, busy) for _ in range(limit)]
        check(f"{limit} downloads start", all(item.status == 200 for item in held), limit)
        return held

    async def refused() -> None:
        extra = await open_download(path, busy)
        extra.abort()
        check("one more is refused while they are slow", extra.status == 503, extra.status)

    async def admitted_again(within_seconds: float, reason: str) -> None:
        started = time.monotonic()
        while True:
            download = await open_download(path, busy)
            elapsed = time.monotonic() - started
            if download.status == 200:
                break
            download.abort()
            if elapsed > within_seconds:
                break
        check(
            f"slots return after clients {reason}",
            download.status == 200 and elapsed <= within_seconds,
            f"{elapsed:.0f} s",
        )
        check("that download is intact", await download.read() == sha256, sha256[:12])

    held = await fill()
    started = time.monotonic()
    _, whole = await asyncio.gather(refused(), (await open_download(path, other)).read())
    check("another user downloads the file meanwhile", whole == sha256, sha256[:12])
    hashes = await asyncio.gather(*(item.read(bytes_per_second=8 * 1024 * 1024) for item in held))
    check(
        "every slow download is complete and intact",
        set(hashes) == {sha256},
        f"{time.monotonic() - started:.0f} s",
    )

    for reason, end, within_seconds in _ENDINGS:
        held = await fill()
        await refused()
        for item in held:
            end(item)
        await admitted_again(within_seconds, reason)
        for item in held:
            item.abort()


_ENDINGS: tuple[tuple[str, Callable[[Download], None], float], ...] = (
    ("disconnect", Download.abort, 20),
    ("stop reading", lambda _: None, STALLED_CLIENT_SECONDS),
)


async def main() -> None:
    settings = get_settings()
    if settings.app_env != "testing":
        raise SystemExit("Refusing to add test data: APP_ENV is not testing.")
    try:
        await verify(settings)
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except CheckFailedError as error:
        sys.exit(f"Proxy download check failed: {error}")
