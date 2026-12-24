import asyncio
import csv
import hashlib
import json
import tempfile
import unicodedata
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.transformation_engine import (
    TransformationExecutionResult,
    TransformationFormat,
    TransformationInput,
)
from backend.app.services.transformation_process import execute_transformation_in_sandbox
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.local import StorageObjectNotFoundError

JSON_TO_CSV_TRANSFORMATION_ID = "json-to-csv"


class JsonCsvTransformationError(ValueError):
    """Base exception for JSON to CSV input and resource validation failures."""


class JsonCsvMalformedInputError(JsonCsvTransformationError):
    """Raised when JSON is invalid or does not contain an array of objects."""


class JsonCsvResourceLimitError(JsonCsvTransformationError):
    """Raised when JSON input or generated CSV exceeds processing limits."""


class JsonCsvSourceIntegrityError(RuntimeError):
    """Raised when the stored JSON bytes differ from registered source metadata."""


@dataclass(frozen=True, slots=True)
class JsonCsvTransformationResult:
    transformation_id: UUID
    csv_bytes: bytes
    transformation_output: TransformationExecutionResult


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise JsonCsvMalformedInputError("JSON objects must not contain duplicate keys.")
        result[key] = value
    return result


def _reject_non_finite_number(value: str) -> None:
    raise JsonCsvMalformedInputError(f"JSON contains unsupported numeric value {value}.")


def _is_formula_injection_candidate(value: str) -> bool:
    for character in value:
        if character.isspace() or unicodedata.category(character) in {"Cc", "Cf"}:
            continue
        return character in "=+-@"
    return False


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return f"'{value}" if _is_formula_injection_candidate(value) else value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def serialize_json_as_csv(
    payload: bytes,
    *,
    encoding: str = "utf-8-sig",
    delimiter: str = ",",
    include_header: bool = True,
    max_input_bytes: int = 100 * 1024 * 1024,
    max_output_bytes: int = 20 * 1024 * 1024,
    max_rows: int = 100_000,
    max_columns: int = 10_000,
    max_cells: int = 1_000_000,
    max_cell_bytes: int = 1_048_576,
    max_depth: int = 64,
) -> bytes:
    """Convert a bounded JSON array of objects to UTF-8 CSV deterministically."""

    if not isinstance(payload, bytes):
        raise JsonCsvMalformedInputError("JSON input must be bytes.")
    if encoding not in {"utf-8", "utf-8-sig"}:
        raise JsonCsvMalformedInputError("JSON encoding must be UTF-8 or UTF-8 with a BOM.")
    if (
        not isinstance(delimiter, str)
        or len(delimiter) != 1
        or delimiter in {'"', "\r", "\n", "\x00"}
    ):
        raise JsonCsvMalformedInputError("CSV delimiter must be one non-quote character.")
    if not isinstance(include_header, bool):
        raise JsonCsvMalformedInputError("CSV header option must be a boolean.")
    limits = (
        max_input_bytes,
        max_output_bytes,
        max_rows,
        max_columns,
        max_cells,
        max_cell_bytes,
        max_depth,
    )
    if any(not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0 for limit in limits):
        raise JsonCsvMalformedInputError("JSON to CSV resource limits must be positive integers.")
    if len(payload) > max_input_bytes:
        raise JsonCsvResourceLimitError("JSON input exceeds the configured size limit.")

    try:
        text = payload.decode(encoding, errors="strict")
        records = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_non_finite_number,
        )
    except JsonCsvMalformedInputError:
        raise
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise JsonCsvMalformedInputError(
            "JSON input is malformed or has invalid encoding."
        ) from error

    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise JsonCsvMalformedInputError("JSON input must be an array of objects.")
    if len(records) > max_rows:
        raise JsonCsvResourceLimitError("JSON input exceeds the configured row limit.")

    fieldnames: list[str] = []
    seen_fields: set[str] = set()
    for record in records:
        for key in record:
            if key not in seen_fields:
                seen_fields.add(key)
                fieldnames.append(key)
                if len(fieldnames) > max_columns:
                    raise JsonCsvResourceLimitError(
                        "JSON input exceeds the configured column limit."
                    )

    input_nodes = 0
    pending: list[tuple[object, int]] = [(records, 0)]
    while pending:
        value, depth = pending.pop()
        input_nodes += 1
        if input_nodes > max_cells:
            raise JsonCsvResourceLimitError("JSON input exceeds the configured value limit.")
        if depth > max_depth:
            raise JsonCsvResourceLimitError("JSON input exceeds the configured nesting limit.")
        if isinstance(value, dict):
            for child in value.values():
                pending.append((child, depth + 1))
        elif isinstance(value, list):
            pending.extend((child, depth + 1) for child in value)

    if len(records) * len(fieldnames) > max_cells:
        raise JsonCsvResourceLimitError("JSON input exceeds the configured cell limit.")
    if not records or not fieldnames:
        return b""

    output_parts: list[bytes] = []
    output_size = 0

    def append_row(values: list[str]) -> None:
        nonlocal output_size
        row_content_size = 0
        for value in values:
            try:
                value_size = len(value.encode("utf-8"))
            except UnicodeEncodeError as error:
                raise JsonCsvMalformedInputError(
                    "JSON contains text that cannot be represented as UTF-8."
                ) from error
            if value_size > max_cell_bytes:
                raise JsonCsvResourceLimitError(
                    "A JSON value exceeds the configured cell size limit."
                )
            row_content_size += value_size
        if output_size + row_content_size > max_output_bytes:
            raise JsonCsvResourceLimitError(
                "Generated CSV exceeds the configured output size limit."
            )
        stream = StringIO(newline="")
        csv.writer(stream, delimiter=delimiter, lineterminator="\n").writerow(values)
        try:
            encoded = stream.getvalue().encode("utf-8")
        except UnicodeEncodeError as error:
            raise JsonCsvMalformedInputError(
                "JSON contains text that cannot be represented as UTF-8."
            ) from error
        if output_size + len(encoded) > max_output_bytes:
            raise JsonCsvResourceLimitError(
                "Generated CSV exceeds the configured output size limit."
            )
        output_parts.append(encoded)
        output_size += len(encoded)

    if include_header:
        append_row(
            [
                f"'{field}" if _is_formula_injection_candidate(field) else field
                for field in fieldnames
            ]
        )
    for record in records:
        append_row([_cell_text(record.get(field)) for field in fieldnames])
    return b"".join(output_parts)


