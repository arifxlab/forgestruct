from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from backend.app.validation.contracts import ValidationInputFile

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_SECRET_ASSIGNMENT = re.compile(r"(?i)\b(password|secret|token|api[_-]?key)\b\s*[:=]\s*([^\s,;]+)")
_URL_CREDENTIALS = re.compile(r"(?i)(://)[^/@\s:]+:[^/@\s]+@")
_ABSOLUTE_PATH = re.compile(r"(?<![\w.])(?:[A-Za-z]:[\\/]|/)(?:[^\s:]+[\\/])*[^\s:]*")


@dataclass(frozen=True, slots=True)
class ValidationLimits:
    max_request_bytes: int = 17_500_000
    max_files: int = 256
    max_file_bytes: int = 4_194_304
    max_source_bytes: int = 16_777_216
    max_manifest_bytes: int = 262_144
    max_output_bytes: int = 65_536


def normalize_validation_path(value: str) -> str:
    if (
        not value
        or len(value) > 1024
        or value.startswith("/")
        or "\\" in value
        or _DRIVE_PREFIX.match(value) is not None
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Validation file path is not a safe relative path.")
    normalized = unicodedata.normalize("NFC", value)
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Validation file path contains an unsafe component.")
    if (
        PurePosixPath(normalized).is_absolute()
        or normalized.casefold() == ".forgestruct/manifest.json"
    ):
        raise ValueError("Validation file path is reserved or absolute.")
    return normalized


class ValidationLimitExceededError(ValueError):
    """An input is larger than one named limit. The message is safe to show to a person."""

    def __init__(self, limit: str, message: str) -> None:
        super().__init__(message)
        self.limit = limit


def _megabytes(size: int) -> str:
    return f"{size / 1_048_576:.1f} MB"


def check_input_sizes(sizes: Mapping[str, int], limits: ValidationLimits) -> None:
    """Reject an input that is too large, and name the limit, the size, and the largest files."""

    if len(sizes) > limits.max_files:
        raise ValidationLimitExceededError(
            "file_count",
            f"The project has {len(sizes)} files, and the file count limit is {limits.max_files}.",
        )
    largest = sorted(sizes, key=lambda path: (-sizes[path], path))
    if largest and sizes[largest[0]] > limits.max_file_bytes:
        raise ValidationLimitExceededError(
            "file_size",
            f"The file {largest[0]} is {_megabytes(sizes[largest[0]])} "
            f"({sizes[largest[0]]:,} bytes), and the size limit for one file is "
            f"{_megabytes(limits.max_file_bytes)} ({limits.max_file_bytes:,} bytes).",
        )
    total = sum(sizes.values())
    if total > limits.max_source_bytes:
        raise ValidationLimitExceededError(
            "total_size",
            f"The files of the project are {_megabytes(total)} ({total:,} bytes) together, and the "
            f"limit is {_megabytes(limits.max_source_bytes)} ({limits.max_source_bytes:,} bytes). "
            "The largest files are "
            + ", ".join(f"{path} ({_megabytes(sizes[path])})" for path in largest[:3])
            + ".",
        )


def validate_input_files(
    files: Sequence[ValidationInputFile], limits: ValidationLimits
) -> tuple[ValidationInputFile, ...]:
    if not files:
        raise ValueError("Validation input file count is zero.")
    check_input_sizes({file.path: file.size_bytes for file in files}, limits)
    seen: set[str] = set()
    normalized: list[ValidationInputFile] = []
    for file in files:
        path = normalize_validation_path(file.path)
        folded = path.casefold()
        if folded in seen:
            raise ValueError("Validation input contains duplicate normalized paths.")
        seen.add(folded)
        normalized.append(file.model_copy(update={"path": path}))
    return tuple(sorted(normalized, key=lambda item: (item.path.casefold(), item.path)))


def canonical_manifest_sha256(files: Sequence[ValidationInputFile]) -> str:
    payload = [file.model_dump(mode="json") for file in files]
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def sanitize_diagnostic(value: str, *, max_chars: int = 512) -> str:
    value = value.replace("\x00", "")
    value = _SECRET_ASSIGNMENT.sub(r"\1=[redacted]", value)
    value = _URL_CREDENTIALS.sub(r"\1[redacted]@", value)
    value = _ABSOLUTE_PATH.sub("[path]", value)
    return value[:max_chars]


def sanitize_diagnostics(values: Sequence[str], limits: ValidationLimits) -> tuple[str, ...]:
    sanitized: list[str] = []
    remaining = limits.max_output_bytes
    for value in values[:100]:
        item = sanitize_diagnostic(value)
        encoded_size = len(item.encode("utf-8"))
        if encoded_size > remaining:
            break
        sanitized.append(item)
        remaining -= encoded_size
    return tuple(sanitized)
