"""Application ORM models.

Import all mapped models here so SQLAlchemy can resolve string-based
relationships regardless of which model a caller imports first.
"""

from backend.app.models.docx_extraction import DocxExtraction, DocxExtractionBlock
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.ingestion_batch import IngestionBatch
from backend.app.models.pdf_extraction import PdfExtraction
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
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
    "FileAsset",
    "FileRegistrationOperation",
    "DocxExtraction",
    "DocxExtractionBlock",
    "IngestionBatch",
    "PdfExtraction",
    "ProcessingOperation",
    "Project",
    "User",
    "Workspace",
    "WorkspaceMembership",
    "XlsxExtraction",
    "XlsxExtractionWorksheet",
    "XlsxExtractionCell",
    "XlsxCsvTransformation",
]
