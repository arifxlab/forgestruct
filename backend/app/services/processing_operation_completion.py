"""Atomic persistence and completion of durable extraction operations."""

from uuid import UUID, uuid4

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    ReconstructionCheckpointStatus,
    ReconstructionJobStatus,
    ReconstructionMode,
    ReconstructionOutcome,
    ReconstructionRepairStatus,
    ReconstructionStage,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.pdf_extraction import PdfExtraction, PdfExtractionPage
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionJob,
    ReconstructionPlan,
    ReconstructionRepairAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)
from backend.app.services.csv_extraction import CsvExtractionResult
from backend.app.services.docx_extraction import DocxExtractionResult
from backend.app.services.extraction_contract import EXTRACTOR_VERSIONS, ExtractionProvenance
from backend.app.services.pdf_extraction import PdfExtractionResult
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.txt_extraction import TxtExtractionResult
from backend.app.services.xlsx_extraction import XlsxExtractionResult

_XLSX_CELL_INSERT_BATCH_SIZE = 500
_CSV_ROW_INSERT_BATCH_SIZE = 250
_TXT_LINE_INSERT_BATCH_SIZE = 500


class ProcessingCompletionError(RuntimeError):
    """Base exception for processing completion failures."""


class ProcessingCompletionTransactionError(ProcessingCompletionError):
    """Raised when the completion service does not own the transaction."""


class ProcessingCompletionLeaseLostError(ProcessingCompletionError):
    """Raised when a worker no longer owns a valid processing lease."""


async def complete_reconstruction_analysis_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> ProcessingOperation:
    """Complete analysis only after durable report/plan lineage is verified."""

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )
    if (
        claim.operation_type != ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
    ):
        raise ValueError("Reconstruction analysis completion requires a job-owned claim.")

    from backend.app.services.reconstruction_workflow import complete_analysis_only_job

    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob)
            .where(ReconstructionJob.id == claim.reconstruction_job_id)
            .with_for_update()
        )
    if job is None:
        raise ProcessingCompletionLeaseLostError("The reconstruction analysis job is missing.")
    if job.reconstruction_mode == ReconstructionMode.ANALYSIS_ONLY:
        await complete_analysis_only_job(session, job.id, claim)
        async with session.begin():
            operation = await session.scalar(
                select(ProcessingOperation).where(
                    ProcessingOperation.id == claim.operation_id,
                    ProcessingOperation.status == ProcessingOperationStatus.COMPLETED,
                )
            )
            if operation is None:
                raise ProcessingCompletionLeaseLostError(
                    "Analysis-only completion did not finish its durable operation."
                )
            return operation

    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob)
            .where(
                ReconstructionJob.id == claim.reconstruction_job_id,
                ReconstructionJob.status.in_(
                    {ReconstructionJobStatus.RUNNING, ReconstructionJobStatus.SUCCEEDED}
                ),
                ReconstructionJob.current_stage.is_(None),
                ReconstructionJob.reconstruction_mode == ReconstructionMode.RECONSTRUCTION,
            )
            .with_for_update()
        )
        if job is None:
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction analysis job is no longer active."
            )
        checkpoints = (
            await session.scalars(
                select(ReconstructionStageCheckpoint).where(
                    ReconstructionStageCheckpoint.reconstruction_job_id == job.id
                )
            )
        ).all()
        checkpoint_statuses = {checkpoint.stage: checkpoint.status for checkpoint in checkpoints}
        required_stages = {
            ReconstructionStage.CLASSIFICATION,
            ReconstructionStage.ASSET_DEPENDENCY_ANALYSIS,
            ReconstructionStage.BEHAVIOR_UI_ANALYSIS,
            ReconstructionStage.PLANNING,
        }
        if any(
            checkpoint_statuses.get(stage) != ReconstructionCheckpointStatus.SUCCEEDED
            for stage in required_stages
        ):
            raise ProcessingCompletionLeaseLostError(
                "Reconstruction analysis checkpoints are incomplete."
            )
        report = await session.get(AnalysisReport, job.analysis_report_id)
        plan = await session.get(ReconstructionPlan, job.reconstruction_plan_id)
        if (
            report is None
            or plan is None
            or report.reconstruction_job_id != job.id
            or report.revision <= 1
            or report.source_manifest_sha256 != job.manifest_sha256
            or plan.reconstruction_job_id != job.id
            or plan.source_manifest_sha256 != job.manifest_sha256
            or plan.analysis_report_id != report.id
            or plan.analysis_report_revision != report.revision
            or plan.analysis_report_sha256 != report.content_sha256
            or plan.strategy != job.strategy
        ):
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction plan does not match the pinned enriched report."
            )
        try:
            report_sha256 = canonical_artifact_sha256(
                report.payload,
                payload_schema_version=report.payload_schema_version,
                canonicalization_version=report.canonicalization_version,
            )
            plan_sha256 = canonical_artifact_sha256(
                plan.payload,
                payload_schema_version=plan.payload_schema_version,
                canonicalization_version=plan.canonicalization_version,
            )
        except ValueError as error:
            raise ProcessingCompletionLeaseLostError(
                "Analysis artifacts cannot be canonically verified."
            ) from error
        if report_sha256 != report.content_sha256 or plan_sha256 != plan.content_sha256:
            raise ProcessingCompletionLeaseLostError("An analysis artifact hash is invalid.")

        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == job.id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_ANALYSIS,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction analysis processing lease is no longer current."
            )
        generation_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == job.id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_GENERATION,
                ProcessingOperation.status.in_(
                    {
                        ProcessingOperationStatus.PENDING,
                        ProcessingOperationStatus.PROCESSING,
                        ProcessingOperationStatus.COMPLETED,
                    }
                ),
            )
        )
        if generation_operation is None:
            raise ProcessingCompletionLeaseLostError(
                "Planning did not dispatch the durable generation operation."
            )
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()
        return operation


