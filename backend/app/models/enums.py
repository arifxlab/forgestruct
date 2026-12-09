from enum import StrEnum

from sqlalchemy import Enum as SQLAlchemyEnum


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class WorkspaceRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class IngestionSourceType(StrEnum):
    SINGLE_FILE = "single_file"
    MULTIPLE_FILES = "multiple_files"
    DIRECTORY = "directory"


class IngestionStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class FileAssetStatus(StrEnum):
    REGISTERED = "registered"
    AVAILABLE = "available"
    FAILED = "failed"
    DELETED = "deleted"


class FileRegistrationStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"


class ProcessingOperationType(StrEnum):
    PDF_EXTRACTION = "pdf_extraction"
    DOCX_EXTRACTION = "docx_extraction"
    XLSX_EXTRACTION = "xlsx_extraction"
    XLSX_CSV_TRANSFORMATION = "xlsx_csv_transformation"
    CSV_EXTRACTION = "csv_extraction"


class ProcessingOperationStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"


def database_enum(enum_class: type[StrEnum], name: str) -> SQLAlchemyEnum:
    """Create a portable SQLAlchemy enum backed by a database CHECK constraint."""

    return SQLAlchemyEnum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )
