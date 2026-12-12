import asyncio
from collections.abc import AsyncIterable

import pytest
from backend.app.staging.exceptions import (
    InvalidStagingChunkError,
    InvalidStagingKeyError,
    StagingBackendError,
    StagingObjectAlreadyExistsError,
    StagingObjectNotFoundError,
    StagingUploadTooLargeError,
)
from backend.app.staging.local import LocalDurableStaging

STAGING_KEY = "12345678-1234-5678-1234-567812345678"
CONTENT = b"ForgeStruct durable staging test"


@pytest.fixture
def staging(tmp_path) -> LocalDurableStaging:
    return LocalDurableStaging(tmp_path / "staging")


async def byte_chunks(*chunks: bytes) -> AsyncIterable[bytes]:
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_stage_publishes_complete_object(staging, tmp_path) -> None:
    result = await staging.stage(
        byte_chunks(b"ForgeStruct ", b"durable staging test"),
        STAGING_KEY,
        1024,
    )

    assert result.staging_key == STAGING_KEY
    assert result.size_bytes == len(CONTENT)
    ready_path = staging._ready / STAGING_KEY
    assert ready_path.is_file()
    assert ready_path.read_bytes() == CONTENT
    assert not hasattr(result, "path")


@pytest.mark.asyncio
async def test_stage_calculates_sha256(staging) -> None:
    import hashlib

    result = await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    assert result.sha256 == hashlib.sha256(CONTENT).hexdigest()


@pytest.mark.asyncio
async def test_stage_creates_staging_directories(staging, tmp_path) -> None:
    await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    assert (tmp_path / "staging" / "incoming").is_dir()
    assert (tmp_path / "staging" / "ready").is_dir()


@pytest.mark.asyncio
async def test_stage_rejects_staging_root_that_is_a_file(tmp_path) -> None:
    root = tmp_path / "staging"
    root.write_text("not a directory", encoding="utf-8")
    staging = LocalDurableStaging(root)

    with pytest.raises(StagingBackendError, match="Unable to initialize"):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            1024,
        )


@pytest.mark.asyncio
async def test_stage_rejects_staging_root_replaced_with_symlink(
    tmp_path,
) -> None:
    root = tmp_path / "staging"
    external_directory = tmp_path / "external"
    external_directory.mkdir()
    staging = LocalDurableStaging(root)
    # Replace the resolved root after adapter construction.
    root.mkdir()
    root.rmdir()
    try:
        root.symlink_to(external_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="real directory"):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            1024,
        )

    assert not (external_directory / "incoming").exists()


@pytest.mark.asyncio
async def test_stage_does_not_create_directories_during_initialization(
    tmp_path,
) -> None:
    root = tmp_path / "staging"
    LocalDurableStaging(root)

    assert not root.exists()


@pytest.mark.asyncio
async def test_stage_rejects_existing_ready_object(staging) -> None:
    await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    with pytest.raises(StagingObjectAlreadyExistsError):
        await staging.stage(
            byte_chunks(b"different content"),
            STAGING_KEY,
            1024,
        )

    result = await staging.inspect(STAGING_KEY)
    assert result.size_bytes == len(CONTENT)


@pytest.mark.asyncio
async def test_stage_rejects_existing_incoming_file(staging) -> None:
    incoming = staging._incoming / f"{STAGING_KEY}.part"
    incoming.parent.mkdir(parents=True)
    incoming.write_bytes(b"incomplete upload")

    with pytest.raises(StagingObjectAlreadyExistsError):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            1024,
        )

    assert incoming.read_bytes() == b"incomplete upload"


@pytest.mark.asyncio
async def test_stage_rejects_oversized_upload(staging) -> None:
    with pytest.raises(StagingUploadTooLargeError):
        await staging.stage(
            byte_chunks(b"1234", b"5678"),
            STAGING_KEY,
            5,
        )

    assert not (staging._ready / STAGING_KEY).exists()
    assert not (staging._incoming / f"{STAGING_KEY}.part").exists()


@pytest.mark.asyncio
async def test_stage_rejects_invalid_chunks(staging) -> None:
    async def invalid_chunks():
        yield "not bytes"

    with pytest.raises(InvalidStagingChunkError):
        await staging.stage(
            invalid_chunks(),
            STAGING_KEY,
            1024,
        )

    assert not (staging._ready / STAGING_KEY).exists()
    assert not (staging._incoming / f"{STAGING_KEY}.part").exists()


@pytest.mark.asyncio
async def test_stage_rejects_non_positive_size_limit(staging) -> None:
    with pytest.raises(ValueError, match="positive"):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            0,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "staging_key",
    [
        "../outside.txt",
        "../../etc/passwd",
        "C:\\Windows\\system.ini",
        "/etc/passwd",
        "",
        "not-a-uuid",
        "12345678123456781234567812345678",
    ],
)
async def test_stage_rejects_invalid_keys(staging, staging_key: str) -> None:
    with pytest.raises(InvalidStagingKeyError):
        await staging.stage(
            byte_chunks(CONTENT),
            staging_key,
            1024,
        )


@pytest.mark.asyncio
async def test_inspect_verifies_actual_content(staging) -> None:
    await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    metadata = await staging.inspect(STAGING_KEY)

    assert metadata.staging_key == STAGING_KEY
    assert metadata.size_bytes == len(CONTENT)

    import hashlib

    assert metadata.sha256 == hashlib.sha256(CONTENT).hexdigest()


@pytest.mark.asyncio
async def test_inspect_detects_modified_content(staging) -> None:
    result = await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    (staging._ready / STAGING_KEY).write_bytes(b"modified content")

    metadata = await staging.inspect(STAGING_KEY)

    assert metadata.size_bytes == len(b"modified content")
    assert metadata.sha256 != result.sha256


@pytest.mark.asyncio
async def test_inspect_rejects_missing_object(staging) -> None:
    with pytest.raises(StagingObjectNotFoundError):
        await staging.inspect(STAGING_KEY)


@pytest.mark.asyncio
async def test_consume_ready_scopes_ready_path_access(staging) -> None:
    result = await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    async with staging.consume_ready(STAGING_KEY) as ready_path:
        assert ready_path == staging._ready / result.staging_key
        assert ready_path.read_bytes() == CONTENT


@pytest.mark.asyncio
async def test_consume_ready_rejects_missing_object(staging) -> None:
    with pytest.raises(StagingObjectNotFoundError):
        async with staging.consume_ready(STAGING_KEY):
            pytest.fail("Missing ready objects must not be yielded.")


@pytest.mark.asyncio
async def test_delete_ready_removes_object(staging) -> None:
    await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )

    await staging.delete_ready(STAGING_KEY)

    assert not (staging._ready / STAGING_KEY).exists()


@pytest.mark.asyncio
async def test_delete_ready_is_idempotent(staging) -> None:
    await staging.delete_ready(STAGING_KEY)
    await staging.delete_ready(STAGING_KEY)


@pytest.mark.asyncio
async def test_ready_deletion_waits_for_scoped_consumption(staging) -> None:
    await staging.stage(byte_chunks(CONTENT), STAGING_KEY, 1024)

    async with staging.consume_ready(STAGING_KEY) as ready_path:
        deletion = asyncio.create_task(staging.delete_ready(STAGING_KEY))
        await asyncio.sleep(0.05)
        assert not deletion.done()
        assert ready_path.read_bytes() == CONTENT

    await deletion
    assert not (staging._ready / STAGING_KEY).exists()


@pytest.mark.asyncio
async def test_concurrent_delete_ready_is_idempotent(
    staging,
) -> None:
    await staging.stage(
        byte_chunks(CONTENT),
        STAGING_KEY,
        1024,
    )
    await asyncio.gather(
        staging.delete_ready(STAGING_KEY),
        staging.delete_ready(STAGING_KEY),
    )
    assert not (staging._ready / STAGING_KEY).exists()


@pytest.mark.asyncio
async def test_delete_incoming_removes_incomplete_file(staging) -> None:
    incoming = staging._incoming / f"{STAGING_KEY}.part"
    incoming.parent.mkdir(parents=True)
    incoming.write_bytes(b"incomplete")

    await staging.delete_incoming(STAGING_KEY)

    assert not incoming.exists()


@pytest.mark.asyncio
async def test_delete_incoming_is_idempotent(staging) -> None:
    await staging.delete_incoming(STAGING_KEY)
    await staging.delete_incoming(STAGING_KEY)


@pytest.mark.asyncio
async def test_consume_ready_rejects_symlink(staging, tmp_path) -> None:
    ready = staging._ready / STAGING_KEY
    ready.parent.mkdir(parents=True)

    external_file = tmp_path / "external.txt"
    external_file.write_bytes(CONTENT)

    try:
        ready.symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="regular file"):
        async with staging.consume_ready(STAGING_KEY):
            pytest.fail("A symlink must not be yielded as a ready object.")