class ProcessingCompletionAssetNotFoundError(ProcessingCompletionError):
    """Raised when the target file asset does not exist."""


class ProcessingCompletionAssetNotAvailableError(ProcessingCompletionError):
    """Raised when the target file asset is not available for extraction."""


class ProcessingCompletionAlreadyExistsError(ProcessingCompletionError):
    """Raised when the file asset already has a persisted extraction result."""


def _validate_asset(asset: FileAsset | None, file_asset_id: UUID) -> FileAsset:
    if asset is None:
        raise ProcessingCompletionAssetNotFoundError(
            f"File asset '{file_asset_id}' does not exist."
        )

    if asset.status != FileAssetStatus.AVAILABLE:
        raise ProcessingCompletionAssetNotAvailableError(
            f"File asset '{file_asset_id}' is not available for extraction."
        )

    return asset


async def complete_processing_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: (
        PdfExtractionResult
        | DocxExtractionResult
        | XlsxExtractionResult
        | CsvExtractionResult
        | TxtExtractionResult
    ),
) -> PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction | TxtExtraction:
    """Atomically complete a claimed operation and persist its format-specific result.

    This service owns its database transaction. The caller must provide a
    session without an already active transaction.
    """

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )

    operation_type = ProcessingOperationType(claim.operation_type)
    if operation_type not in {
        ProcessingOperationType.PDF_EXTRACTION,
        ProcessingOperationType.DOCX_EXTRACTION,
        ProcessingOperationType.XLSX_EXTRACTION,
        ProcessingOperationType.CSV_EXTRACTION,
        ProcessingOperationType.TXT_EXTRACTION,
    }:
        raise ValueError("The processing completion service does not support this operation type.")
    file_asset_id = claim.file_asset_id
    if file_asset_id is None:
        raise ValueError("File extraction completion requires a file-asset processing claim.")

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )
        asset = _validate_asset(asset, file_asset_id)
        if asset.sha256 is None:
            raise ProcessingCompletionAssetNotAvailableError(
                "The available file asset has no source checksum."
            )
        provenance = ExtractionProvenance(
            file_asset_id=asset.id,
            processing_operation_id=claim.operation_id,
            source_sha256=asset.sha256,
            extractor_version=EXTRACTOR_VERSIONS[operation_type],
        )

        statement = (
            update(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == operation_type,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .values(
                status=ProcessingOperationStatus.COMPLETED,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=None,
                last_error_code=None,
                last_error=None,
                last_attempt_finished_at=func.clock_timestamp(),
            )
            .returning(ProcessingOperation.id)
        )

        completed_operation_id = (await session.execute(statement)).scalar_one_or_none()
        if completed_operation_id is None:
            raise ProcessingCompletionLeaseLostError(
                "Processing lease is expired or no longer owned by this worker."
            )

        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(PdfExtraction.id).where(PdfExtraction.file_asset_id == file_asset_id)
            )
        elif operation_type == ProcessingOperationType.DOCX_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(DocxExtraction.id).where(DocxExtraction.file_asset_id == file_asset_id)
            )
        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(XlsxExtraction.id).where(XlsxExtraction.file_asset_id == file_asset_id)
            )
        elif operation_type == ProcessingOperationType.CSV_EXTRACTION:
            existing_extraction_id = await session.scalar(
                select(CsvExtraction.id).where(CsvExtraction.file_asset_id == file_asset_id)
            )
        else:
            existing_extraction_id = await session.scalar(
                select(TxtExtraction.id).where(TxtExtraction.file_asset_id == file_asset_id)
            )
        if existing_extraction_id is not None:
            raise ProcessingCompletionAlreadyExistsError(
                f"File asset '{claim.file_asset_id}' already has an extraction for this operation."
            )

        extraction: PdfExtraction | DocxExtraction | XlsxExtraction | CsvExtraction | TxtExtraction
        if operation_type == ProcessingOperationType.PDF_EXTRACTION:
            if not isinstance(result, PdfExtractionResult):
                raise TypeError("PDF extraction completion requires a PDF result.")
            extraction = PdfExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=result.metadata.title,
                author=result.metadata.author,
                subject=result.metadata.subject,
                creator=result.metadata.creator,
                producer=result.metadata.producer,
                page_count=result.page_count,
                pages=[
                    PdfExtractionPage(
                        page_number=page.page_number,
                        text=page.text,
                    )
                    for page in result.pages
                ],
            )
        elif operation_type == ProcessingOperationType.DOCX_EXTRACTION:
            if not isinstance(result, DocxExtractionResult):
                raise TypeError("DOCX extraction completion requires a DOCX result.")
            properties = result.properties
            extraction = DocxExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=properties.title,
                subject=properties.subject,
                author=properties.author,
                keywords=properties.keywords,
                comments=properties.comments,
                category=properties.category,
                content_status=properties.content_status,
                identifier=properties.identifier,
                language=properties.language,
                last_modified_by=properties.last_modified_by,
                last_printed=properties.last_printed,
                document_created_at=properties.created,
                document_modified_at=properties.modified,
                revision=properties.revision,
                version=properties.version,
                blocks=[
                    DocxExtractionBlock(
                        sequence_number=block.sequence_number,
                        block_type=block.block_type,
                        style=block.style,
                        text=block.text,
                        table_data=(
                            [list(row) for row in block.table_data]
                            if block.table_data is not None
                            else None
                        ),
                    )
                    for block in result.blocks
                ],
            )
        elif operation_type == ProcessingOperationType.XLSX_EXTRACTION:
            if not isinstance(result, XlsxExtractionResult):
                raise TypeError("XLSX extraction completion requires an XLSX result.")
            metadata = result.metadata
            extraction = XlsxExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=provenance.processing_operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                title=metadata.title,
                creator=metadata.creator,
                workbook_created_at=metadata.created,
                workbook_modified_at=metadata.modified,
                date_system=metadata.date_system,
            )
            session.add(extraction)
            await session.flush()

            worksheet_rows: list[XlsxExtractionWorksheet] = []
            for worksheet in result.worksheets:
                worksheet_rows.append(
                    XlsxExtractionWorksheet(
                        extraction_id=extraction.id,
                        ordinal=worksheet.ordinal,
                        name=worksheet.name,
                        visibility=worksheet.visibility,
                        min_row=worksheet.min_row,
                        max_row=worksheet.max_row,
                        min_column=worksheet.min_column,
                        max_column=worksheet.max_column,
                    )
                )
            session.add_all(worksheet_rows)
            await session.flush()

            for worksheet_result, worksheet_row in zip(
                result.worksheets,
                worksheet_rows,
                strict=True,
            ):
                cell_batch: list[dict[str, object]] = []
                for cell in worksheet_result.cells:
                    cell_batch.append(
                        {
                            "id": uuid4(),
                            "worksheet_id": worksheet_row.id,
                            "row_index": cell.row_index,
                            "column_index": cell.column_index,
                            "coordinate": cell.coordinate,
                            "value_type": cell.value_type,
                            "value": cell.value,
                            "formula": cell.formula,
                            "cached_value_type": cell.cached_value_type,
                            "cached_value": cell.cached_value,
                        }
                    )
                    if len(cell_batch) == _XLSX_CELL_INSERT_BATCH_SIZE:
                        await session.execute(insert(XlsxExtractionCell), cell_batch)
                        cell_batch.clear()
                if cell_batch:
                    await session.execute(insert(XlsxExtractionCell), cell_batch)
        elif operation_type == ProcessingOperationType.CSV_EXTRACTION:
            if not isinstance(result, CsvExtractionResult):
                raise TypeError("CSV extraction completion requires a CSV result.")
            if result.row_count != len(result.rows):
                raise ValueError("CSV extraction result row count is inconsistent.")
            extraction = CsvExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=claim.operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                encoding=result.encoding,
                delimiter=result.delimiter,
                row_count=result.row_count,
                column_count=result.column_count,
            )
        else:
            if not isinstance(result, TxtExtractionResult):
                raise TypeError("Text extraction completion requires a text result.")
            if result.line_count != len(result.lines):
                raise ValueError("Text extraction result line count is inconsistent.")
            extraction = TxtExtraction(
                file_asset_id=provenance.file_asset_id,
                processing_operation_id=claim.operation_id,
                source_sha256=provenance.source_sha256,
                extractor_version=provenance.extractor_version,
                encoding=result.encoding,
                line_count=result.line_count,
                character_count=result.character_count,
            )
        if operation_type != ProcessingOperationType.XLSX_EXTRACTION:
            session.add(extraction)
            await session.flush()

        if operation_type == ProcessingOperationType.CSV_EXTRACTION:
            if not isinstance(result, CsvExtractionResult):
                raise TypeError("CSV extraction completion requires a CSV result.")
            row_batch: list[dict[str, object]] = []
            for sequence_number, cells in enumerate(result.rows, start=1):
                row_batch.append(
                    {
                        "id": uuid4(),
                        "extraction_id": extraction.id,
                        "sequence_number": sequence_number,
                        "cells": list(cells),
                    }
                )
                if len(row_batch) == _CSV_ROW_INSERT_BATCH_SIZE:
                    await session.execute(insert(CsvExtractionRow), row_batch)
                    row_batch.clear()
            if row_batch:
                await session.execute(insert(CsvExtractionRow), row_batch)
        elif operation_type == ProcessingOperationType.TXT_EXTRACTION:
            if not isinstance(result, TxtExtractionResult):
                raise TypeError("Text extraction completion requires a text result.")
            line_batch: list[dict[str, object]] = []
            for sequence_number, line in enumerate(result.lines, start=1):
                line_batch.append(
                    {
                        "id": uuid4(),
                        "extraction_id": extraction.id,
                        "sequence_number": sequence_number,
                        "text": line,
                    }
                )
                if len(line_batch) == _TXT_LINE_INSERT_BATCH_SIZE:
                    await session.execute(insert(TxtExtractionLine), line_batch)
                    line_batch.clear()
            if line_batch:
                await session.execute(insert(TxtExtractionLine), line_batch)

    return extraction