def _serialize_json_to_csv(request: TransformationInput) -> bytes:
    if not isinstance(request.payload, bytes):
        raise JsonCsvMalformedInputError("JSON to CSV transformation input must contain bytes.")
    options = request.options
    limit_names = (
        "max_input_bytes",
        "max_output_bytes",
        "max_rows",
        "max_columns",
        "max_cells",
        "max_cell_bytes",
        "max_depth",
    )
    limits: dict[str, int] = {}
    for option_name in limit_names:
        option_value = options.get(option_name)
        if not isinstance(option_value, int) or isinstance(option_value, bool):
            raise JsonCsvMalformedInputError(f"JSON transformation requires {option_name}.")
        limits[option_name] = option_value
    encoding = options.get("encoding")
    delimiter = options.get("delimiter")
    include_header = options.get("include_header")
    if (
        not isinstance(encoding, str)
        or not isinstance(delimiter, str)
        or not isinstance(include_header, bool)
    ):
        raise JsonCsvMalformedInputError("JSON encoding and CSV output options are required.")
    return serialize_json_as_csv(
        request.payload,
        encoding=encoding,
        delimiter=delimiter,
        include_header=include_header,
        **limits,
    )


async def transform_json_file(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    settings: Settings,
) -> JsonCsvTransformationResult:
    """Execute a claimed JSON-to-CSV job against its immutable stored source asset."""

    if session.in_transaction():
        raise RuntimeError("JSON CSV transformation loading requires an idle session.")

    async with session.begin():
        row = await session.execute(
            select(XlsxCsvTransformation, FileAsset)
            .join(FileAsset, FileAsset.id == XlsxCsvTransformation.source_file_asset_id)
            .where(
                XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
            )
        )
        transformation_and_asset = row.one_or_none()
        if transformation_and_asset is None:
            raise JsonCsvMalformedInputError("The claimed operation has no source transformation.")
        transformation, source_asset = transformation_and_asset
        if (
            transformation.transformation_identifier != JSON_TO_CSV_TRANSFORMATION_ID
            or transformation.worksheet_id is not None
        ):
            raise JsonCsvMalformedInputError("The claimed operation is not a JSON to CSV job.")
        if source_asset.status != FileAssetStatus.AVAILABLE:
            raise JsonCsvMalformedInputError("The JSON source asset is unavailable.")
        if (
            source_asset.original_extension is None
            or source_asset.original_extension.casefold().lstrip(".") != "json"
            or source_asset.storage_backend is None
            or source_asset.storage_key is None
        ):
            raise JsonCsvMalformedInputError("The source asset is not an available JSON file.")
        if source_asset.size_bytes > settings.processing_csv_max_input_bytes:
            raise JsonCsvResourceLimitError("JSON input exceeds the configured size limit.")

        transformation_id = transformation.id
        source_asset_id = source_asset.id
        storage_backend = source_asset.storage_backend
        storage_key = source_asset.storage_key
        source_size_bytes = source_asset.size_bytes
        source_sha256 = source_asset.sha256
        if source_sha256 is None:
            raise JsonCsvSourceIntegrityError("JSON source checksum is missing.")
        options: dict[str, Any] = dict(transformation.transformation_options or {})

    storage = create_storage_backend_for(storage_backend, settings)
    try:
        stored_source = await storage.inspect(storage_key)
    except StorageObjectNotFoundError as error:
        raise JsonCsvSourceIntegrityError("JSON source object is missing.") from error
    if stored_source.size_bytes != source_size_bytes or stored_source.sha256 != source_sha256:
        raise JsonCsvSourceIntegrityError("Stored JSON bytes do not match source metadata.")
    with tempfile.TemporaryDirectory(prefix="forgestruct-json-csv-input-") as directory:
        source_path = Path(directory) / "source.json"
        await storage.copy_to(storage_key, source_path)
        if source_path.stat().st_size != source_size_bytes:
            raise JsonCsvSourceIntegrityError("Copied JSON size does not match source metadata.")
        if source_path.stat().st_size > settings.processing_csv_max_input_bytes:
            raise JsonCsvResourceLimitError("JSON input exceeds the configured size limit.")
        payload = await asyncio.to_thread(source_path.read_bytes)
    if hashlib.sha256(payload).hexdigest() != source_sha256:
        raise JsonCsvSourceIntegrityError("Copied JSON bytes do not match source metadata.")

    options.update(
        {
            "max_input_bytes": settings.processing_csv_max_input_bytes,
            "max_output_bytes": settings.processing_csv_max_output_bytes,
            "max_rows": settings.processing_csv_max_rows,
            "max_columns": settings.processing_csv_max_columns,
            "max_cells": settings.processing_csv_max_cells,
            "max_cell_bytes": settings.processing_csv_max_cell_bytes,
            "max_depth": 64,
        }
    )
    transformation_input = TransformationInput(
        source_format=TransformationFormat.JSON,
        target_format=TransformationFormat.CSV,
        payload=payload,
        options=options,
        provenance={
            "source_file_asset_id": str(source_asset_id),
            "source_sha256": source_sha256,
        },
    )
    from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY

    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format=TransformationFormat.JSON,
        target_format=TransformationFormat.CSV,
        transformation_id=JSON_TO_CSV_TRANSFORMATION_ID,
    )
    output = await execute_transformation_in_sandbox(
        plan,
        transformation_input,
        settings=settings,
    )
    return JsonCsvTransformationResult(
        transformation_id=transformation_id,
        csv_bytes=output.content,
        transformation_output=output,
    )
