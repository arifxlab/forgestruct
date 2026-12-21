from __future__ import annotations

import hashlib
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import backend.app.services.reconstruction_validation as reconstruction_validation
import pytest
from backend.app.core.config import Settings
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventoryTextFile,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionStageTransitionError,
    run_reconstruction_validation,
)
from backend.app.validation.client import ValidationBrokerClient
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        postgres_password="test-postgres-password",
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        celery_broker_url="redis://localhost:6379/1",
        celery_result_backend="redis://localhost:6379/2",
        secret_key="test-secret-key",
        validation_broker_url="http://validation-broker:8081",
        validation_broker_token=SecretStr("T" * 43),
    )


def make_inventory(
    files: tuple[tuple[str, bytes], ...],
    *,
    corrupt_entry: str | None = None,
) -> ReconstructionInventoryResult:
    asset_id = uuid4()
    entries: list[ReconstructionInventoryEntry] = []
    text_files: list[ReconstructionInventoryTextFile] = []
    for path, content in files:
        digest = hashlib.sha256(content).hexdigest()
        entries.append(
            ReconstructionInventoryEntry(
                file_asset_id=asset_id,
                source_path=path,
                role="source",
                source_entry_path=Path(path).name,
                logical_path=path,
                size_bytes=len(content),
                sha256=("a" * 64 if path == corrupt_entry else digest),
                file_type="text",
            )
        )
        text_files.append(
            ReconstructionInventoryTextFile(
                file_asset_id=asset_id,
                source_path=path,
                role="source",
                source_entry_path=Path(path).name,
                logical_path=path,
                source_root="",
                content=content,
                limitation=None,
            )
        )
    return ReconstructionInventoryResult(
        reconstruction_job_id=uuid4(),
        manifest_sha256="b" * 64,
        sources=(),
        entries=tuple(entries),
        file_count=len(entries),
        total_input_bytes=sum(len(content) for _, content in files),
        total_expanded_bytes=sum(len(content) for _, content in files),
        max_path_depth=max((len(path.split("/")) for path, _ in files), default=0),
        text_files=tuple(text_files),
    )


class CaptureClient:
    def __init__(self) -> None:
        self.request: ValidationExecutionRequest | None = None
        self.archive_content: bytes | None = None
        self.canceled: UUID | None = None

    async def execute(
        self, request: ValidationExecutionRequest, archive_path: Path
    ) -> ValidationExecutionResult:
        self.request = request
        self.archive_content = archive_path.read_bytes()
        return ValidationExecutionResult(
            execution_id=request.execution_id,
            profile=request.profile,
            status=ValidationExecutionStatus.SUCCEEDED,
            exit_code=0,
            input_sha256=request.input_sha256,
            source_manifest_sha256=request.source_manifest_sha256,
            profile_version="test-v1",
            runtime_version="test-runtime-v1",
            cleanup_succeeded=True,
        )

    async def cancel(self, execution_id: UUID) -> None:
        self.canceled = execution_id


@pytest.mark.asyncio
async def test_validation_staging_selects_only_profile_files_and_pins_inventory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inventory = make_inventory(
        (
            ("src/main.js", b"const main = true;"),
            ("src/app.tsx", b"export const App = () => null;"),
            ("package.json", b'{"name":"sample"}'),
        )
    )
    calls: list[tuple[UUID, bool]] = []

    async def inventory_for_job(
        session: AsyncSession,
        job_id: UUID,
        settings: Settings,
        *,
        include_frontend_source_text: bool,
    ) -> ReconstructionInventoryResult:
        calls.append((job_id, include_frontend_source_text))
        return inventory

    monkeypatch.setattr(
        reconstruction_validation,
        "coordinate_reconstruction_inventory",
        inventory_for_job,
    )
    client = CaptureClient()
    job_id = uuid4()
    result = await reconstruction_validation.execute_reconstruction_validation(
        cast(AsyncSession, object()),
        job_id=job_id,
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
        settings=make_settings(),
        client=cast(ValidationBrokerClient, client),
    )
    assert result.status == ValidationExecutionStatus.SUCCEEDED
    assert calls == [(job_id, True)]
    assert client.request is not None
    assert client.request.source_manifest_sha256 == inventory.manifest_sha256
    assert [file.path for file in client.request.files] == ["src/main.js"]
    assert client.archive_content is not None


@pytest.mark.asyncio
async def test_validation_staging_rejects_inventory_content_hash_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inventory = make_inventory(
        (("src/main.ts", b"const x: number = 1;"),), corrupt_entry="src/main.ts"
    )

    async def inventory_for_job(*args, **kwargs) -> ReconstructionInventoryResult:
        return inventory

    monkeypatch.setattr(
        reconstruction_validation,
        "coordinate_reconstruction_inventory",
        inventory_for_job,
    )
    with pytest.raises(
        reconstruction_validation.ReconstructionValidationInputError,
        match="digest",
    ):
        await reconstruction_validation.execute_reconstruction_validation(
            cast(AsyncSession, object()),
            job_id=uuid4(),
            profile=ValidationProfile.TYPESCRIPT_SYNTAX,
            settings=make_settings(),
            client=cast(ValidationBrokerClient, CaptureClient()),
        )


@pytest.mark.asyncio
async def test_validation_staging_fails_closed_when_profile_has_no_bounded_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inventory = make_inventory((("src/main.ts", b"const x: number = 1;"),))

    async def inventory_for_job(*args, **kwargs) -> ReconstructionInventoryResult:
        return inventory

    monkeypatch.setattr(
        reconstruction_validation,
        "coordinate_reconstruction_inventory",
        inventory_for_job,
    )
    with pytest.raises(
        reconstruction_validation.ReconstructionValidationInputError,
        match="No bounded source files",
    ):
        await reconstruction_validation.execute_reconstruction_validation(
            cast(AsyncSession, object()),
            job_id=uuid4(),
            profile=ValidationProfile.FRONTEND_MANIFEST,
            settings=make_settings(),
            client=cast(ValidationBrokerClient, CaptureClient()),
        )


@pytest.mark.asyncio
async def test_single_profile_runner_cannot_complete_generated_mandatory_validation() -> None:
    session = AsyncMock()
    session.in_transaction = Mock(return_value=False)

    with pytest.raises(ReconstructionStageTransitionError, match="complete mandatory"):
        await run_reconstruction_validation(
            cast(AsyncSession, session),
            job_id=uuid4(),
            profile=ValidationProfile.GENERATED_PROJECT_SECURITY,
        )

    session.begin.assert_not_called()
