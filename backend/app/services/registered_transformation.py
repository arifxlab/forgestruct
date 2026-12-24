"""Execution of registry-backed file transformations on durable worker claims."""

import asyncio
import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.transformation_adapters import PersistedWorkbook, PersistedWorksheet
from backend.app.services.transformation_engine import (
    TransformationExecutionResult,
    TransformationFormat,
    TransformationInput,
    UnsupportedTransformationError,
)
from backend.app.services.transformation_process import execute_transformation_in_sandbox
from backend.app.services.xlsx_csv_transformer import XLSX_CSV_TRANSFORMATION_REGISTRY
from backend.app.storage.factory import create_storage_backend_for


class RegisteredTransformationIntegrityError(RuntimeError):
    """Raised when a durable transformation request or source is inconsistent."""


class RegisteredTransformationSourceUnavailableError(RuntimeError):
    """Raised when the source asset is not available to the worker."""


@dataclass(frozen=True, slots=True)
class RegisteredTransformationResult:
    transformation_id: UUID
    transformation_output: TransformationExecutionResult


async def _load_persisted_workbook(
    session: AsyncSession,
    *,
    source_asset: FileAsset,
) -> PersistedWorkbook:
    extraction = await session.scalar(
        select(XlsxExtraction).where(XlsxExtraction.file_asset_id == source_asset.id)
    )
    if extraction is None or extraction.source_sha256 != source_asset.sha256:
        raise RegisteredTransformationIntegrityError(
            "The persisted workbook does not match the source file provenance."
        )
    completed_operation_id = await session.scalar(
        select(ProcessingOperation.id).where(
            ProcessingOperation.file_asset_id == source_asset.id,
            ProcessingOperation.operation_type == ProcessingOperationType.XLSX_EXTRACTION,
            ProcessingOperation.status == ProcessingOperationStatus.COMPLETED,
        )
    )
    if completed_operation_id is None:
        raise RegisteredTransformationIntegrityError("The workbook extraction is not complete.")

    worksheets = list(
        await session.scalars(
            select(XlsxExtractionWorksheet)
            .where(XlsxExtractionWorksheet.extraction_id == extraction.id)
            .order_by(XlsxExtractionWorksheet.ordinal)
        )
    )
    persisted_worksheets: list[PersistedWorksheet] = []
    for worksheet in worksheets:
        cells = list(
            await session.scalars(
                select(XlsxExtractionCell)
                .where(XlsxExtractionCell.worksheet_id == worksheet.id)
                .order_by(XlsxExtractionCell.row_index, XlsxExtractionCell.column_index)
            )
        )
        persisted_worksheets.append(PersistedWorksheet(worksheet=worksheet, cells=cells))
    return PersistedWorkbook(
        extraction_title=extraction.title,
        extraction_creator=extraction.creator,
        date_system=extraction.date_system,
        worksheets=persisted_worksheets,
    )


def _limits_for_source(settings: Settings, source_format: TransformationFormat) -> int:
    if source_format == TransformationFormat.XLSX:
        return settings.processing_xlsx_max_input_bytes
    return settings.processing_csv_max_input_bytes


def _execution_limits(
    settings: Settings,
    *,
    source_format: TransformationFormat,
    target_format: TransformationFormat,
) -> dict[str, int]:
    if source_format == TransformationFormat.XLSX:
        return {"max_output_bytes": settings.processing_xlsx_max_output_bytes}
    limits = {
        "max_input_bytes": settings.processing_csv_max_input_bytes,
        "max_output_bytes": settings.processing_csv_max_output_bytes,
        "max_rows": settings.processing_csv_max_rows,
        "max_columns": settings.processing_csv_max_columns,
        "max_cells": settings.processing_csv_max_cells,
        "max_cell_bytes": settings.processing_csv_max_cell_bytes,
        "max_depth": 64,
    }
    if target_format == TransformationFormat.XLSX:
        limits["max_output_bytes"] = settings.processing_xlsx_max_output_bytes
        limits["max_rows"] = min(limits["max_rows"], 1_048_575)
        limits["max_columns"] = min(limits["max_columns"], 16_384)
    return limits


