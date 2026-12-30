"""Deterministic, provenance-linked package creation for generated projects."""

from __future__ import annotations

import hashlib
import io
import json
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from backend.app.models.enums import ReconstructionOutcome
from backend.app.services.reconstruction_generation import (
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_ENTRIES,
    MAX_SOURCE_FILE_BYTES,
    MAX_SOURCE_TOTAL_BYTES,
    archive_size,
    digest_member,
    open_archive,
    verify_generated_project_archive,
)
from backend.app.services.reconstruction_planning import (
    ReconstructionPlanningError,
    normalize_output_path,
)
from backend.app.validation.contracts import ValidationExecutionStatus

if TYPE_CHECKING:
    from backend.app.models.reconstruction import (
        GeneratedProjectRevision,
        GeneratedProjectValidationResult,
    )

PACKAGE_VERSION = "m12.6-package-v1"
PACKAGE_MANIFEST_PATH = ".forgestruct/output-package.json"
_PACKAGE_PROFILES = frozenset(
    {
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    }
)


class ReconstructionPackagingError(ValueError):
    """The generated revision is not eligible for a reproducible package."""


@dataclass(frozen=True, slots=True)
class OutputPackageBuild:
    files: dict[str, bytes]
    package_manifest: dict[str, Any]
    package_manifest_bytes: bytes
    package_manifest_sha256: str
    archive_bytes: bytes
    archive_sha256: str
    package_version: str
    outcome: ReconstructionOutcome


def _canonical_json(value: Mapping[str, object]) -> bytes:
    try:
        return json.dumps(
            dict(value),
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ReconstructionPackagingError("Package manifest is not canonical JSON.") from error


def _validation_evidence(
    revision: GeneratedProjectRevision,
    validation_results: Sequence[GeneratedProjectValidationResult],
) -> list[dict[str, object]]:
    results_by_profile = {result.profile: result for result in validation_results}
    if set(results_by_profile) != _PACKAGE_PROFILES or len(validation_results) != len(
        _PACKAGE_PROFILES
    ):
        raise ReconstructionPackagingError(
            "All mandatory validation profiles are required for packaging."
        )
    evidence: list[dict[str, object]] = []
    for profile in sorted(_PACKAGE_PROFILES):
        result = results_by_profile[profile]
        if (
            result.reconstruction_job_id != revision.reconstruction_job_id
            or result.generated_project_revision_id != revision.id
            or result.source_manifest_sha256 != revision.source_manifest_sha256
            or result.archive_sha256 != revision.archive_sha256
            or result.status != ValidationExecutionStatus.SUCCEEDED.value
            or result.exit_code != 0
            or not result.cleanup_succeeded
        ):
            raise ReconstructionPackagingError(
                "A mandatory validation result does not approve the exact generated revision."
            )
        evidence.append(
            {
                "result_id": str(result.id),
                "profile": result.profile,
                "profile_version": result.profile_version,
                "runtime_version": result.runtime_version,
                "input_sha256": result.input_sha256,
                "status": result.status,
                "exit_code": result.exit_code,
                "cleanup_succeeded": result.cleanup_succeeded,
            }
        )
    return evidence


def _read_generated_files(
    archive_bytes: bytes,
    revision: GeneratedProjectRevision,
) -> dict[str, bytes]:
    verify_generated_project_archive(archive_bytes, revision.file_manifest)
    files: dict[str, bytes] = {}
    try:
        with ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            for entry in archive.infolist():
                path = normalize_output_path(entry.filename)
                mode = (entry.external_attr >> 16) & 0xFFFF
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG} or entry.is_dir():
                    raise ReconstructionPackagingError(
                        "Generated archive contains an unsafe package member."
                    )
                if path == PACKAGE_MANIFEST_PATH:
                    raise ReconstructionPackagingError(
                        "Generated project collides with the package manifest path."
                    )
                files[path] = archive.read(entry)
    except (BadZipFile, OSError, ReconstructionPlanningError) as error:
        raise ReconstructionPackagingError(
            "Generated archive cannot be packaged safely."
        ) from error
    return files


