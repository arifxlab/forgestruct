import asyncio
import csv
import hashlib
import json
import tempfile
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

CSV_TO_JSON_TRANSFORMATION_ID = "csv-to-json"


class CsvJsonTransformationError(ValueError):
    """Base exception for CSV to JSON input and resource validation failures."""


class CsvJsonMalformedInputError(CsvJsonTransformationError):
    """Raised when CSV contents cannot be parsed into consistent JSON records."""


class CsvJsonResourceLimitError(CsvJsonTransformationError):
    """Raised when CSV input or generated JSON exceeds configured processing limits."""


class CsvJsonSourceIntegrityError(RuntimeError):
    """Raised when the stored CSV bytes differ from registered source metadata."""


@dataclass(frozen=True, slots=True)
class CsvJsonTransformationResult:
    transformation_id: UUID
    json_bytes: bytes
    transformation_output: TransformationExecutionResult


def serialize_csv_as_json(
    payload: bytes,
    *,
    encoding: str = "utf-8-sig",
    delimiter: str = ",",
    has_header: bool = True,
    max_output_bytes: int = 20 * 1024 * 1024,
    max_rows: int = 100_000,
    max_cells: int = 1_000_000,
) -> bytes:
    """Parse bounded CSV and serialize deterministic JSON without coercing cell values."""

    if not isinstance(payload, bytes):
        raise CsvJsonMalformedInputError("CSV input must be bytes.")
    if encoding not in {"utf-8", "utf-8-sig"}:
        raise CsvJsonMalformedInputError("CSV encoding must be UTF-8 or UTF-8 with a BOM.")
    if (
        not isinstance(delimiter, str)
        or len(delimiter) != 1
        or delimiter in {'"', "\r", "\n", "\x00"}
    ):
        raise CsvJsonMalformedInputError("CSV delimiter must be one non-quote character.")
    if not isinstance(has_header, bool):
        raise CsvJsonMalformedInputError("CSV header option must be a boolean.")
    if any(
        not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0
        for limit in (max_output_bytes, max_rows, max_cells)
    ):
        raise CsvJsonMalformedInputError("CSV transformation limits must be positive integers.")

    try:
        text = payload.decode(encoding, errors="strict")
    except (LookupError, UnicodeError) as error:
        raise CsvJsonMalformedInputError(
            "CSV input is not valid for the selected encoding."
        ) from error

    output_parts: list[str] = []
    output_size = 0
    output_record_count = 0
    headers: list[str] | None = None
    parsed_rows = 0
    parsed_cells = 0

    def append_output(fragment: str) -> None:
        nonlocal output_size
        encoded_size = len(fragment.encode("utf-8"))
        if output_size + encoded_size > max_output_bytes:
            raise CsvJsonResourceLimitError(
                "Generated JSON exceeds the configured output size limit."
            )
        output_parts.append(fragment)
        output_size += encoded_size

    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
    append_output("[")
    try:
        reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for row in reader:
            parsed_rows += 1
            parsed_cells += len(row)
            if parsed_rows > max_rows or parsed_cells > max_cells:
                raise CsvJsonResourceLimitError("CSV input exceeds configured row or cell limits.")

            if has_header and headers is None:
                if not row or any(not heading.strip() for heading in row):
                    raise CsvJsonMalformedInputError("CSV headers must be non-empty.")
                if len(set(row)) != len(row):
                    raise CsvJsonMalformedInputError("CSV headers must be unique.")
                headers = row
                continue

            if headers is None:
                record: dict[str, str] | list[str] = row
            else:
                if len(row) != len(headers):
                    raise CsvJsonMalformedInputError(
                        "CSV data rows must have the same number of columns as the header."
                    )
                record = dict(zip(headers, row, strict=True))

            if output_record_count:
                append_output(",")
            for fragment in encoder.iterencode(record):
                append_output(fragment)
            output_record_count += 1
    except csv.Error as error:
        raise CsvJsonMalformedInputError("CSV input is malformed.") from error

    append_output("]\n")
    return "".join(output_parts).encode("utf-8")