async def execute_registered_transformation(
    session: AsyncSession,
    claim: ProcessingClaim,
    *,
    settings: Settings,
) -> RegisteredTransformationResult:
    """Run one non-worksheet transformation against a durable operation claim."""

    if session.in_transaction():
        raise RuntimeError("Transformation source loading requires an idle session.")

    async with session.begin():
        row = await session.execute(
            select(XlsxCsvTransformation, FileAsset)
            .join(FileAsset, FileAsset.id == XlsxCsvTransformation.source_file_asset_id)
            .where(
                XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                XlsxCsvTransformation.source_file_asset_id == claim.file_asset_id,
            )
        )
        record = row.one_or_none()
        if record is None:
            raise RegisteredTransformationIntegrityError(
                "The claimed operation has no source transformation record."
            )
        transformation, source_asset = record
        if transformation.worksheet_id is not None:
            raise RegisteredTransformationIntegrityError(
                "A registered file conversion cannot reference a worksheet."
            )
        if source_asset.status != FileAssetStatus.AVAILABLE:
            raise RegisteredTransformationSourceUnavailableError(
                "The source file asset is unavailable."
            )
        capability = next(
            (
                item
                for item in XLSX_CSV_TRANSFORMATION_REGISTRY.capabilities()
                if item.identifier == transformation.transformation_identifier
            ),
            None,
        )
        if capability is None:
            raise UnsupportedTransformationError("The admitted transformation is not registered.")
        if (
            source_asset.original_extension is None
            or source_asset.original_extension.casefold().lstrip(".")
            != capability.source_format.value
        ):
            raise RegisteredTransformationIntegrityError(
                "The source file format no longer matches the admitted transformation."
            )
        if source_asset.size_bytes > _limits_for_source(settings, capability.source_format):
            raise RegisteredTransformationIntegrityError("The source file exceeds its size limit.")
        if source_asset.sha256 is None:
            raise RegisteredTransformationIntegrityError("The source checksum is missing.")

        transformation_id = transformation.id
        transformation_identifier = transformation.transformation_identifier
        source_asset_id = source_asset.id
        source_sha256 = source_asset.sha256
        source_backend = source_asset.storage_backend
        source_key = source_asset.storage_key
        saved_options = dict(transformation.transformation_options or {})
        persisted_workbook = (
            await _load_persisted_workbook(session, source_asset=source_asset)
            if capability.source_format == TransformationFormat.XLSX
            else None
        )

    options = {
        **saved_options,
        **_execution_limits(
            settings,
            source_format=capability.source_format,
            target_format=capability.target_format,
        ),
    }
    if capability.source_format == TransformationFormat.XLSX:
        payload: object = persisted_workbook
    else:
        if source_backend is None or source_key is None:
            raise RegisteredTransformationSourceUnavailableError(
                "The source asset has no stored content."
            )
        storage = create_storage_backend_for(source_backend, settings)
        with tempfile.TemporaryDirectory(prefix="forgestruct-transformation-input-") as directory:
            source_path = Path(directory) / f"source.{capability.source_format.value}"
            await storage.copy_to(source_key, source_path)
            if source_path.stat().st_size > settings.processing_csv_max_input_bytes:
                raise RegisteredTransformationIntegrityError(
                    "The source file exceeds its size limit."
                )
            source_bytes = await asyncio.to_thread(source_path.read_bytes)
        if hashlib.sha256(source_bytes).hexdigest() != source_sha256:
            raise RegisteredTransformationIntegrityError(
                "The stored source checksum does not match the registered file."
            )
        payload = source_bytes

    request = TransformationInput(
        source_format=capability.source_format,
        target_format=capability.target_format,
        payload=payload,
        options=options,
        provenance={
            "source_file_asset_id": str(source_asset_id),
            "source_sha256": source_sha256,
        },
    )
    plan = XLSX_CSV_TRANSFORMATION_REGISTRY.plan(
        source_format=capability.source_format,
        target_format=capability.target_format,
        transformation_id=transformation_identifier,
    )
    output = await execute_transformation_in_sandbox(plan, request, settings=settings)
    return RegisteredTransformationResult(
        transformation_id=transformation_id,
        transformation_output=output,
    )
