from __future__ import annotations

import hashlib
import json
import os
import stat
import tarfile
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import IO
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationInputFile,
    ValidationProfile,
)
from backend.app.validation.policy import (
    ValidationLimitExceededError,
    ValidationLimits,
    check_input_sizes,
    normalize_validation_path,
    validate_input_files,
)

_MANIFEST_PATH = ".forgestruct/manifest.json"
_CHUNK_BYTES = 64 * 1024


class ValidationArchiveError(ValueError):
    """An input archive violated the private validation transfer contract."""


class ValidationArchiveManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: int = Field(ge=1, le=1)
    source_manifest_sha256: str = Field(pattern=r"[a-f0-9]{64}")
    files: tuple[ValidationInputFile, ...] = Field(min_length=1, max_length=256)


def _canonical_manifest(files: Sequence[ValidationInputFile], source_manifest_sha256: str) -> bytes:
    payload = {
        "schema_version": 1,
        "source_manifest_sha256": source_manifest_sha256,
        "files": [file.model_dump(mode="json") for file in files],
    }
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
        "ascii"
    )


def _sha256_file(path: Path, *, max_bytes: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as source:
            while chunk := source.read(_CHUNK_BYTES):
                size += len(chunk)
                if size > max_bytes:
                    raise ValidationArchiveError("Input transfer exceeds the configured bound.")
                digest.update(chunk)
    except OSError as error:
        raise ValidationArchiveError("Input transfer cannot be read safely.") from error
    return digest.hexdigest(), size


def build_validation_archive(
    destination: Path,
    *,
    execution_id: UUID,
    profile: ValidationProfile,
    source_manifest_sha256: str,
    files: Sequence[tuple[str, bytes]],
    limits: ValidationLimits,
) -> ValidationExecutionRequest:
    if len(source_manifest_sha256) != 64 or any(
        char not in "0123456789abcdef" for char in source_manifest_sha256
    ):
        raise ValidationArchiveError("Source manifest digest is malformed.")

    try:
        # Before the records are built, because their own bounds would not name the limit.
        check_input_sizes({path: len(content) for path, content in files}, limits)
        file_records = tuple(
            ValidationInputFile(
                path=path,
                size_bytes=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
            )
            for path, content in files
        )
        validated_files = validate_input_files(file_records, limits)
    except ValidationLimitExceededError as error:
        raise ValidationArchiveError(str(error)) from error
    except ValueError as error:
        raise ValidationArchiveError("Input transfer contains an unsupported file.") from error
    content_by_path: dict[str, bytes] = {}
    for path, content in files:
        normalized = normalize_validation_path(path)
        if normalized in content_by_path:
            raise ValidationArchiveError("Input transfer contains duplicate paths.")
        content_by_path[normalized] = content

    manifest_bytes = _canonical_manifest(validated_files, source_manifest_sha256)
    if len(manifest_bytes) > limits.max_manifest_bytes:
        raise ValidationArchiveError("Input manifest exceeds the configured bound.")

    try:
        with (
            destination.open("xb") as output,
            tarfile.open(fileobj=output, mode="w", format=tarfile.PAX_FORMAT) as archive,
        ):
            _add_tar_file(archive, _MANIFEST_PATH, manifest_bytes)
            for file in validated_files:
                _add_tar_file(archive, file.path, content_by_path[file.path])
    except (OSError, tarfile.TarError, ValueError, KeyError) as error:
        destination.unlink(missing_ok=True)
        if isinstance(error, ValidationArchiveError):
            raise
        raise ValidationArchiveError("Input transfer could not be constructed safely.") from error

    try:
        input_sha256, archive_size = _sha256_file(destination, max_bytes=limits.max_request_bytes)
    except ValidationArchiveError:
        destination.unlink(missing_ok=True)
        raise
    if archive_size > limits.max_request_bytes:
        destination.unlink(missing_ok=True)
        raise ValidationArchiveError("Input transfer exceeds the configured bound.")
    return ValidationExecutionRequest(
        execution_id=execution_id,
        profile=profile,
        files=validated_files,
        input_sha256=input_sha256,
        source_manifest_sha256=source_manifest_sha256,
    )


def _add_tar_file(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    info.mode = 0o400
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    archive.addfile(info, fileobj=_BytesReader(content))


class _BytesReader:
    def __init__(self, value: bytes) -> None:
        self._value = value
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._value) - self._offset
        result = self._value[self._offset : self._offset + size]
        self._offset += len(result)
        return result


def _read_member(source: IO[bytes], *, expected_bytes: int, maximum_bytes: int) -> bytes:
    if expected_bytes < 0 or expected_bytes > maximum_bytes:
        raise ValidationArchiveError("Archive member exceeds the configured bound.")
    result = bytearray()
    while len(result) <= expected_bytes:
        chunk = source.read(min(_CHUNK_BYTES, expected_bytes + 1 - len(result)))
        if not chunk:
            break
        result.extend(chunk)
    if len(result) != expected_bytes:
        raise ValidationArchiveError("Archive member size does not match its manifest.")
    return bytes(result)


def _write_member(
    root: Path,
    relative_path: str,
    source: IO[bytes],
    file: ValidationInputFile,
) -> None:
    destination = root.joinpath(*PurePosixPath(relative_path).parts)
    current = root
    for part in PurePosixPath(relative_path).parts[:-1]:
        current = current / part
        with suppress(FileExistsError):
            current.mkdir()
        if not stat.S_ISDIR(current.lstat().st_mode):
            raise ValidationArchiveError("Archive path collides with a non-directory entry.")

    digest = hashlib.sha256()
    actual_size = 0
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(destination, flags, 0o400)
        with os.fdopen(descriptor, "wb") as output:
            while chunk := source.read(_CHUNK_BYTES):
                actual_size += len(chunk)
                if actual_size > file.size_bytes:
                    raise ValidationArchiveError("Archive file exceeds its declared size.")
                digest.update(chunk)
                output.write(chunk)
    except OSError as error:
        raise ValidationArchiveError("Archive file could not be staged safely.") from error
    if actual_size != file.size_bytes or digest.hexdigest() != file.sha256:
        raise ValidationArchiveError("Archive file content does not match its manifest.")


def stage_validation_archive(
    archive_path: Path,
    destination: Path,
    *,
    execution_id: UUID,
    profile: ValidationProfile,
    source_manifest_sha256: str,
    input_sha256: str,
    limits: ValidationLimits,
) -> ValidationExecutionRequest:
    try:
        archive_stat = archive_path.lstat()
    except OSError as error:
        raise ValidationArchiveError("Input transfer cannot be inspected.") from error
    if not stat.S_ISREG(archive_stat.st_mode) or archive_stat.st_size > limits.max_request_bytes:
        raise ValidationArchiveError("Input transfer is not a bounded regular file.")
    if _sha256_file(archive_path, max_bytes=limits.max_request_bytes)[0] != input_sha256:
        raise ValidationArchiveError("Input transfer digest does not match the request.")

    try:
        with tarfile.open(archive_path, mode="r:") as archive:
            if archive.pax_headers:
                raise ValidationArchiveError("Global tar metadata is not accepted.")
            members = iter(archive)
            first = next(members, None)
            if first is None or first.name != _MANIFEST_PATH or not first.isreg():
                raise ValidationArchiveError("Input transfer manifest is missing or malformed.")
            if first.pax_headers and set(first.pax_headers) != {"path"}:
                raise ValidationArchiveError("Input transfer contains unsupported tar metadata.")
            manifest_file = archive.extractfile(first)
            if manifest_file is None:
                raise ValidationArchiveError("Input transfer manifest cannot be read.")
            manifest_bytes = _read_member(
                manifest_file,
                expected_bytes=first.size,
                maximum_bytes=limits.max_manifest_bytes,
            )
            try:
                manifest = ValidationArchiveManifest.model_validate_json(manifest_bytes)
            except ValueError as error:
                raise ValidationArchiveError("Input transfer manifest is invalid.") from error
            files = validate_input_files(manifest.files, limits)
            if (
                manifest.schema_version != 1
                or manifest.source_manifest_sha256 != source_manifest_sha256
                or manifest.files != files
                or _canonical_manifest(files, source_manifest_sha256) != manifest_bytes
            ):
                raise ValidationArchiveError("Input transfer manifest lineage is inconsistent.")

            destination_stat = destination.lstat()
            if not stat.S_ISDIR(destination_stat.st_mode):
                raise ValidationArchiveError("Private staging root is not a directory.")
            expected = {file.path: file for file in files}
            seen: set[str] = set()
            total_bytes = 0
            for member in members:
                if not member.isreg() or member.pax_headers and set(member.pax_headers) != {"path"}:
                    raise ValidationArchiveError("Input transfer contains a special file.")
                path = normalize_validation_path(member.name)
                folded_path = path.casefold()
                if folded_path in seen or path not in expected:
                    raise ValidationArchiveError("Input transfer contains an unexpected path.")
                seen.add(folded_path)
                file = expected[path]
                if member.size != file.size_bytes:
                    raise ValidationArchiveError("Input transfer size does not match its manifest.")
                total_bytes += member.size
                if total_bytes > limits.max_source_bytes:
                    raise ValidationArchiveError(
                        "Input transfer exceeds the configured source bound."
                    )
                member_file = archive.extractfile(member)
                if member_file is None:
                    raise ValidationArchiveError("Input transfer member cannot be read.")
                _write_member(destination, path, member_file, file)
                if len(seen) > limits.max_files:
                    raise ValidationArchiveError("Input transfer contains too many files.")
            if seen != {path.casefold() for path in expected}:
                raise ValidationArchiveError("Input transfer is missing manifest entries.")
    except ValidationArchiveError:
        raise
    except (OSError, tarfile.TarError, EOFError, ValueError) as error:
        raise ValidationArchiveError("Input transfer is malformed or unsafe.") from error

    return ValidationExecutionRequest(
        execution_id=execution_id,
        profile=profile,
        files=files,
        input_sha256=input_sha256,
        source_manifest_sha256=source_manifest_sha256,
    )
