"""Execution of a claimed document extraction operation."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.ai.analysis import (
    AIAnalysisExecutionResult,
    AIAnalysisInputTooLargeError,
    AIAnalysisNotFoundError,
    AIAnalysisSourceUnavailableError,
    execute_ai_analysis,
)
from backend.app.ai.providers.base import AIProviderError
from backend.app.core.config import Settings
from backend.app.core.disk_capacity import is_disk_full_error
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import (
    ProcessingOperationType,
    ReconstructionJobStatus,
)
from backend.app.models.reconstruction import ReconstructionJob, ReconstructionProject
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.services.ai_analysis import (
    AIAnalysisAlreadyCompletedError,
    AIAnalysisLeaseLostError,
    complete_ai_analysis,
)
from backend.app.services.csv_asset_extraction import extract_file_asset_csv
from backend.app.services.csv_extraction import (
    CsvExtractionResult,
    CsvMalformedError,
    CsvParserAdmissionClosedError,
    CsvParserOverloadedError,
    CsvProcessingInfrastructureError,
    CsvResourceLimitError,
    CsvUnsupportedEncodingError,
)
from backend.app.services.csv_json_transformer import (
    CSV_TO_JSON_TRANSFORMATION_ID,
    CsvJsonMalformedInputError,
    CsvJsonResourceLimitError,
    CsvJsonSourceIntegrityError,
    CsvJsonTransformationResult,
    transform_csv_file,
)
from backend.app.services.docx_asset_extraction import extract_file_asset_docx
from backend.app.services.docx_extraction import (
    DocxExtractionResult,
    DocxParserOverloadedError,
    DocxProcessingInfrastructureError,
    DocxResourceLimitError,
    InvalidDocxError,
    UnsupportedDocxError,
)
from backend.app.services.file_purge import (
    FilePurgeLeaseLostError,
    ProjectPurgePendingError,
    UnsupportedFilePurgeObjectError,
    purge_file_asset,
    purge_project,
)
from backend.app.services.json_csv_transformer import (
    JSON_TO_CSV_TRANSFORMATION_ID,
    JsonCsvMalformedInputError,
    JsonCsvResourceLimitError,
    JsonCsvSourceIntegrityError,
    JsonCsvTransformationResult,
    transform_json_file,
)
from backend.app.services.modernization_analysis import ModernizationAnalysisError
from backend.app.services.modernization_execution import (
    ModernizationExecutionIntegrityError,
    ModernizationExecutionLeaseLostError,
    analyze_modernization_claim,
    complete_modernization_analysis,
)
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
    extract_file_asset_pdf,
)
from backend.app.services.pdf_extraction import (
    EncryptedPdfError,
    InvalidPdfError,
    PdfExtractionResult,
    PdfProcessingInfrastructureError,
    PdfResourceLimitError,
    UnsupportedDocumentFormatError,
)
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.processing_operation_completion import (
    ProcessingCompletionAlreadyExistsError,
    ProcessingCompletionAssetNotAvailableError,
    ProcessingCompletionAssetNotFoundError,
    ProcessingCompletionLeaseLostError,
    complete_processing_operation,
    complete_reconstruction_analysis_operation,
    complete_reconstruction_generation_operation,
    complete_reconstruction_packaging_operation,
    complete_reconstruction_validation_operation,
)
from backend.app.services.processing_operation_failure import (
    STORAGE_CAPACITY_UNAVAILABLE,
    ProcessingFailureDisposition,
    ProcessingFailureLeaseLostError,
    ProcessingFailureResult,
    transition_processing_failure,
)
from backend.app.services.processing_operation_lease import renew_processing_lease
from backend.app.services.project_inventory import (
    ProjectInventoryIntegrityError,
    ProjectInventoryInvalidArchiveError,
    ProjectInventoryLimitError,
    ProjectInventoryResult,
    ProjectInventoryUnsupportedFileError,
)
from backend.app.services.project_inventory_admission import (
    ProjectInventoryAssetNotAvailableError,
    ProjectInventoryAssetNotFoundError,
    inventory_file_asset,
)
from backend.app.services.project_inventory_completion import (
    ProjectInventoryCompletionAlreadyExistsError,
    complete_project_inventory,
)
from backend.app.services.project_storage_quota import (
    ProjectStorageQuotaExceededError,
    ProjectStorageUsageUnknownError,
)
from backend.app.services.reconstruction_behavior_analysis import (
    ReconstructionBehaviorAnalysisError,
    ReconstructionBehaviorAnalysisLimitError,
)
from backend.app.services.reconstruction_generation import (
    ReconstructionGenerationError,
    ReconstructionSourceRejectedError,
)
from backend.app.services.reconstruction_generation_service import generate_reconstruction_project
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryError,
    ReconstructionInventoryLimitError,
)
from backend.app.services.reconstruction_packaging import ReconstructionPackagingError
from backend.app.services.reconstruction_packaging_service import (
    create_reconstruction_output_package,
)
from backend.app.services.reconstruction_source_analysis import (
    analyze_reconstruction_behavior_ui,
    analyze_reconstruction_sources,
)
from backend.app.services.reconstruction_validation import (
    ReconstructionValidationIncompleteError,
    ReconstructionValidationInputError,
    ReconstructionValidationUnavailableError,
)
from backend.app.services.reconstruction_workflow import (
    ReconstructionAnalysisArtifactError,
    ReconstructionAnalysisRecoveryExhaustedError,
    ReconstructionGenerationArtifactError,
    ReconstructionJobNotFoundError,
    ReconstructionJobTransitionError,
    ReconstructionStageTransitionError,
    ReconstructionValidationExecutionError,
    recover_reconstruction_analysis_checkpoint,
    run_generated_project_validation_gates,
    run_reconstruction_planning,
    start_reconstruction_job,
)
from backend.app.services.registered_transformation import (
    RegisteredTransformationIntegrityError,
    RegisteredTransformationResult,
    RegisteredTransformationSourceUnavailableError,
    execute_registered_transformation,
)
from backend.app.services.transformation_adapters import (
    CSV_TO_HTML_TRANSFORMATION_ID,
    CSV_TO_XLSX_TRANSFORMATION_ID,
    JSON_TO_HTML_TRANSFORMATION_ID,
    JSON_TO_XLSX_TRANSFORMATION_ID,
    XLSX_TO_JSON_TRANSFORMATION_ID,
    TransformationAdapterError,
    TransformationAdapterResourceLimitError,
)
from backend.app.services.transformation_engine import UnsupportedTransformationError
from backend.app.services.transformation_process import (
    TransformationProcessInfrastructureError,
    TransformationProcessOverloadedError,
    TransformationProcessResourceLimitError,
)
from backend.app.services.txt_asset_extraction import extract_file_asset_txt
from backend.app.services.txt_extraction import (
    TxtExtractionResult,
    TxtMalformedError,
    TxtParserAdmissionClosedError,
    TxtParserOverloadedError,
    TxtProcessingInfrastructureError,
    TxtResourceLimitError,
    TxtSourceIntegrityError,
    TxtUnsupportedEncodingError,
)
from backend.app.services.xlsx_asset_extraction import extract_file_asset_xlsx
from backend.app.services.xlsx_csv_transformation_completion import (
    XlsxCsvTransformationCompletionAssetNotAvailableError,
    XlsxCsvTransformationCompletionIntegrityError,
    XlsxCsvTransformationLeaseLostError,
    complete_xlsx_csv_transformation,
)
from backend.app.services.xlsx_csv_transformer import (
    XLSX_TO_CSV_TRANSFORMATION_ID,
    XlsxCsvTransformationIntegrityError,
    XlsxCsvTransformationResourceLimitError,
    XlsxCsvTransformationResult,
    transform_persisted_xlsx_worksheet,
)
from backend.app.services.xlsx_extraction import (
    InvalidXlsxError,
    UnsupportedXlsxError,
    XlsxExtractionResult,
    XlsxParserOverloadedError,
    XlsxProcessingInfrastructureError,
    XlsxResourceLimitError,
)
from backend.app.validation.client import ValidationBrokerClientError

logger = get_logger(__name__)


class ProcessingExecutionOutcome(StrEnum):
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"
    LEASE_LOST = "lease_lost"


@dataclass(frozen=True, slots=True)
class ProcessingExecutionResult:
    operation_id: UUID
    outcome: ProcessingExecutionOutcome


class ReconstructionAnalysisExecutionError(RuntimeError):
    """The durable analysis operation cannot continue from its current job state."""


def _classify_failure(
    error: Exception,
    operation_type: ProcessingOperationType = ProcessingOperationType.PDF_EXTRACTION,
) -> tuple[ProcessingFailureDisposition, str, str]:
    if isinstance(error, ProjectStorageQuotaExceededError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            "PROJECT_STORAGE_QUOTA_EXCEEDED",
            "The project storage quota was reached before the output could be published.",
        )
    if isinstance(error, ProjectStorageUsageUnknownError):
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "PROJECT_STORAGE_USAGE_UNVERIFIED",
            "Project storage usage could not be verified and will be retried.",
        )
    if is_disk_full_error(error):
        return (
            ProcessingFailureDisposition.RETRYABLE,
            STORAGE_CAPACITY_UNAVAILABLE,
            "The server has too little free storage.",
        )
    if isinstance(error, TransformationProcessOverloadedError):
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "TRANSFORMATION_PROCESS_OVERLOADED",
            "Transformation process capacity is temporarily unavailable.",
        )
    if isinstance(error, TransformationProcessInfrastructureError):
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "TRANSFORMATION_PROCESS_INFRASTRUCTURE_ERROR",
            "Transformation isolation failed temporarily.",
        )
    if isinstance(error, TransformationProcessResourceLimitError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            "TRANSFORMATION_PROCESS_RESOURCE_LIMIT_EXCEEDED",
            "Transformation exceeded a configured operating-system resource limit.",
        )
    if operation_type == ProcessingOperationType.AI_ANALYSIS:
        if isinstance(error, AIProviderError):
            disposition = (
                ProcessingFailureDisposition.RETRYABLE
                if error.retryable
                else ProcessingFailureDisposition.PERMANENT
            )
            return disposition, error.error_code, "AI provider analysis could not be completed."
        if isinstance(error, AIAnalysisInputTooLargeError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "AI_INPUT_LIMIT_EXCEEDED",
                "The selected deterministic evidence exceeds the configured AI input limit.",
            )
        if isinstance(
            error,
            (
                AIAnalysisNotFoundError,
                AIAnalysisSourceUnavailableError,
                AIAnalysisAlreadyCompletedError,
                IntegrityError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "AI_ANALYSIS_INTEGRITY_ERROR",
                "AI analysis could not complete because its operation or source data "
                "is inconsistent.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "AI_ANALYSIS_FAILED",
            "AI analysis failed unexpectedly and will follow the configured retry policy.",
        )

    if operation_type == ProcessingOperationType.PROJECT_INVENTORY:
        if isinstance(error, ProjectInventoryLimitError):
            limit_code = {
                "compressed": "COMPRESSED_SIZE",
                "uncompressed": "UNCOMPRESSED_SIZE",
                "file": "FILE_SIZE",
                "files": "FILE_COUNT",
                "entries": "ENTRY_COUNT",
                "nesting": "NESTING_DEPTH",
                "path": "PATH",
            }.get(error.limit, "ARCHIVE")
            return (
                ProcessingFailureDisposition.PERMANENT,
                f"PROJECT_INVENTORY_{limit_code}_LIMIT_EXCEEDED",
                "The project upload exceeds a configured inventory safety limit.",
            )
        if isinstance(error, ProjectInventoryUnsupportedFileError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "PROJECT_INVENTORY_UNSUPPORTED_FILE",
                "The file is not a supported software project input.",
            )
        if isinstance(error, ProjectInventoryInvalidArchiveError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "PROJECT_INVENTORY_INVALID_ARCHIVE",
                "The ZIP archive is malformed or contains an unsafe structure.",
            )
        if isinstance(
            error,
            (
                ProjectInventoryIntegrityError,
                ProjectInventoryAssetNotAvailableError,
                ProjectInventoryAssetNotFoundError,
                ProjectInventoryCompletionAlreadyExistsError,
                ProcessingCompletionAlreadyExistsError,
                ProcessingCompletionAssetNotAvailableError,
                ProcessingCompletionAssetNotFoundError,
                IntegrityError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "PROJECT_INVENTORY_INTEGRITY_ERROR",
                "Project inventory could not complete because source or result data "
                "is inconsistent.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "PROJECT_INVENTORY_FAILED",
            "Project inventory processing failed and will be retried.",
        )

    if operation_type == ProcessingOperationType.FILE_PURGE:
        if isinstance(error, UnsupportedFilePurgeObjectError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "FILE_PURGE_UNSUPPORTED_OBJECT",
                "The purge operation contains an unsupported storage object.",
            )
        if isinstance(error, IntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "FILE_PURGE_INTEGRITY_ERROR",
                "The purge operation could not safely finalize retained data.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "FILE_PURGE_FAILED",
            "File purge processing failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.PROJECT_PURGE:
        if isinstance(error, ProjectPurgePendingError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "PROJECT_PURGE_CHILDREN_PENDING",
                "Parent-project cleanup is waiting for child file purges to finish.",
            )
        if isinstance(error, UnsupportedFilePurgeObjectError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "PROJECT_PURGE_UNSUPPORTED_OBJECT",
                "The parent-project purge found an unsupported storage object.",
            )
        if isinstance(error, IntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "PROJECT_PURGE_INTEGRITY_ERROR",
                "The parent-project purge could not safely finalize retained data.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "PROJECT_PURGE_FAILED",
            "Parent-project purge processing failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS:
        if isinstance(
            error,
            (
                ReconstructionAnalysisExecutionError,
                ReconstructionInventoryLimitError,
                ReconstructionBehaviorAnalysisLimitError,
            ),
        ):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "RECONSTRUCTION_ANALYSIS_LIMIT_OR_STATE_ERROR",
                "Reconstruction analysis cannot continue within its configured "
                "limits or job state.",
            )
        if isinstance(
            error,
            (
                ReconstructionAnalysisArtifactError,
                ReconstructionBehaviorAnalysisError,
                ReconstructionInventoryError,
                ReconstructionJobNotFoundError,
                ReconstructionJobTransitionError,
                ReconstructionStageTransitionError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "RECONSTRUCTION_ANALYSIS_INTEGRITY_ERROR",
                "Reconstruction analysis could not verify its source, checkpoint, "
                "or artifact lineage.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "RECONSTRUCTION_ANALYSIS_FAILED",
            "Reconstruction analysis failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.RECONSTRUCTION_GENERATION:
        if isinstance(error, ReconstructionSourceRejectedError):
            # The run shows the full reason. It can name uploaded files, so it is not repeated here.
            return (
                ProcessingFailureDisposition.PERMANENT,
                error.error_code,
                "ForgeStruct cannot rebuild this source. The reconstruction run shows the reason.",
            )
        if isinstance(error, (ReconstructionGenerationError, ReconstructionInventoryError)):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "RECONSTRUCTION_GENERATION_INPUT_INVALID",
                "Pinned reconstruction input could not be safely generated.",
            )
        if isinstance(error, ReconstructionGenerationArtifactError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "RECONSTRUCTION_GENERATION_INTEGRITY_ERROR",
                "Generated revision integrity or lineage could not be verified.",
            )
        if isinstance(error, ReconstructionStageTransitionError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "RECONSTRUCTION_GENERATION_STAGE_REJECTED",
                "The generation stage could not continue under its current checkpoint.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "RECONSTRUCTION_GENERATION_FAILED",
            "Faithful reconstruction generation failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.RECONSTRUCTION_VALIDATION:
        if isinstance(error, ReconstructionValidationInputError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "GENERATED_VALIDATION_INPUT_INVALID",
                "The generated project cannot safely satisfy the mandatory validation profiles.",
            )
        if isinstance(error, ReconstructionValidationExecutionError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "MANDATORY_GENERATED_VALIDATION_FAILED",
                "A mandatory generated-project validation gate failed.",
            )
        if isinstance(error, ReconstructionStageTransitionError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "GENERATED_VALIDATION_STAGE_REJECTED",
                "Generated validation could not use the pinned workflow checkpoint.",
            )
        if isinstance(error, ReconstructionValidationIncompleteError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "GENERATED_VALIDATION_INCOMPLETE",
                "The isolated checks stopped before they finished.",
            )
        if isinstance(
            error,
            (ValidationBrokerClientError, ReconstructionValidationUnavailableError),
        ):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "GENERATED_VALIDATION_BROKER_UNAVAILABLE",
                "The isolated validation broker could not complete the request.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "GENERATED_VALIDATION_FAILED",
            "Generated-project validation failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.RECONSTRUCTION_PACKAGING:
        if isinstance(error, ReconstructionPackagingError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "OUTPUT_PACKAGE_INTEGRITY_ERROR",
                "The output package failed its integrity or eligibility checks.",
            )
        if isinstance(error, ReconstructionStageTransitionError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "OUTPUT_PACKAGE_STAGE_REJECTED",
                "Packaging could not use the pinned workflow checkpoint.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "OUTPUT_PACKAGE_FAILED",
            "Output packaging failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS:
        if isinstance(error, ModernizationAnalysisError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "MODERNIZATION_ANALYSIS_LIMIT_EXCEEDED",
                "The generated project exceeds supported deterministic analysis bounds.",
            )
        if isinstance(error, ModernizationExecutionIntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "MODERNIZATION_INPUT_INTEGRITY_ERROR",
                "The pinned modernization input or lineage failed integrity verification.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "MODERNIZATION_ANALYSIS_FAILED",
            "Modernization analysis failed and will be retried.",
        )
    if operation_type == ProcessingOperationType.CSV_EXTRACTION:
        if isinstance(error, (CsvParserOverloadedError, CsvParserAdmissionClosedError)):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "CSV_PARSER_OVERLOADED",
                "CSV parser capacity is temporarily unavailable.",
            )
        if isinstance(error, CsvProcessingInfrastructureError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "CSV_PROCESSING_INFRASTRUCTURE_ERROR",
                "CSV parser isolation failed temporarily.",
            )
        if isinstance(error, CsvResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                error.error_code,
                "CSV exceeded a configured processing resource limit.",
            )
        if isinstance(error, CsvUnsupportedEncodingError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "CSV_UNSUPPORTED_ENCODING",
                "CSV input must use UTF-8 encoding.",
            )
        if isinstance(error, CsvMalformedError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "CSV_MALFORMED",
                "CSV input is malformed or contains unsupported data.",
            )
        if isinstance(
            error,
            (
                FileAssetNotFoundError,
                FileAssetNotAvailableError,
                ProcessingCompletionAlreadyExistsError,
                ProcessingCompletionAssetNotAvailableError,
                ProcessingCompletionAssetNotFoundError,
                IntegrityError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "CSV_EXTRACTION_INTEGRITY_ERROR",
                "CSV extraction could not complete because its file or result is inconsistent.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "CSV_EXTRACTION_FAILED",
            "CSV extraction processing failed.",
        )

    if operation_type == ProcessingOperationType.TXT_EXTRACTION:
        if isinstance(error, (TxtParserOverloadedError, TxtParserAdmissionClosedError)):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "TXT_PARSER_OVERLOADED",
                "Text parser capacity is temporarily unavailable.",
            )
        if isinstance(error, TxtProcessingInfrastructureError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "TXT_PROCESSING_INFRASTRUCTURE_ERROR",
                "Text parser isolation failed temporarily.",
            )
        if isinstance(error, TxtResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                error.error_code,
                "Text input exceeded a configured processing resource limit.",
            )
        if isinstance(error, TxtSourceIntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "TXT_ASSET_INTEGRITY_ERROR",
                "Text extraction could not verify the stored source file.",
            )
        if isinstance(error, TxtUnsupportedEncodingError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "TXT_UNSUPPORTED_ENCODING",
                "Text input must use UTF-8 or BOM-marked UTF-16 encoding.",
            )
        if isinstance(error, TxtMalformedError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "TXT_MALFORMED",
                "Text input contains binary data or unsupported control characters.",
            )
        if isinstance(
            error,
            (
                FileAssetNotFoundError,
                FileAssetNotAvailableError,
                ProcessingCompletionAlreadyExistsError,
                ProcessingCompletionAssetNotAvailableError,
                ProcessingCompletionAssetNotFoundError,
                IntegrityError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "TXT_EXTRACTION_INTEGRITY_ERROR",
                "Text extraction could not complete because its file or result is inconsistent.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "TXT_EXTRACTION_FAILED",
            "Text extraction processing failed.",
        )

    if operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION:
        if isinstance(
            error,
            (CsvJsonSourceIntegrityError, JsonCsvSourceIntegrityError),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "TRANSFORMATION_SOURCE_INTEGRITY_ERROR",
                "Transformation could not verify the immutable source file.",
            )
        if isinstance(error, UnsupportedTransformationError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "TRANSFORMATION_UNSUPPORTED",
                "The requested transformation is no longer supported.",
            )
        if isinstance(error, TransformationAdapterResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "TRANSFORMATION_RESOURCE_LIMIT_EXCEEDED",
                "The transformation input or output exceeds a configured resource limit.",
            )
        if isinstance(error, TransformationAdapterError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "TRANSFORMATION_MALFORMED_INPUT",
                "The source file is malformed or incompatible with the selected transformation.",
            )
        if isinstance(error, JsonCsvResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "JSON_CSV_RESOURCE_LIMIT_EXCEEDED",
                "The JSON or generated CSV exceeds a configured processing limit.",
            )
        if isinstance(error, JsonCsvMalformedInputError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "JSON_CSV_MALFORMED",
                "The source JSON is malformed or incompatible with the selected options.",
            )
        if isinstance(error, CsvJsonResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "CSV_JSON_RESOURCE_LIMIT_EXCEEDED",
                "The CSV or generated JSON exceeds a configured processing limit.",
            )
        if isinstance(error, CsvJsonMalformedInputError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "CSV_JSON_MALFORMED",
                "The source CSV is malformed or incompatible with the selected options.",
            )
        if isinstance(error, XlsxCsvTransformationResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "XLSX_CSV_OUTPUT_LIMIT_EXCEEDED",
                "The generated CSV exceeds the configured output size limit.",
            )
        if isinstance(
            error,
            (
                XlsxCsvTransformationIntegrityError,
                XlsxCsvTransformationCompletionIntegrityError,
                XlsxCsvTransformationCompletionAssetNotAvailableError,
                RegisteredTransformationIntegrityError,
                RegisteredTransformationSourceUnavailableError,
                IntegrityError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "XLSX_CSV_TRANSFORMATION_INTEGRITY_ERROR",
                "XLSX worksheet transformation could not complete because its data "
                "is inconsistent.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_CSV_TRANSFORMATION_FAILED",
            "XLSX worksheet transformation processing failed.",
        )

    if operation_type == ProcessingOperationType.XLSX_EXTRACTION:
        if isinstance(error, XlsxParserOverloadedError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "XLSX_PARSER_OVERLOADED",
                "XLSX parser capacity is temporarily unavailable.",
            )
        if isinstance(error, XlsxProcessingInfrastructureError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "XLSX_PROCESSING_INFRASTRUCTURE_ERROR",
                "XLSX parser isolation failed temporarily.",
            )
        if isinstance(error, XlsxResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                error.error_code,
                "XLSX exceeded a configured processing resource limit.",
            )
        if isinstance(error, UnsupportedXlsxError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "XLSX_UNSUPPORTED_FORMAT",
                "The file is not a supported XLSX workbook.",
            )
        if isinstance(error, InvalidXlsxError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "XLSX_INVALID",
                "The XLSX could not be parsed as a valid workbook.",
            )
        if isinstance(
            error,
            (
                FileAssetNotFoundError,
                FileAssetNotAvailableError,
                ProcessingCompletionAlreadyExistsError,
                ProcessingCompletionAssetNotAvailableError,
                ProcessingCompletionAssetNotFoundError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "XLSX_ASSET_INTEGRITY_ERROR",
                "XLSX extraction could not complete because the file asset is inconsistent.",
            )
        if isinstance(error, IntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "XLSX_EXTRACTION_INTEGRITY_ERROR",
                "XLSX extraction could not be persisted because of an integrity conflict.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "XLSX_EXTRACTION_FAILED",
            "XLSX extraction processing failed.",
        )

    if operation_type == ProcessingOperationType.DOCX_EXTRACTION:
        if isinstance(error, DocxParserOverloadedError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "DOCX_PARSER_OVERLOADED",
                "DOCX parser capacity is temporarily unavailable.",
            )
        if isinstance(error, DocxProcessingInfrastructureError):
            return (
                ProcessingFailureDisposition.RETRYABLE,
                "DOCX_PROCESSING_INFRASTRUCTURE_ERROR",
                "DOCX parser isolation failed temporarily.",
            )
        if isinstance(error, DocxResourceLimitError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                error.error_code,
                "DOCX exceeded a configured processing resource limit.",
            )
        if isinstance(error, UnsupportedDocxError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "DOCX_UNSUPPORTED_FORMAT",
                "The file is not a supported DOCX document.",
            )
        if isinstance(error, InvalidDocxError):
            return (
                ProcessingFailureDisposition.PERMANENT,
                "DOCX_INVALID",
                "The DOCX could not be parsed as a valid document.",
            )
        if isinstance(
            error,
            (
                FileAssetNotFoundError,
                FileAssetNotAvailableError,
                ProcessingCompletionAlreadyExistsError,
                ProcessingCompletionAssetNotAvailableError,
                ProcessingCompletionAssetNotFoundError,
            ),
        ):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "DOCX_ASSET_INTEGRITY_ERROR",
                "DOCX extraction could not complete because the file asset is inconsistent.",
            )
        if isinstance(error, IntegrityError):
            return (
                ProcessingFailureDisposition.INTEGRITY,
                "DOCX_EXTRACTION_INTEGRITY_ERROR",
                "DOCX extraction could not be persisted because of an integrity conflict.",
            )
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "DOCX_EXTRACTION_FAILED",
            "DOCX extraction processing failed.",
        )
    if isinstance(error, PdfProcessingInfrastructureError):
        return (
            ProcessingFailureDisposition.RETRYABLE,
            "PDF_PROCESSING_INFRASTRUCTURE_ERROR",
            "PDF processing infrastructure failed temporarily.",
        )
    if isinstance(error, PdfResourceLimitError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            error.error_code,
            "PDF exceeded a configured processing resource limit.",
        )
    if isinstance(error, EncryptedPdfError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            "PDF_ENCRYPTED",
            "The PDF is encrypted and cannot be extracted.",
        )

    if isinstance(error, UnsupportedDocumentFormatError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            "PDF_UNSUPPORTED_FORMAT",
            "The file is not a supported PDF document.",
        )

    if isinstance(error, InvalidPdfError):
        return (
            ProcessingFailureDisposition.PERMANENT,
            "PDF_INVALID",
            "The PDF could not be parsed as a valid document.",
        )

    if isinstance(
        error,
        (
            FileAssetNotFoundError,
            FileAssetNotAvailableError,
            ProcessingCompletionAlreadyExistsError,
            ProcessingCompletionAssetNotAvailableError,
            ProcessingCompletionAssetNotFoundError,
        ),
    ):
        return (
            ProcessingFailureDisposition.INTEGRITY,
            "PDF_ASSET_INTEGRITY_ERROR",
            "PDF extraction could not complete because the file asset is inconsistent.",
        )

    if isinstance(error, IntegrityError):
        return (
            ProcessingFailureDisposition.INTEGRITY,
            "PDF_EXTRACTION_INTEGRITY_ERROR",
            "PDF extraction could not be persisted because of an integrity conflict.",
        )

    return (
        ProcessingFailureDisposition.RETRYABLE,
        "PDF_EXTRACTION_FAILED",
        "PDF extraction processing failed.",
    )


def _failure_outcome(failure: ProcessingFailureResult) -> ProcessingExecutionOutcome:
    return ProcessingExecutionOutcome(failure.status.value)


class ProcessingOperationExecutor:
    """Execute a claimed extraction operation while keeping its lease alive."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._ai_semaphore = asyncio.Semaphore(settings.ai_max_concurrent_requests)

    async def process_claim(self, claim: ProcessingClaim) -> ProcessingExecutionResult:
        """Extract and persist one claimed operation using fenced services."""

        if claim.operation_type == ProcessingOperationType.FILE_PURGE.value:
            return await self._process_file_purge_claim(claim)

        if claim.operation_type == ProcessingOperationType.PROJECT_PURGE.value:
            return await self._process_project_purge_claim(claim)

        if claim.operation_type == ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value:
            return await self._process_reconstruction_analysis_claim(claim)

        if claim.operation_type == ProcessingOperationType.RECONSTRUCTION_GENERATION.value:
            return await self._process_reconstruction_generation_claim(claim)

        if claim.operation_type == ProcessingOperationType.RECONSTRUCTION_VALIDATION.value:
            return await self._process_reconstruction_validation_claim(claim)

        if claim.operation_type == ProcessingOperationType.RECONSTRUCTION_PACKAGING.value:
            return await self._process_reconstruction_packaging_claim(claim)

        if claim.operation_type == ProcessingOperationType.MODERNIZATION_ANALYSIS.value:
            return await self._process_modernization_analysis_claim(claim)

        if claim.operation_type not in {
            ProcessingOperationType.PDF_EXTRACTION.value,
            ProcessingOperationType.DOCX_EXTRACTION.value,
            ProcessingOperationType.XLSX_EXTRACTION.value,
            ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value,
            ProcessingOperationType.CSV_EXTRACTION.value,
            ProcessingOperationType.TXT_EXTRACTION.value,
            ProcessingOperationType.PROJECT_INVENTORY.value,
            ProcessingOperationType.AI_ANALYSIS.value,
        }:
            raise ValueError("The processing executor does not support this operation type.")

        lease_lost = asyncio.Event()
        extraction_task = asyncio.create_task(self._extract(claim))
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (extraction_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )

            if renewal_task in done:
                lease_lost.set()
                extraction_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await extraction_task
                with suppress(asyncio.CancelledError, Exception):
                    await renewal_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                extraction_result = await extraction_task
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                async with self._session_factory() as session:
                    if isinstance(
                        extraction_result,
                        (
                            XlsxCsvTransformationResult,
                            CsvJsonTransformationResult,
                            JsonCsvTransformationResult,
                            RegisteredTransformationResult,
                        ),
                    ):
                        await complete_xlsx_csv_transformation(
                            session,
                            claim,
                            extraction_result,
                            settings=self._settings,
                        )
                    elif isinstance(extraction_result, ProjectInventoryResult):
                        await complete_project_inventory(session, claim, extraction_result)
                    elif isinstance(extraction_result, AIAnalysisExecutionResult):
                        await complete_ai_analysis(session, claim, extraction_result)
                    else:
                        await complete_processing_operation(session, claim, extraction_result)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except XlsxCsvTransformationLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except AIAnalysisLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (extraction_task, renewal_task):
                if not task.done():
                    task.cancel()

            with suppress(asyncio.CancelledError, Exception):
                await extraction_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_file_purge_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        lease_lost = asyncio.Event()
        purge_task = asyncio.create_task(
            purge_file_asset(claim, self._session_factory, self._settings)
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (purge_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                purge_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await purge_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                await purge_task
            except FilePurgeLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (purge_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await purge_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_project_purge_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        lease_lost = asyncio.Event()
        purge_task = asyncio.create_task(
            purge_project(claim, self._session_factory, self._settings)
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (purge_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                purge_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await purge_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                await purge_task
            except FilePurgeLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (purge_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await purge_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_reconstruction_generation_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        if claim.reconstruction_job_id is None:
            raise ValueError("A reconstruction generation claim must include its job identity.")
        lease_lost = asyncio.Event()
        generation_task = asyncio.create_task(
            generate_reconstruction_project(
                self._session_factory,
                claim.reconstruction_job_id,
                settings=self._settings,
                processing_claim=claim,
            )
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (generation_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                generation_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await generation_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                await generation_task
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            try:
                async with self._session_factory() as session:
                    await complete_reconstruction_generation_operation(session, claim)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (generation_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await generation_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_reconstruction_analysis_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        project_id = claim.project_id
        job_id = claim.reconstruction_job_id
        if project_id is None or job_id is None:
            raise ValueError("A reconstruction analysis claim must include its project and job.")

        async def execute_analysis() -> None:
            async with self._session_factory() as session:
                job = await session.scalar(
                    select(ReconstructionJob)
                    .join(
                        ReconstructionProject,
                        ReconstructionJob.reconstruction_project_id == ReconstructionProject.id,
                    )
                    .where(
                        ReconstructionJob.id == job_id,
                        ReconstructionProject.project_id == project_id,
                    )
                )
                if job is None:
                    raise ReconstructionJobNotFoundError(
                        "The reconstruction analysis job does not belong to this project."
                    )
                job_status = job.status

            if job_status == ReconstructionJobStatus.QUEUED:
                async with self._session_factory() as session:
                    await start_reconstruction_job(session, job_id)
            elif job_status == ReconstructionJobStatus.RUNNING:
                try:
                    async with self._session_factory() as session:
                        await recover_reconstruction_analysis_checkpoint(session, claim)
                except ReconstructionAnalysisRecoveryExhaustedError as error:
                    raise ReconstructionAnalysisExecutionError(
                        "The analysis checkpoint exhausted its recovery attempts."
                    ) from error
            elif job_status == ReconstructionJobStatus.SUCCEEDED:
                return
            else:
                raise ReconstructionAnalysisExecutionError(
                    "The reconstruction analysis job is no longer active."
                )

            async with self._session_factory() as session:
                await analyze_reconstruction_sources(
                    session,
                    job_id,
                    settings=self._settings,
                    processing_claim=claim,
                )
            async with self._session_factory() as session:
                await analyze_reconstruction_behavior_ui(
                    session,
                    job_id,
                    settings=self._settings,
                    processing_claim=claim,
                )
            async with self._session_factory() as session:
                await run_reconstruction_planning(
                    session,
                    job_id=job_id,
                    processing_claim=claim,
                )

        lease_lost = asyncio.Event()
        analysis_task = asyncio.create_task(execute_analysis())
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (analysis_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                analysis_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await analysis_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                await analysis_task
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            try:
                async with self._session_factory() as session:
                    await complete_reconstruction_analysis_operation(session, claim)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (analysis_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await analysis_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_modernization_analysis_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        lease_lost = asyncio.Event()
        analysis_task = asyncio.create_task(
            analyze_modernization_claim(
                self._session_factory,
                claim,
                settings=self._settings,
            )
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (analysis_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                analysis_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await analysis_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                output = await analysis_task
            except ModernizationExecutionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            try:
                async with self._session_factory() as session:
                    await complete_modernization_analysis(session, claim, output)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (analysis_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await analysis_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_reconstruction_validation_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        if claim.reconstruction_job_id is None:
            raise ValueError("A reconstruction validation claim must include its job identity.")
        lease_lost = asyncio.Event()
        validation_task = asyncio.create_task(
            run_generated_project_validation_gates(
                self._session_factory,
                job_id=claim.reconstruction_job_id,
                operation_id=claim.operation_id,
                lease_generation=claim.lease_generation,
                lease_owner=claim.lease_owner,
                settings=self._settings,
            )
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (validation_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                validation_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await validation_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                validated = await validation_task
                if not validated:
                    raise ReconstructionValidationExecutionError(
                        "Mandatory generated-project validation did not pass."
                    )
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            try:
                async with self._session_factory() as session:
                    await complete_reconstruction_validation_operation(session, claim)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (validation_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await validation_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _process_reconstruction_packaging_claim(
        self,
        claim: ProcessingClaim,
    ) -> ProcessingExecutionResult:
        if claim.reconstruction_job_id is None:
            raise ValueError("A reconstruction packaging claim must include its job identity.")
        lease_lost = asyncio.Event()
        packaging_task = asyncio.create_task(
            create_reconstruction_output_package(
                self._session_factory,
                claim,
                settings=self._settings,
            )
        )
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            done, _ = await asyncio.wait(
                (packaging_task, renewal_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if renewal_task in done:
                lease_lost.set()
                packaging_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await packaging_task
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

            try:
                await packaging_task
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)

            if lease_lost.is_set():
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            try:
                async with self._session_factory() as session:
                    await complete_reconstruction_packaging_operation(session, claim)
            except ProcessingCompletionLeaseLostError:
                return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
            except Exception as error:
                if lease_lost.is_set():
                    return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)
                return await self._transition_failure(claim, error, lease_lost)
            return self._result(claim, ProcessingExecutionOutcome.COMPLETED)
        finally:
            for task in (packaging_task, renewal_task):
                if not task.done():
                    task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await packaging_task
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _extract(
        self,
        claim: ProcessingClaim,
    ) -> (
        PdfExtractionResult
        | DocxExtractionResult
        | XlsxExtractionResult
        | XlsxCsvTransformationResult
        | CsvJsonTransformationResult
        | JsonCsvTransformationResult
        | CsvExtractionResult
        | TxtExtractionResult
        | ProjectInventoryResult
        | AIAnalysisExecutionResult
        | RegisteredTransformationResult
    ):
        if claim.operation_type == ProcessingOperationType.AI_ANALYSIS.value:
            return await execute_ai_analysis(
                self._session_factory,
                claim.operation_id,
                self._settings,
                provider_semaphore=self._ai_semaphore,
            )
        file_asset_id = claim.file_asset_id
        if file_asset_id is None:
            raise ValueError("File processing requires a file-asset operation claim.")
        async with self._session_factory() as session:
            if claim.operation_type == ProcessingOperationType.PDF_EXTRACTION.value:
                return await extract_file_asset_pdf(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.DOCX_EXTRACTION.value:
                return await extract_file_asset_docx(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.XLSX_EXTRACTION.value:
                return await extract_file_asset_xlsx(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.CSV_EXTRACTION.value:
                return await extract_file_asset_csv(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.TXT_EXTRACTION.value:
                return await extract_file_asset_txt(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.PROJECT_INVENTORY.value:
                return await inventory_file_asset(
                    session,
                    file_asset_id,
                    self._settings,
                )
            if claim.operation_type == ProcessingOperationType.XLSX_CSV_TRANSFORMATION.value:
                async with session.begin():
                    transformation_identifier = await session.scalar(
                        select(XlsxCsvTransformation.transformation_identifier).where(
                            XlsxCsvTransformation.processing_operation_id == claim.operation_id,
                            XlsxCsvTransformation.source_file_asset_id == file_asset_id,
                        )
                    )
                if transformation_identifier == CSV_TO_JSON_TRANSFORMATION_ID:
                    return await transform_csv_file(
                        session,
                        claim,
                        settings=self._settings,
                    )
                if transformation_identifier == JSON_TO_CSV_TRANSFORMATION_ID:
                    return await transform_json_file(
                        session,
                        claim,
                        settings=self._settings,
                    )
                if transformation_identifier in {
                    CSV_TO_XLSX_TRANSFORMATION_ID,
                    JSON_TO_XLSX_TRANSFORMATION_ID,
                    XLSX_TO_JSON_TRANSFORMATION_ID,
                    JSON_TO_HTML_TRANSFORMATION_ID,
                    CSV_TO_HTML_TRANSFORMATION_ID,
                }:
                    return await execute_registered_transformation(
                        session,
                        claim,
                        settings=self._settings,
                    )
                if transformation_identifier in {None, XLSX_TO_CSV_TRANSFORMATION_ID}:
                    return await transform_persisted_xlsx_worksheet(
                        session,
                        claim,
                        max_output_bytes=self._settings.processing_xlsx_max_output_bytes,
                        settings=self._settings,
                    )
                return await execute_registered_transformation(
                    session,
                    claim,
                    settings=self._settings,
                )
            raise ValueError("The processing executor does not support this operation type.")

    async def _renew_lease_until_stopped(
        self,
        claim: ProcessingClaim,
        lease_lost: asyncio.Event,
    ) -> None:
        try:
            while not lease_lost.is_set():
                await asyncio.sleep(self._settings.processing_worker_lease_renewal_seconds)

                if lease_lost.is_set():
                    return

                async with self._session_factory() as session:
                    await renew_processing_lease(
                        session,
                        claim,
                        lease_seconds=self._settings.processing_worker_lease_seconds,
                    )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            lease_lost.set()
            logger.warning(
                "Processing lease renewal failed",
                extra={
                    "event": "processing_lease_renewal_failed",
                    "operation_id": str(claim.operation_id),
                    **describe_exception(error),
                },
            )

    async def _transition_failure(
        self,
        claim: ProcessingClaim,
        error: Exception,
        lease_lost: asyncio.Event,
    ) -> ProcessingExecutionResult:
        if lease_lost.is_set():
            return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

        disposition, error_code, error_message = _classify_failure(
            error,
            ProcessingOperationType(claim.operation_type),
        )
        logger.warning(
            "Processing operation attempt failed",
            extra={
                "event": "processing_operation_attempt_failed",
                "operation_id": str(claim.operation_id),
                "outcome": disposition.value,
                "error_code": error_code,
                **describe_exception(error),
            },
        )
        try:
            async with self._session_factory() as session:
                failure = await transition_processing_failure(
                    session,
                    claim,
                    disposition=disposition,
                    error_code=error_code,
                    error_message=error_message,
                    settings=self._settings,
                )
        except ProcessingFailureLeaseLostError:
            return self._result(claim, ProcessingExecutionOutcome.LEASE_LOST)

        return self._result(claim, _failure_outcome(failure))

    @staticmethod
    def _result(
        claim: ProcessingClaim,
        outcome: ProcessingExecutionOutcome,
    ) -> ProcessingExecutionResult:
        return ProcessingExecutionResult(operation_id=claim.operation_id, outcome=outcome)