def _serialize_csv_to_json(request: TransformationInput) -> bytes:
    if not isinstance(request.payload, bytes):
        raise CsvJsonMalformedInputError("CSV to JSON transformation input must contain bytes.")
    options = request.options
    limits: dict[str, int] = {}
    for option_name in ("max_output_bytes", "max_rows", "max_cells"):
        option_value = options.get(option_name)
        if not isinstance(option_value, int) or isinstance(option_value, bool):
            raise CsvJsonMalformedInputError(f"CSV transformation requires {option_name}.")
        limits[option_name] = option_value
    encoding = options.get("encoding")
    delimiter = options.get("delimiter")
    has_header = options.get("has_header")
    if (
        not isinstance(encoding, str)
        or not isinstance(delimiter, str)
        or not isinstance(has_header, bool)
    ):
        raise CsvJsonMalformedInputError("CSV encoding and delimiter options are required.")

    return serialize_csv_as_json(
        request.payload,
        encoding=encoding,
        delimiter=delimiter,
        has_header=has_header,
        **limits,
    )


async def transform_csv_file(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    settings: Settings,
) -> CsvJsonTransformationResult:
    """Execute a claimed CSV-to-JSON job against its immutable stored source asset."""

    if session.in_transaction():
        raise RuntimeError("CSV JSON transformation loading requires an idle session.")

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
            raise CsvJsonMalformedInputError("The claimed operation has no source transformation.")
        transformation, source_asset = transformation_and_asset
        if (
            transformation.transformation_identifier != CSV_TO_JSON_TRANSFORMATION_ID
            or transformation.worksheet_id is not None
        ):
            raise CsvJsonMalformedInputError("The claimed operation is not a CSV to JSON job.")
        if source_asset.status != FileAssetStatus.AVAILABLE:
            raise CsvJsonMalformedInputError("The CSV source asset is unavailable.")
        if (
            source_asset.original_extension is None
            or source_asset.original_extension.casefold().lstrip(".") != "csv"
            or source_asset.storage_backend is None
            or source_asset.storage_key is None
        ):
            raise CsvJsonMalformedInputError("The source asset is not an available CSV file.")
        if source_asset.size_bytes > settings.processing_csv_max_input_bytes:
            raise CsvJsonResourceLimitError("CSV input exceeds the configured size limit.")

        transformation_id = transformation.id
        source_asset_id = source_asset.id
        storage_backend = source_asset.storage_backend
        storage_key = source_asset.storage_key
        source_size_bytes = source_asset.size_bytes
        source_sha256 = source_asset.sha256
        if source_sha256 is None:
            raise CsvJsonSourceIntegrityError("CSV source checksum is missing.")
        options: dict[str, Any] = dict(transformation.transformation_options or {})

    storage = create_storage_backend_for(storage_backend, settings)
    try:
        stored_source = await storage.inspect(storage_key)
    except StorageObjectNotFoundError as error:
        raise CsvJsonSourceIntegrityError("CSV source object is missing.") from error
    if stored_source.size_bytes != source_size_bytes or stored_source.sha256 != source_sha256:
        raise CsvJsonSourceIntegrityError("Stored CSV bytes do not match source metadata.")
    with tempfile.TemporaryDirectory(prefix="forgestruct-csv-json-input-") as directory:
        source_path = Path(directory) / "source.csv"
        await storage.copy_to(storage_key, source_path)
        if source_path.stat().st_size != source_size_bytes:
            raise CsvJsonSourceIntegrityError("Copied CSV size does not match source metadata.")
        if source_path.stat().st_size > settings.processing_csv_max_input_bytes:
            raise CsvJsonResourceLimitError("CSV input exceeds the configured size limit.")
        payload = await asyncio.to_thread(source_path.read_bytes)
    if hashlib.sha256(payload).hexdigest() != source_sha256:
        raise CsvJsonSourceIntegrityError("Copied CSV bytes do not match source metadata.")

    options.update(
        {
            "max_output_bytes": settings.processing_csv_max_output_bytes,
            "max_rows": settings.processing_csv_max_rows,
            "max_cells": settings.processing_csv_max_cells,
        }
    )
    transformation_input = TransformationInput(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        payload=payload,
        options=options,
        provenance={
            "source_file_asset_id": str(source_asset_id),
            "source_sha256": source_sha256,
        },
    )
    from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY

    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format=TransformationFormat.CSV,
        target_format=TransformationFormat.JSON,
        transformation_id=CSV_TO_JSON_TRANSFORMATION_ID,
    )
    output = await execute_transformation_in_sandbox(
        plan,
        transformation_input,
        settings=settings,
    )
    return CsvJsonTransformationResult(
        transformation_id=transformation_id,
        json_bytes=output.content,
        transformation_output=output,
    )
