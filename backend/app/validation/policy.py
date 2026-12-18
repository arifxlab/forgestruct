from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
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


def validate_input_files(
    files: Sequence[ValidationInputFile], limits: ValidationLimits
) -> tuple[ValidationInputFile, ...]:
    if not files or len(files) > limits.max_files:
        raise ValueError("Validation input file count is outside the configured limit.")
    seen: set[str] = set()
    total_bytes = 0
    normalized: list[ValidationInputFile] = []
    for file in files:
        path = normalize_validation_path(file.path)
        folded = path.casefold()
        if folded in seen:
            raise ValueError("Validation input contains duplicate normalized paths.")
        seen.add(folded)
        if file.size_bytes > limits.max_file_bytes:
            raise ValueError("Validation input file size is outside the configured limit.")
        total_bytes += file.size_bytes
        if total_bytes > limits.max_source_bytes:
            raise ValueError("Validation source bytes exceed the configured limit.")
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
