from enum import StrEnum

from sqlalchemy import Enum as SQLAlchemyEnum


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETING = "deleting"
    DELETED = "deleted"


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
    CANCELLED = "cancelled"


class FileAssetStatus(StrEnum):
    REGISTERED = "registered"
    AVAILABLE = "available"
    FAILED = "failed"
    QUARANTINED = "quarantined"
    DELETED = "deleted"


class FileRegistrationStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"
    QUARANTINED = "quarantined"
    DISCARDED = "discarded"


class MalwareScanStatus(StrEnum):
    NOT_SCANNED = "not_scanned"
    CLEAN = "clean"
    INFECTED = "infected"


class RegistrationEventAction(StrEnum):
    RETRY_REQUESTED = "retry_requested"
    RESCAN_REQUESTED = "rescan_requested"
    QUARANTINED = "quarantined"
    DISCARDED = "discarded"
    QUARANTINE_EXPIRED = "quarantine_expired"


class ProcessingOperationEventAction(StrEnum):
    RETRY_REQUESTED = "retry_requested"
    RECOVERY_REQUESTED = "recovery_requested"
    LEASE_RECLAIMED = "lease_reclaimed"
    ATTEMPTS_EXHAUSTED = "attempts_exhausted"


class ProcessingOperationActor(StrEnum):
    OPERATOR = "operator"
    SYSTEM = "system"


class SecurityAuditActor(StrEnum):
    USER = "user"
    # A person with access to the server ran one of the administration scripts.
    ADMINISTRATION_SCRIPT = "administration_script"


class SecurityAuditAction(StrEnum):
    WORKSPACE_MEMBER_ADDED = "workspace_member_added"
    WORKSPACE_MEMBER_ROLE_CHANGED = "workspace_member_role_changed"
    WORKSPACE_MEMBER_REMOVED = "workspace_member_removed"
    PROJECT_DELETION_REQUESTED = "project_deletion_requested"
    FILE_DELETION_REQUESTED = "file_deletion_requested"
    AI_ANALYSIS_REQUESTED = "ai_analysis_requested"
    RECONSTRUCTION_AI_REPAIR_ALLOWED = "reconstruction_ai_repair_allowed"
    USER_CREATED = "user_created"
    WORKSPACE_CREATED = "workspace_created"
    PLATFORM_OPERATOR_GRANTED = "platform_operator_granted"


class StorageFindingKind(StrEnum):
    MISSING_OBJECT = "missing_object"
    CLEANUP_FAILED = "cleanup_failed"


class ProcessingOperationType(StrEnum):
    PDF_EXTRACTION = "pdf_extraction"
    DOCX_EXTRACTION = "docx_extraction"
    XLSX_EXTRACTION = "xlsx_extraction"
    XLSX_CSV_TRANSFORMATION = "xlsx_csv_transformation"
    CSV_EXTRACTION = "csv_extraction"
    TXT_EXTRACTION = "txt_extraction"
    PROJECT_INVENTORY = "project_inventory"
    AI_ANALYSIS = "ai_analysis"
    FILE_PURGE = "file_purge"
    PROJECT_PURGE = "project_purge"
    RECONSTRUCTION_ANALYSIS = "reconstruction_analysis"
    RECONSTRUCTION_GENERATION = "reconstruction_generation"
    RECONSTRUCTION_VALIDATION = "reconstruction_validation"
    RECONSTRUCTION_PACKAGING = "reconstruction_packaging"
    MODERNIZATION_ANALYSIS = "modernization_analysis"


class ProcessingOperationStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"
    CANCELLED = "cancelled"


class WorkerState(StrEnum):
    STARTING = "starting"
    READY = "ready"
    STOPPING = "stopping"
    STOPPED = "stopped"


class WorkerType(StrEnum):
    REGISTRATION = "registration"
    PROCESSING = "processing"


class ReconstructionStrategy(StrEnum):
    FAITHFUL = "faithful"
    MODERNIZATION = "modernization"


class ReconstructionMode(StrEnum):
    ANALYSIS_ONLY = "analysis_only"
    RECONSTRUCTION = "reconstruction"


class ReconstructionJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class ReconstructionOutcome(StrEnum):
    ANALYSIS_ONLY = "analysis_only"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILURE = "failure"
    CANCELED = "canceled"


class ModernizationRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class ModernizationOutcome(StrEnum):
    ANALYSIS_ONLY = "analysis_only"
    FAILURE = "failure"
    CANCELED = "canceled"


class ReconstructionRepairStatus(StrEnum):
    APPLIED = "applied"
    SKIPPED = "skipped"
    FAILED = "failed"


class ReconstructionStage(StrEnum):
    INTAKE = "intake"
    CLASSIFICATION = "classification"
    ASSET_DEPENDENCY_ANALYSIS = "asset_dependency_analysis"
    BEHAVIOR_UI_ANALYSIS = "behavior_ui_analysis"
    PLANNING = "planning"
    GENERATION = "generation"
    VALIDATION = "validation"
    REPAIR = "repair"
    PACKAGING = "packaging"


class ReconstructionCheckpointStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class StorageWriteIntentObjectKind(StrEnum):
    PERSISTENT_STORAGE = "persistent_storage"
    STAGING_READY = "staging_ready"
    STAGING_INCOMING = "staging_incoming"
    STORAGE_TEMPORARY = "storage_temporary"
    STAGING_TEMPORARY = "staging_temporary"


class StorageWriteIntentState(StrEnum):
    RESERVED = "reserved"
    WRITING = "writing"
    PUBLISHED = "published"
    PURGE_PENDING = "purge_pending"
    PURGED = "purged"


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
