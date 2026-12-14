import asyncio
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.docx_extraction import DocxExtraction
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.txt_extraction import TxtExtraction
from backend.app.models.xlsx_extraction import XlsxExtraction
from backend.app.services.file_format_detection import DetectedFileFormat, detect_file_format
from backend.app.services.xlsx_extraction import XlsxInputDirectory
from backend.app.storage.factory import create_storage_backend_for
from backend.app.storage.protocols import StorageBackend


class ProcessingOperationAdmissionError(Exception):
    """Base exception for processing operation admission failures."""


class ProcessingAssetNotFoundError(ProcessingOperationAdmissionError):
    """Raised when the requested file asset does not exist."""


class ProcessingAssetNotAvailableError(ProcessingOperationAdmissionError):
    """Raised when the requested file asset is not available."""


class PdfExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when a PDF extraction result already exists."""


class DocxExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when a DOCX extraction result already exists."""


class XlsxExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when an XLSX extraction result already exists."""


class ProcessingOperationAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when an operation of the requested type already exists."""


class UnsupportedXlsxAssetFormatError(ProcessingOperationAdmissionError):
    """Raised when an available asset is not a supported XLSX package."""


class XlsxAssetInputLimitError(ProcessingOperationAdmissionError):
    """Raised when an XLSX admission candidate exceeds the configured input size."""


class TxtExtractionAlreadyExistsError(ProcessingOperationAdmissionError):
    """Raised when a text extraction result already exists."""


async def _copy_stored_asset(
    storage_backend: StorageBackend,
    storage_key: str,
    destination: Path,
) -> None:
    copy_task = asyncio.create_task(storage_backend.copy_to(storage_key, destination))
    try:
        await asyncio.shield(copy_task)
    except asyncio.CancelledError:
        while not copy_task.done():
            try:
                await asyncio.shield(copy_task)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        with suppress(BaseException):
            copy_task.result()
        raise


async def admit_pdf_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist a durable PDF extraction operation for an available file asset.

    The service owns its database transaction. The caller must provide a
    session without an already active transaction.
    The file asset row lock serializes concurrent admissions for the same
    asset. The database unique constraint remains the final integrity guard.
    """

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )
        if asset.storage_backend is None or asset.storage_key is None:
            raise ProcessingAssetNotAvailableError(
                "The available file asset has no storage locator."
            )

        existing_extraction = await session.scalar(
            select(PdfExtraction.id).where(PdfExtraction.file_asset_id == file_asset_id)
        )

        if existing_extraction is not None:
            raise PdfExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a PDF extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.PDF_EXTRACTION,
            )
        )

        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a PDF extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.PDF_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation


async def admit_docx_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist a durable DOCX extraction operation for an available asset."""

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )

        existing_extraction = await session.scalar(
            select(DocxExtraction.id).where(DocxExtraction.file_asset_id == file_asset_id)
        )
        if existing_extraction is not None:
            raise DocxExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a DOCX extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.DOCX_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a DOCX extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.DOCX_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation


async def admit_txt_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist one plain-text extraction operation for an available asset."""

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )
        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")
        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )
        if asset.storage_backend is None or asset.storage_key is None:
            raise ProcessingAssetNotAvailableError(
                "The available file asset has no storage locator."
            )

        existing_extraction = await session.scalar(
            select(TxtExtraction.id).where(TxtExtraction.file_asset_id == file_asset_id)
        )
        if existing_extraction is not None:
            raise TxtExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a text extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.TXT_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a text extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.TXT_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation


async def admit_xlsx_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> ProcessingOperation:
    """Validate stored bytes, then persist an XLSX operation for an available asset."""

    if session.in_transaction():
        raise RuntimeError(
            "Processing operation admission requires a session without an active transaction."
        )

    effective_settings = settings or get_settings()
    async with session.begin():
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )
        if asset.storage_backend is None or asset.storage_key is None:
            raise ProcessingAssetNotAvailableError(
                "The available file asset has no storage locator."
            )

        existing_extraction = await session.scalar(
            select(XlsxExtraction.id).where(XlsxExtraction.file_asset_id == file_asset_id)
        )
        if existing_extraction is not None:
            raise XlsxExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has an XLSX extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.XLSX_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has an XLSX extraction operation."
            )

        storage_backend_name: str = asset.storage_backend
        storage_key: str = asset.storage_key
        asset_size_bytes = asset.size_bytes

    if asset_size_bytes > effective_settings.processing_xlsx_max_input_bytes:
        raise XlsxAssetInputLimitError("XLSX input exceeds the configured size limit.")

    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    input_directory = XlsxInputDirectory()
    try:
        temporary_asset = input_directory.path / "asset.xlsx"
        await _copy_stored_asset(storage, storage_key, temporary_asset)
        detection_task = asyncio.create_task(
            asyncio.to_thread(
                detect_file_format,
                temporary_asset,
                settings=effective_settings,
                max_input_bytes=effective_settings.processing_xlsx_max_input_bytes,
            )
        )
        try:
            detection = await asyncio.shield(detection_task)
        except asyncio.CancelledError:
            while not detection_task.done():
                try:
                    await asyncio.shield(detection_task)
                except asyncio.CancelledError:
                    continue
                except BaseException:
                    break
            with suppress(BaseException):
                detection_task.result()
            raise
        if detection.file_format != DetectedFileFormat.XLSX:
            raise UnsupportedXlsxAssetFormatError(
                "The file asset is not a supported XLSX workbook."
            )
    finally:
        input_directory.cleanup_if_caller_owned()

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )

        if asset is None:
            raise ProcessingAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise ProcessingAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for processing."
            )

        existing_extraction = await session.scalar(
            select(XlsxExtraction.id).where(XlsxExtraction.file_asset_id == file_asset_id)
        )
        if existing_extraction is not None:
            raise XlsxExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has an XLSX extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.XLSX_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise ProcessingOperationAlreadyExistsError(
                f"File asset '{file_asset_id}' already has an XLSX extraction operation."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.XLSX_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation
