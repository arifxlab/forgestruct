from collections.abc import AsyncIterable
from pathlib import Path

import pytest
from backend.app.staging.exceptions import StagingBackendError
from backend.app.staging.local import LocalDurableStaging

STAGING_KEY = "12345678-1234-5678-1234-567812345678"
CONTENT = b"ForgeStruct publication failure test"


async def byte_chunks(*chunks: bytes) -> AsyncIterable[bytes]:
    for chunk in chunks:
        yield chunk


@pytest.mark.asyncio
async def test_publication_failure_cleans_incoming_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staging = LocalDurableStaging(tmp_path / "staging")

    def fail_publication(incoming_path: Path, staging_key: str) -> Path:
        raise StagingBackendError("Simulated publication failure.")

    monkeypatch.setattr(staging, "_publish_sync", fail_publication)

    with pytest.raises(StagingBackendError, match="Simulated publication failure"):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            1024,
        )

    incoming_path = tmp_path / "staging" / "incoming" / f"{STAGING_KEY}.part"
    ready_path = tmp_path / "staging" / "ready" / STAGING_KEY

    assert not incoming_path.exists()
    assert not ready_path.exists()


@pytest.mark.asyncio
async def test_cleanup_failure_is_logged_without_masking_publication_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    staging = LocalDurableStaging(tmp_path / "staging")

    def fail_publication(incoming_path: Path, staging_key: str) -> Path:
        raise StagingBackendError("Original publication failure.")

    def fail_cleanup(incoming_path: Path, staging_key: str) -> None:
        raise OSError("Simulated cleanup failure.")

    monkeypatch.setattr(staging, "_publish_sync", fail_publication)
    monkeypatch.setattr(staging, "_cleanup_incoming_sync", fail_cleanup)

    with (
        caplog.at_level(logging.ERROR),
        pytest.raises(
            StagingBackendError,
            match="Original publication failure",
        ),
    ):
        await staging.stage(
            byte_chunks(CONTENT),
            STAGING_KEY,
            1024,
        )

    assert any(
        "Unexpected failure while cleaning incoming staging file" in record.message
        for record in caplog.records
    )

    incoming_path = tmp_path / "staging" / "incoming" / f"{STAGING_KEY}.part"

    assert incoming_path.is_file()