async def complete_reconstruction_generation_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> ProcessingOperation:
    """Complete a job-owned processing claim after its generation checkpoint succeeds."""

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )
    if (
        claim.operation_type != ProcessingOperationType.RECONSTRUCTION_GENERATION.value
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
    ):
        raise ValueError("Reconstruction generation completion requires a job-owned claim.")

    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob)
            .where(
                ReconstructionJob.id == claim.reconstruction_job_id,
                ReconstructionJob.status == ReconstructionJobStatus.RUNNING,
            )
            .with_for_update()
        )
        checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == claim.reconstruction_job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.GENERATION,
                ReconstructionStageCheckpoint.status == ReconstructionCheckpointStatus.SUCCEEDED,
            )
        )
        if job is None or checkpoint is None:
            raise ProcessingCompletionLeaseLostError(
                "Generation workflow was canceled or did not complete successfully."
            )
        checkpoint_data = checkpoint.checkpoint_data or {}
        revision_id = checkpoint_data.get("revision_id")
        revision = await session.scalar(
            select(GeneratedProjectRevision).where(
                GeneratedProjectRevision.id == revision_id,
                GeneratedProjectRevision.reconstruction_job_id == claim.reconstruction_job_id,
                GeneratedProjectRevision.parent_project_id == claim.project_id,
            )
        )
        if revision is None:
            raise ProcessingCompletionLeaseLostError(
                "The generation checkpoint has no matching published revision."
            )
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == claim.reconstruction_job_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_GENERATION,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction generation processing lease is no longer current."
            )
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()
        session.add(
            ProcessingOperation(
                project_id=claim.project_id,
                reconstruction_job_id=claim.reconstruction_job_id,
                file_asset_id=None,
                operation_type=ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                operation_key=f"reconstruction-validation-v1:{claim.reconstruction_job_id}",
                status=ProcessingOperationStatus.PENDING,
            )
        )
        return operation


