"""Every route that sends a stored file must hold a download slot until it is sent."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

import pytest
from backend.app.core.auth import create_access_token
from backend.app.core.request_paths import is_download_request
from backend.app.core.temporary_download import TemporaryFileResponse
from backend.app.core.transfer_admission import (
    DownloadAdmissionMiddleware,
    TransferSlots,
    TransferSlotsBusyError,
)
from backend.app.main import app
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.types import Message, Receive, Scope, Send

ARCHIVE = (
    "/projects/1/reconstruction-projects/2/jobs/3/generated-revisions/4/archive",
    "/projects/1/reconstruction-projects/2/jobs/3/output-packages/4/archive",
)


def _scope(path: str, *, method: str = "GET", token: str | None = None) -> Scope:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": method,
        "path": path,
        "root_path": "",
        "headers": [(b"authorization", f"Bearer {token}".encode())] if token else [],
        "client": ("192.0.2.1", 1),
    }


def test_every_route_that_sends_a_file_is_admitted() -> None:
    file_routes = [
        context.path
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute)
        and isinstance(context.response_class, type)
        and issubclass(context.response_class, FileResponse)
    ]

    assert len(file_routes) == 7
    assert [path for path in file_routes if not is_download_request(_scope(path or ""))] == []


@pytest.mark.parametrize("path", ARCHIVE)
def test_archives_are_downloads_also_behind_the_proxy(path: str) -> None:
    assert is_download_request({**_scope(f"/api{path}"), "root_path": "/api"})
    assert not is_download_request(_scope(path, method="POST"))
    assert not is_download_request(_scope(path.removesuffix("/archive")))


async def _receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


@pytest.mark.parametrize("path", ["/files/1/content", *ARCHIVE])
@pytest.mark.parametrize("ending", ["completes", "raises", "is cancelled", "disconnects"])
async def test_the_slot_and_the_copy_are_released_however_a_download_ends(
    path: str, ending: str
) -> None:
    slots = TransferSlots(1, wait_seconds=0.01)
    directory = TemporaryDirectory()
    copy = Path(directory.name) / "copy"
    copy.write_bytes(b"x" * 200_000)
    sending = asyncio.Event()

    async def route(scope: Scope, receive: Receive, send: Send) -> None:
        await TemporaryFileResponse(copy, directory=directory)(scope, receive, send)

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            return
        sending.set()
        if ending == "raises":
            raise RuntimeError("the send failed")
        if ending == "disconnects":
            raise OSError("the client is gone")
        if ending == "is cancelled":
            await asyncio.Event().wait()

    middleware = DownloadAdmissionMiddleware(route, slots=slots)
    scope = _scope(path, token=create_access_token(uuid4()))
    # As uvicorn reports it, so that the response does not watch for the disconnect itself.
    scope["asgi"] = {"version": "3.0", "spec_version": "2.4"}
    download = asyncio.create_task(middleware(scope, _receive, send))
    await asyncio.wait_for(sending.wait(), timeout=5)
    if ending == "is cancelled":
        with pytest.raises(TransferSlotsBusyError):
            async with slots.hold("another user"):
                pass
        download.cancel()
    await asyncio.wait({download}, timeout=5)

    assert download.done()
    assert download.cancelled() or (download.exception() is None) == (ending == "completes")
    assert slots.in_use == 0
    assert not Path(directory.name).exists()


async def test_archives_and_files_share_the_limits() -> None:
    slots = TransferSlots(3, per_user_limit=2, wait_seconds=0.01)
    release = asyncio.Event()
    first, second = (create_access_token(uuid4()) for _ in range(2))

    async def route(_scope: Scope, _receive: Receive, send: Send) -> None:
        await release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = DownloadAdmissionMiddleware(route, slots=slots)

    async def request(path: str, token: str) -> int:
        messages: list[Any] = []

        async def send(message: Message) -> None:
            messages.append(message)

        await middleware(_scope(path, token=token), _receive, send)
        return int(messages[0]["status"])

    running = [
        asyncio.create_task(request(path, first)) for path in ("/files/1/content", ARCHIVE[0])
    ]
    await asyncio.sleep(0)
    assert await request(ARCHIVE[1], first) == 503
    running.append(asyncio.create_task(request(ARCHIVE[1], second)))
    await asyncio.sleep(0)
    assert slots.in_use == 3
    assert await request("/files/2/content", create_access_token(uuid4())) == 503

    release.set()
    assert await asyncio.gather(*running) == [200, 200, 200]
    assert slots.in_use == 0
