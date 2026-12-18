from __future__ import annotations

import asyncio
import hashlib
import io
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import BadZipFile, ZipFile

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings, get_settings
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    ReconstructionJob,
    ReconstructionProject,
)
from backend.app.services.reconstruction_generation_service import load_generated_project_archive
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
_GENERATED_PROJECT_PROFILES = frozenset(
    {
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    }
)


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
    if profile in _GENERATED_PROJECT_PROFILES:
        raise ReconstructionValidationInputError(
            "Generated-project profiles require a published generated revision."
        )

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


async def execute_generated_project_validation(
    session: AsyncSession,
    *,
    job_id: UUID,
    revision_id: UUID,
    profile: ValidationProfile,
    settings: Settings | None = None,
    client: ValidationBrokerClient | None = None,
) -> ValidationExecutionResult:
    """Transfer only a verified immutable generated revision to fixed broker profiles."""

    effective_settings = settings or get_settings()
    if profile not in _GENERATED_PROJECT_PROFILES:
        raise ReconstructionValidationInputError(
            "Generated-project validation profile is not allowlisted."
        )
    broker_client = client or _create_client(effective_settings)
    revision = await session.get(GeneratedProjectRevision, revision_id)
    job = await session.get(ReconstructionJob, job_id)
    if revision is None or job is None or revision.reconstruction_job_id != job_id:
        raise ReconstructionValidationInputError("Generated revision does not belong to this job.")
    parent_project_id = await session.scalar(
        select(ReconstructionProject.project_id).where(
            ReconstructionProject.id == job.reconstruction_project_id
        )
    )
    if (
        parent_project_id is None
        or revision.parent_project_id != parent_project_id
        or revision.source_manifest_sha256 != job.manifest_sha256
        or revision.analysis_report_id != job.analysis_report_id
        or revision.reconstruction_plan_id != job.reconstruction_plan_id
    ):
        raise ReconstructionValidationInputError(
            "Generated revision lineage no longer matches the pinned job."
        )
    await session.commit()
    session_factory = async_sessionmaker(
        bind=session.bind,
        expire_on_commit=False,
        autoflush=False,
    )
    verified_revision, archive_bytes = await load_generated_project_archive(
        session_factory,
        revision_id,
        settings=effective_settings,
    )
    if (
        verified_revision.archive_sha256 != revision.archive_sha256
        or verified_revision.file_manifest_sha256 != revision.file_manifest_sha256
    ):
        raise ReconstructionValidationInputError(
            "Generated revision changed during validation staging."
        )
    manifest_files = revision.file_manifest.get("files")
    if not isinstance(manifest_files, dict):
        raise ReconstructionValidationInputError("Generated revision file manifest is malformed.")
    selected_files: list[tuple[str, bytes]] = []
    try:
        with ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            for path in sorted(manifest_files):
                if not isinstance(path, str):
                    raise ReconstructionValidationInputError(
                        "Generated revision file manifest contains an invalid path."
                    )
                selected_files.append((path, archive.read(path)))
    except (BadZipFile, OSError, RuntimeError, KeyError) as error:
        raise ReconstructionValidationInputError(
            "Generated project archive could not be safely staged."
        ) from error

    execution_id = uuid4()
    limits = _validation_limits(effective_settings)
    try:
        with tempfile.TemporaryDirectory(prefix="forgestruct-generated-validation-") as directory:
            archive_path = Path(directory) / "generated-project.tar"
            request = build_validation_archive(
                archive_path,
                execution_id=execution_id,
                profile=profile,
                source_manifest_sha256=revision.source_manifest_sha256,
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
            "Generated project exceeds isolated validation transfer limits."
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