@pytest.mark.asyncio
async def test_delete_ready_rejects_symlink(staging, tmp_path) -> None:
    ready = staging._ready / STAGING_KEY
    ready.parent.mkdir(parents=True)

    external_file = tmp_path / "external.txt"
    external_file.write_bytes(CONTENT)

    try:
        ready.symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="regular file"):
        await staging.delete_ready(STAGING_KEY)

    assert external_file.read_bytes() == CONTENT


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation",
    ["inspect", "delete_ready", "delete_incoming"],
)
async def test_lifecycle_operations_reject_replaced_root_symlink(
    staging,
    tmp_path,
    operation: str,
) -> None:
    root = staging._root
    root.mkdir()
    (root / "incoming").mkdir()
    (root / "ready").mkdir()
    (root / "incoming" / f"{STAGING_KEY}.part").write_bytes(b"incoming")
    (root / "ready" / STAGING_KEY).write_bytes(CONTENT)

    external_directory = tmp_path / "external"
    external_directory.mkdir()
    (external_directory / "incoming").mkdir()
    (external_directory / "ready").mkdir()
    external_incoming = external_directory / "incoming" / f"{STAGING_KEY}.part"
    external_ready = external_directory / "ready" / STAGING_KEY
    external_incoming.write_bytes(b"outside incoming")
    external_ready.write_bytes(b"outside ready")

    (root / "incoming" / f"{STAGING_KEY}.part").unlink()
    (root / "ready" / STAGING_KEY).unlink()
    (root / "incoming").rmdir()
    (root / "ready").rmdir()
    root.rmdir()
    # On Windows, symlink creation may require elevated privileges.
    try:
        root.symlink_to(external_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="real directory"):
        await getattr(staging, operation)(STAGING_KEY)

    assert external_incoming.read_bytes() == b"outside incoming"
    assert external_ready.read_bytes() == b"outside ready"


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["inspect", "consume_ready", "delete_ready"])
async def test_ready_directory_symlink_is_rejected(
    staging,
    tmp_path,
    operation: str,
) -> None:
    staging._root.mkdir()
    staging._incoming.mkdir()
    external_directory = tmp_path / "external-ready"
    external_directory.mkdir()
    external_ready = external_directory / STAGING_KEY
    external_ready.write_bytes(CONTENT)

    try:
        staging._ready.symlink_to(external_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="Ready staging path must be a real directory"):
        if operation == "consume_ready":
            async with staging.consume_ready(STAGING_KEY):
                pytest.fail("A replaced ready directory must not be consumed.")
        else:
            await getattr(staging, operation)(STAGING_KEY)

    assert external_ready.read_bytes() == CONTENT


@pytest.mark.asyncio
async def test_delete_incoming_rejects_incoming_directory_symlink(
    staging,
    tmp_path,
) -> None:
    staging._root.mkdir()
    staging._ready.mkdir()
    external_directory = tmp_path / "external-incoming"
    external_directory.mkdir()
    external_incoming = external_directory / f"{STAGING_KEY}.part"
    external_incoming.write_bytes(b"outside incoming")

    try:
        staging._incoming.symlink_to(external_directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic link creation is unavailable.")

    with pytest.raises(StagingBackendError, match="Incoming staging path must be a real directory"):
        await staging.delete_incoming(STAGING_KEY)

    assert external_incoming.read_bytes() == b"outside incoming"


@pytest.mark.asyncio
async def test_concurrent_uploads_cannot_claim_the_same_staging_key(
    staging,
) -> None:
    upload_started = asyncio.Event()
    release_upload = asyncio.Event()

    async def delayed_chunks() -> AsyncIterable[bytes]:
        upload_started.set()
        await release_upload.wait()
        yield CONTENT

    first_upload = asyncio.create_task(
        staging.stage(
            delayed_chunks(),
            STAGING_KEY,
            1024,
        )
    )
    await upload_started.wait()

    competing_upload = asyncio.create_task(
        staging.stage(
            byte_chunks(b"competing content"),
            STAGING_KEY,
            1024,
        )
    )
    await asyncio.sleep(0.05)
    assert not competing_upload.done()

    release_upload.set()
    result = await first_upload
    with pytest.raises(StagingObjectAlreadyExistsError):
        await competing_upload
    assert (staging._ready / result.staging_key).read_bytes() == CONTENT
    assert result.size_bytes == len(CONTENT)

    metadata = await staging.inspect(STAGING_KEY)
    assert metadata.size_bytes == len(CONTENT)
    assert metadata.sha256 == result.sha256
