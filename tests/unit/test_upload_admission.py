import asyncio
import errno
from collections.abc import AsyncGenerator, Iterator
from tempfile import SpooledTemporaryFile
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core import disk_capacity
from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.transfer_admission import TransferSlots, TransferSlotsBusyError
from backend.app.main import app
from backend.app.models.enums import ProjectStatus, WorkspaceRole
from backend.app.models.user import User
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message

_BODY_CHUNK = b"x" * 65536
_BODY_CHUNKS = 4
_MIB = 1024 * 1024


async def _post_upload(
    project_id: object, *, root_path: str = "", headers: tuple[tuple[bytes, bytes], ...] = ()
) -> tuple[int, dict[bytes, bytes], int]:
    """Send an upload through the real app and report how much of its body was read."""

    path = f"{root_path}/projects/{project_id}/files"
    reads = 0
    started: list[Message] = []

    async def receive() -> Message:
        nonlocal reads
        reads += 1
        return {"type": "http.request", "body": _BODY_CHUNK, "more_body": reads < _BODY_CHUNKS}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            started.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": root_path,
            "query_string": b"",
            "headers": [
                (b"host", b"localhost"),
                (b"content-type", b"multipart/form-data; boundary=BOUNDARY"),
                (b"content-length", str(len(_BODY_CHUNK) * _BODY_CHUNKS).encode()),
                (b"idempotency-key", b"upload-admission"),
                *headers,
            ],
            "client": ("127.0.0.1", 1),
            "server": ("localhost", 80),
        },
        receive,
        send,
    )
    return started[0]["status"], dict(started[0]["headers"]), reads


@pytest.fixture
def signed_in_as(monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    """Authenticate as a workspace member whose role the test chooses."""

    role = Mock(return_value=WorkspaceRole.MEMBER)
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value.one_or_none = lambda: (uuid4(), role(), ProjectStatus.ACTIVE)

    async def override_auth_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield session

    user = User(id=uuid4(), email="member@example.test", password_hash="unused")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, get_auth_db_session, override_auth_db_session)
    yield role


@pytest.fixture
def one_upload_slot() -> Iterator[TransferSlots]:
    """Limit the app to a single upload that refuses others without a long wait."""

    original = app.state.upload_slots
    app.state.upload_slots = TransferSlots(1, wait_seconds=0.01)
    yield app.state.upload_slots
    app.state.upload_slots = original


@pytest.mark.asyncio
@pytest.mark.parametrize("root_path", ["", "/api"])
async def test_upload_without_credentials_is_rejected_before_its_body_is_read(
    root_path: str,
) -> None:
    status_code, headers, reads = await _post_upload(uuid4(), root_path=root_path)

    assert status_code == 401
    assert headers[b"www-authenticate"] == b"Bearer"
    assert reads == 0


@pytest.mark.asyncio
async def test_upload_by_a_viewer_is_rejected_before_its_body_is_read(signed_in_as: Mock) -> None:
    signed_in_as.return_value = WorkspaceRole.VIEWER

    status_code, _, reads = await _post_upload(uuid4())

    assert (status_code, reads) == (403, 0)


@pytest.mark.asyncio
async def test_upload_to_an_invalid_project_id_is_rejected_before_its_body_is_read(
    signed_in_as: Mock,
) -> None:
    status_code, _, reads = await _post_upload("not-a-uuid")

    assert (status_code, reads) == (422, 0)


@pytest.mark.asyncio
async def test_upload_by_a_writer_reads_the_body(signed_in_as: Mock) -> None:
    status_code, _, reads = await _post_upload(uuid4())

    # The body is not valid multipart content, so parsing it is what fails.
    assert status_code == 400
    assert reads > 0


@pytest.mark.asyncio
async def test_upload_is_refused_before_its_body_is_read_when_every_slot_is_busy(
    signed_in_as: Mock, one_upload_slot: TransferSlots
) -> None:
    async with one_upload_slot.hold():
        status_code, headers, reads = await _post_upload(uuid4())

    assert (status_code, reads) == (503, 0)
    assert int(headers[b"retry-after"]) > 0


@pytest.mark.asyncio
async def test_busy_slots_do_not_hide_an_authorization_failure(
    one_upload_slot: TransferSlots,
) -> None:
    async with one_upload_slot.hold():
        status_code, _, _ = await _post_upload(uuid4())

    assert status_code == 401


@pytest.mark.asyncio
async def test_waiting_upload_proceeds_when_a_slot_is_released() -> None:
    slots = TransferSlots(1, wait_seconds=5)
    admitted = asyncio.Event()

    async def waiting_upload() -> None:
        async with slots.hold():
            admitted.set()

    async with slots.hold():
        waiter = asyncio.create_task(waiting_upload())
        await asyncio.sleep(0.01)
        assert not admitted.is_set()

    await asyncio.wait_for(waiter, timeout=5)
    assert admitted.is_set()


@pytest.mark.asyncio
async def test_slot_is_released_when_an_upload_fails() -> None:
    slots = TransferSlots(1, wait_seconds=0.01)

    with pytest.raises(RuntimeError):
        async with slots.hold():
            raise RuntimeError("upload failed")

    async with slots.hold():
        with pytest.raises(TransferSlotsBusyError):
            async with slots.hold():
                pass


@pytest.mark.asyncio
async def test_one_user_cannot_hold_every_slot() -> None:
    slots = TransferSlots(3, per_user_limit=2, wait_seconds=0.01)

    async with slots.hold("busy"), slots.hold("busy"):
        with pytest.raises(TransferSlotsBusyError):
            async with slots.hold("busy"):
                pass
        async with slots.hold("other"):
            pass
    async with slots.hold("busy"):
        pass


@pytest.mark.asyncio
async def test_cancelled_transfer_returns_its_slot() -> None:
    slots = TransferSlots(1, wait_seconds=0.5)
    started = asyncio.Event()

    async def transfer() -> None:
        async with slots.hold("user"):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(transfer())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async with slots.hold("user"):
        pass


@pytest.mark.asyncio
async def test_upload_is_refused_before_its_body_is_read_when_a_volume_is_low(
    signed_in_as: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        disk_capacity, "measure_volume", lambda _: disk_capacity.VolumeSpace(_MIB, _MIB)
    )

    status_code, _, reads = await _post_upload(uuid4())

    assert (status_code, reads) == (507, 0)


@pytest.mark.asyncio
async def test_volume_that_fills_while_a_body_is_spooled_is_not_a_bad_request(
    signed_in_as: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full_volume(*_: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(SpooledTemporaryFile, "write", full_volume)
    monkeypatch.setattr(f"{__name__}._BODY_CHUNKS", 1)
    head = b'--BOUNDARY\r\nContent-Disposition: form-data; name="upload"; filename="a.txt"\r\n\r\n'
    monkeypatch.setattr(f"{__name__}._BODY_CHUNK", head + b"content\r\n--BOUNDARY--\r\n")

    status_code, _, reads = await _post_upload(uuid4())

    assert reads == 1
    assert status_code == 507