async def complete_reconstruction_validation_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> ProcessingOperation:
    """Complete validation only after all mandatory profiles and repair decision persist."""

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )
    if (
        claim.operation_type != ProcessingOperationType.RECONSTRUCTION_VALIDATION.value
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
    ):
        raise ValueError("Reconstruction validation completion requires a job-owned claim.")
    required_profiles = {
        "generated_project_security",
        "generated_project_typecheck",
        "generated_project_build",
    }

    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob)
            .where(
                ReconstructionJob.id == claim.reconstruction_job_id,
                ReconstructionJob.status == ReconstructionJobStatus.RUNNING,
                ReconstructionJob.current_stage.is_(None),
            )
            .with_for_update()
        )
        validation_checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == claim.reconstruction_job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
                ReconstructionStageCheckpoint.status == ReconstructionCheckpointStatus.SUCCEEDED,
            )
        )
        repair_checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == claim.reconstruction_job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.REPAIR,
                ReconstructionStageCheckpoint.status.in_(
                    (
                        ReconstructionCheckpointStatus.SKIPPED,
                        ReconstructionCheckpointStatus.SUCCEEDED,
                    )
                ),
            )
        )
        if job is None or validation_checkpoint is None or repair_checkpoint is None:
            raise ProcessingCompletionLeaseLostError(
                "Mandatory validation or its explicit repair decision is incomplete."
            )
        checkpoint_data = validation_checkpoint.checkpoint_data or {}
        try:
            revision_id = UUID(str(checkpoint_data["generated_revision_id"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ProcessingCompletionLeaseLostError(
                "The validation checkpoint has no generated revision lineage."
            ) from error
        validation_results = list(
            (
                await session.scalars(
                    select(GeneratedProjectValidationResult).where(
                        GeneratedProjectValidationResult.reconstruction_job_id
                        == claim.reconstruction_job_id,
                        GeneratedProjectValidationResult.generated_project_revision_id
                        == revision_id,
                        GeneratedProjectValidationResult.validation_attempt_number
                        == validation_checkpoint.attempt_count,
                    )
                )
            ).all()
        )
        result_by_profile = {result.profile: result for result in validation_results}
        repair = await session.scalar(
            select(ReconstructionRepairAttempt.id).where(
                ReconstructionRepairAttempt.reconstruction_job_id == claim.reconstruction_job_id,
                or_(
                    and_(
                        ReconstructionRepairAttempt.source_revision_id == revision_id,
                        ReconstructionRepairAttempt.status == ReconstructionRepairStatus.SKIPPED,
                    ),
                    and_(
                        ReconstructionRepairAttempt.resulting_revision_id == revision_id,
                        ReconstructionRepairAttempt.status == ReconstructionRepairStatus.APPLIED,
                    ),
                ),
            )
        )
        if (
            set(result_by_profile) != required_profiles
            or any(
                result.status != "succeeded"
                or not result.cleanup_succeeded
                or result.exit_code != 0
                for result in validation_results
            )
            or repair is None
        ):
            raise ProcessingCompletionLeaseLostError(
                "Validation results do not prove all mandatory gates passed."
            )

        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == claim.reconstruction_job_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_VALIDATION,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction validation processing lease is no longer current."
            )
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()
        session.add(
            ProcessingOperation(
                project_id=claim.project_id,
                reconstruction_job_id=claim.reconstruction_job_id,
                file_asset_id=None,
                operation_type=ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                operation_key=f"reconstruction-packaging-v1:{claim.reconstruction_job_id}",
                status=ProcessingOperationStatus.PENDING,
            )
        )
        return operation


async def complete_reconstruction_packaging_operation(
    session: AsyncSession,
    claim: ProcessingClaim,
) -> ProcessingOperation:
    """Complete packaging only after the terminal job and package row are committed."""

    if session.in_transaction():
        raise ProcessingCompletionTransactionError(
            "Processing completion service requires ownership of the session transaction."
        )
    if (
        claim.operation_type != ProcessingOperationType.RECONSTRUCTION_PACKAGING.value
        or claim.file_asset_id is not None
        or claim.project_id is None
        or claim.reconstruction_job_id is None
    ):
        raise ValueError("Reconstruction packaging completion requires a job-owned claim.")
    async with session.begin():
        job = await session.scalar(
            select(ReconstructionJob)
            .where(
                ReconstructionJob.id == claim.reconstruction_job_id,
                ReconstructionJob.status == ReconstructionJobStatus.RUNNING,
                ReconstructionJob.outcome.is_(None),
                ReconstructionJob.current_stage.is_(None),
            )
            .with_for_update()
        )
        checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == claim.reconstruction_job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.PACKAGING,
                ReconstructionStageCheckpoint.status == ReconstructionCheckpointStatus.SUCCEEDED,
            )
        )
        if job is None or checkpoint is None:
            raise ProcessingCompletionLeaseLostError(
                "Packaging job or checkpoint did not complete successfully."
            )
        package_id = (checkpoint.checkpoint_data or {}).get("package_id")
        package = (
            await session.get(OutputPackage, UUID(str(package_id)))
            if package_id is not None
            else None
        )
        if (
            package is None
            or package.reconstruction_job_id != claim.reconstruction_job_id
            or package.parent_project_id != claim.project_id
            or package.outcome not in {ReconstructionOutcome.SUCCESS, ReconstructionOutcome.PARTIAL}
        ):
            raise ProcessingCompletionLeaseLostError(
                "The packaging checkpoint has no matching published package."
            )
        operation = await session.scalar(
            select(ProcessingOperation)
            .where(
                ProcessingOperation.id == claim.operation_id,
                ProcessingOperation.file_asset_id.is_(None),
                ProcessingOperation.project_id == claim.project_id,
                ProcessingOperation.reconstruction_job_id == claim.reconstruction_job_id,
                ProcessingOperation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_PACKAGING,
                ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                ProcessingOperation.lease_generation == claim.lease_generation,
                ProcessingOperation.lease_owner == claim.lease_owner,
                ProcessingOperation.lease_expires_at > func.clock_timestamp(),
            )
            .with_for_update()
        )
        if operation is None:
            raise ProcessingCompletionLeaseLostError(
                "The reconstruction packaging processing lease is no longer current."
            )
        project = await session.get(Project, claim.project_id)
        if project is None or project.status not in {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED}:
            raise ProcessingCompletionLeaseLostError(
                "The parent project entered deletion before packaging completion."
            )
        job.status = ReconstructionJobStatus.SUCCEEDED
        job.outcome = package.outcome
        operation.status = ProcessingOperationStatus.COMPLETED
        operation.lease_owner = None
        operation.lease_expires_at = None
        operation.next_attempt_at = None
        operation.last_error_code = None
        operation.last_error = None
        operation.last_attempt_finished_at = func.clock_timestamp()
        return operation