def build_output_package(
    revision: GeneratedProjectRevision,
    archive_bytes: bytes,
    validation_results: Sequence[GeneratedProjectValidationResult],
    *,
    package_version: str = PACKAGE_VERSION,
) -> OutputPackageBuild:
    """Create a deterministic archive with project files and package provenance."""

    if not package_version or len(package_version) > 64:
        raise ReconstructionPackagingError("Package version is invalid.")
    if revision.outcome not in {ReconstructionOutcome.SUCCESS, ReconstructionOutcome.PARTIAL}:
        raise ReconstructionPackagingError("Generated revision outcome is not package eligible.")
    validation_evidence = _validation_evidence(revision, validation_results)
    files = _read_generated_files(archive_bytes, revision)
    if not files or len(files) + 1 > MAX_ARCHIVE_ENTRIES:
        raise ReconstructionPackagingError("Generated project file count exceeds package limits.")

    total_size = 0
    file_manifest: dict[str, dict[str, object]] = {}
    for path, content in sorted(files.items(), key=lambda item: (item[0].casefold(), item[0])):
        if len(content) > MAX_SOURCE_FILE_BYTES:
            raise ReconstructionPackagingError(
                "Generated project member exceeds package size limits."
            )
        total_size += len(content)
        if total_size > MAX_SOURCE_TOTAL_BYTES:
            raise ReconstructionPackagingError("Generated project exceeds package size limits.")
        file_manifest[path] = {
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }

    outcome = (
        ReconstructionOutcome.PARTIAL
        if revision.limitation_codes
        else ReconstructionOutcome.SUCCESS
    )
    package_manifest: dict[str, Any] = {
        "schema_version": 1,
        "package_version": package_version,
        "lineage": {
            "parent_project_id": str(revision.parent_project_id),
            "reconstruction_job_id": str(revision.reconstruction_job_id),
            "generated_project_revision_id": str(revision.id),
            "generated_project_revision_number": revision.revision_number,
            "source_manifest_sha256": revision.source_manifest_sha256,
            "analysis_report_id": str(revision.analysis_report_id),
            "analysis_report_revision": revision.analysis_report_revision,
            "analysis_report_sha256": revision.analysis_report_sha256,
            "reconstruction_plan_id": str(revision.reconstruction_plan_id),
            "reconstruction_plan_revision": revision.reconstruction_plan_revision,
            "reconstruction_plan_sha256": revision.reconstruction_plan_sha256,
            "generated_archive_sha256": revision.archive_sha256,
        },
        "validation_evidence": validation_evidence,
        "files": file_manifest,
        "outcome": outcome.value,
        "limitations": sorted(set(revision.limitation_codes)),
        "production_readiness_claim": False,
    }
    manifest_bytes = _canonical_json(package_manifest)
    package_files = dict(files)
    package_files[PACKAGE_MANIFEST_PATH] = manifest_bytes
    archive_buffer = io.BytesIO()
    try:
        with ZipFile(
            archive_buffer,
            mode="w",
            compression=ZIP_DEFLATED,
            compresslevel=9,
            strict_timestamps=True,
        ) as archive:
            for path, content in sorted(
                package_files.items(),
                key=lambda item: (item[0].casefold(), item[0]),
            ):
                info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                info.compress_type = ZIP_DEFLATED
                archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
    except (OSError, ValueError, BadZipFile) as error:
        raise ReconstructionPackagingError("Output package archive could not be built.") from error
    package_archive = archive_buffer.getvalue()
    if len(package_archive) > MAX_ARCHIVE_BYTES:
        raise ReconstructionPackagingError("Output package archive exceeds the size limit.")
    result = OutputPackageBuild(
        files=package_files,
        package_manifest=package_manifest,
        package_manifest_bytes=manifest_bytes,
        package_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        archive_bytes=package_archive,
        archive_sha256=hashlib.sha256(package_archive).hexdigest(),
        package_version=package_version,
        outcome=outcome,
    )
    verify_output_package_archive(result.archive_bytes, result.package_manifest)
    return result


def verify_output_package_archive(
    archive_bytes: bytes | Path,
    package_manifest: Mapping[str, object],
) -> None:
    """Verify canonical package metadata, safe paths, and all packaged file hashes."""

    if (
        not isinstance(archive_bytes, bytes | Path)
        or archive_size(archive_bytes) > MAX_ARCHIVE_BYTES
    ):
        raise ReconstructionPackagingError("Output package is missing or oversized.")
    expected_files = package_manifest.get("files")
    if not isinstance(expected_files, Mapping) or len(expected_files) > MAX_ARCHIVE_ENTRIES:
        raise ReconstructionPackagingError("Output package manifest is malformed.")
    manifest_bytes = _canonical_json(package_manifest)
    try:
        with open_archive(archive_bytes) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_ENTRIES:
                raise ReconstructionPackagingError(
                    "Output package contains too many archive entries."
                )
            files: dict[str, tuple[int, str]] = {}
            seen: set[str] = set()
            total_size = 0
            for member in members:
                path = normalize_output_path(member.filename)
                folded = path.casefold()
                mode = (member.external_attr >> 16) & 0xFFFF
                if (
                    path != member.filename
                    or folded in seen
                    or member.is_dir()
                    or stat.S_IFMT(mode) not in {0, stat.S_IFREG}
                    or member.flag_bits & 0x1
                    or member.file_size > MAX_SOURCE_FILE_BYTES
                ):
                    raise ReconstructionPackagingError("Output package contains an unsafe member.")
                seen.add(folded)
                total_size += member.file_size
                if total_size > MAX_SOURCE_TOTAL_BYTES + 2 * 1024 * 1024:
                    raise ReconstructionPackagingError(
                        "Output package expands beyond the safety limit."
                    )
                files[path] = digest_member(archive, member)
    except ReconstructionPackagingError:
        raise
    except (BadZipFile, OSError, RuntimeError, ReconstructionPlanningError) as error:
        raise ReconstructionPackagingError("Output package archive is malformed.") from error
    expected_manifest = (len(manifest_bytes), hashlib.sha256(manifest_bytes).hexdigest())
    embedded_manifest = files.pop(PACKAGE_MANIFEST_PATH, None)
    if embedded_manifest != expected_manifest or set(files) != set(expected_files):
        raise ReconstructionPackagingError(
            "Output package manifest does not match archive contents."
        )
    for path, metadata in expected_files.items():
        if not isinstance(path, str) or not isinstance(metadata, Mapping):
            raise ReconstructionPackagingError("Output package file entry is malformed.")
        digest = metadata.get("sha256")
        size = metadata.get("size_bytes")
        if not isinstance(digest, str) or files.get(path) != (size, digest):
            raise ReconstructionPackagingError("Output package file integrity check failed.")
