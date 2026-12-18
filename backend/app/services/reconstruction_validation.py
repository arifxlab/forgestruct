from __future__ import annotations

import asyncio
import hashlib
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryError,
    coordinate_reconstruction_inventory,
)
from backend.app.validation.archive import ValidationArchiveError, build_validation_archive
from backend.app.validation.client import ValidationBrokerClient, ValidationBrokerClientError
from backend.app.validation.contracts import (
    ValidationExecutionResult,
    ValidationProfile,
)
from backend.app.validation.policy import ValidationLimits

_JAVASCRIPT_SUFFIXES = frozenset({".js", ".jsx", ".mjs"})
_TYPESCRIPT_SUFFIXES = frozenset({".ts", ".tsx"})


class ReconstructionValidationInputError(Exception):
    """The authorized job source set cannot safely satisfy the requested profile."""


class ReconstructionValidationUnavailableError(Exception):
    """No authenticated private validation broker is configured."""


async def execute_reconstruction_validation(
    session: AsyncSession,
    *,
    job_id: UUID,
    profile: ValidationProfile,
    settings: Settings | None = None,
    client: ValidationBrokerClient | None = None,
) -> ValidationExecutionResult:
    """Submit only bounded, hash-verified text files from the pinned job inventory."""

    effective_settings = settings or get_settings()
    if not isinstance(profile, ValidationProfile):
        raise ReconstructionValidationInputError("Validation profile is not allowlisted.")
    broker_client = client or _create_client(effective_settings)

    try:
        inventory = await coordinate_reconstruction_inventory(
            session,
            job_id,
            effective_settings,
            include_frontend_source_text=True,
        )
    except ReconstructionInventoryError as error:
        raise ReconstructionValidationInputError(
            "Authorized reconstruction source failed validation staging."
        ) from error

    entry_by_source = {
        (entry.file_asset_id, entry.source_entry_path): entry for entry in inventory.entries
    }
    selected_files: list[tuple[str, bytes]] = []
    for text_file in inventory.text_files:
        if not _matches_profile(text_file.logical_path, profile):
            continue
        if text_file.content is None:
            raise ReconstructionValidationInputError(
                "A matching source file exceeds the bounded validation staging limit."
            )
        source_entry = entry_by_source.get((text_file.file_asset_id, text_file.source_entry_path))
        if (
            source_entry is None
            or len(text_file.content) != source_entry.size_bytes
            or hashlib.sha256(text_file.content).hexdigest() != source_entry.sha256
        ):
            raise ReconstructionValidationInputError(
                "Verified source content no longer matches the inventory digest."
            )
        selected_files.append((text_file.logical_path, text_file.content))

    if not selected_files:
        raise ReconstructionValidationInputError(
            "No bounded source files are available for the selected validation profile."
        )

    limits = _validation_limits(effective_settings)
    execution_id = uuid4()
    try:
        with tempfile.TemporaryDirectory(prefix="forgestruct-validation-") as temporary_directory:
            archive_path = Path(temporary_directory) / "input.tar"
            request = build_validation_archive(
                archive_path,
                execution_id=execution_id,
                profile=profile,
                source_manifest_sha256=inventory.manifest_sha256,
                files=selected_files,
                limits=limits,
            )
            try:
                return await broker_client.execute(request, archive_path)
            except asyncio.CancelledError:
                with suppress(ValidationBrokerClientError, TimeoutError):
                    await asyncio.wait_for(
                        asyncio.shield(broker_client.cancel(execution_id)), timeout=10.0
                    )
                raise
    except ValidationArchiveError as error:
        raise ReconstructionValidationInputError(
            "Authorized reconstruction source exceeds validation transfer limits."
        ) from error


def _create_client(settings: Settings) -> ValidationBrokerClient:
    if settings.validation_broker_url is None or settings.validation_broker_token is None:
        raise ReconstructionValidationUnavailableError(
            "Isolated validation broker is not configured."
        )
    return ValidationBrokerClient(
        base_url=settings.validation_broker_url,
        token=settings.validation_broker_token,
        timeout_seconds=settings.validation_broker_timeout_seconds,
        max_request_bytes=settings.validation_broker_max_request_bytes,
        max_response_bytes=settings.validation_max_response_bytes,
    )


def _validation_limits(settings: Settings) -> ValidationLimits:
    return ValidationLimits(
        max_request_bytes=settings.validation_broker_max_request_bytes,
        max_files=settings.validation_max_files,
        max_file_bytes=settings.validation_max_file_bytes,
        max_source_bytes=settings.validation_max_source_bytes,
        max_manifest_bytes=settings.validation_max_manifest_bytes,
        max_output_bytes=settings.validation_max_response_bytes,
    )


def _matches_profile(path: str, profile: ValidationProfile) -> bool:
    filename = Path(path).name.casefold()
    suffix = Path(filename).suffix
    if profile == ValidationProfile.FRONTEND_MANIFEST:
        return filename == "package.json"
    if profile == ValidationProfile.JAVASCRIPT_SYNTAX:
        return suffix in _JAVASCRIPT_SUFFIXES
    if profile == ValidationProfile.TYPESCRIPT_SYNTAX:
        return suffix in _TYPESCRIPT_SUFFIXES
    return False
