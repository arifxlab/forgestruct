"""Application ORM models.

Import all mapped models here so SQLAlchemy can resolve string-based
relationships regardless of which model a caller imports first.
"""

import backend.app.models.search_indexes  # noqa: F401
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.processing_operation_event import ProcessingOperationEvent
from backend.app.models.processing_worker import WorkerProcess
from backend.app.models.project import Project
from backend.app.models.project_inventory import ProjectInventory
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ModernizationPlan,
    ModernizationRun,
    OutputPackage,
    ReconstructionJob,
    ReconstructionJobSource,
    ReconstructionPlan,
    ReconstructionProject,
    ReconstructionRepairAttempt,
    ReconstructionStageAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.registration_event import RegistrationEvent
from backend.app.models.security_audit_event import SecurityAuditEvent
from backend.app.models.storage_reconciliation import (
    StorageObjectFinding,
    StorageReconciliationRun,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.txt_extraction import TxtExtraction, TxtExtractionLine
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.models.xlsx_extraction import (
    XlsxExtraction,
    XlsxExtractionCell,
    XlsxExtractionWorksheet,
)

__all__ = [
    "CsvExtraction",
    "CsvExtractionRow",
    "AIAnalysis",
    "FileAsset",
    "FileRegistrationOperation",
    "SecurityAuditEvent",
    "DocxExtraction",
    "DocxExtractionBlock",
    "IngestionBatch",
    "PdfExtraction",
    "ProcessingOperation",
    "ProcessingOperationEvent",
    "WorkerProcess",
    "Project",
    "ProjectInventory",
    "AnalysisReport",
    "GeneratedProjectRevision",
    "GeneratedProjectValidationResult",
    "ModernizationPlan",
    "ModernizationRun",
    "OutputPackage",
    "ReconstructionRepairAttempt",
    "ReconstructionJob",
    "ReconstructionJobSource",
    "ReconstructionPlan",
    "ReconstructionProject",
    "ReconstructionStageAttempt",
    "ReconstructionStageCheckpoint",
    "RegistrationEvent",
    "StorageObjectFinding",
    "StorageReconciliationRun",
    "StorageWriteIntent",
    "TxtExtraction",
    "TxtExtractionLine",
    "User",
    "Workspace",
    "WorkspaceMembership",
    "XlsxExtraction",
    "XlsxExtractionWorksheet",
    "XlsxExtractionCell",
    "XlsxCsvTransformation",
]
