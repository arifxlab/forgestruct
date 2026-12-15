import pytest
from backend.app.models.enums import ProcessingOperationType
from backend.app.services.processing_operation_executor import _classify_failure
from backend.app.services.processing_operation_failure import ProcessingFailureDisposition
from backend.app.services.project_inventory import (
    ProjectInventoryInvalidArchiveError,
    ProjectInventoryLimitError,
    ProjectInventoryUnsupportedFileError,
)


@pytest.mark.parametrize(
    ("error", "disposition", "error_code"),
    [
        (
            ProjectInventoryLimitError("uncompressed"),
            ProcessingFailureDisposition.PERMANENT,
            "PROJECT_INVENTORY_UNCOMPRESSED_SIZE_LIMIT_EXCEEDED",
        ),
        (
            ProjectInventoryUnsupportedFileError("unsupported"),
            ProcessingFailureDisposition.PERMANENT,
            "PROJECT_INVENTORY_UNSUPPORTED_FILE",
        ),
        (
            ProjectInventoryInvalidArchiveError("unsafe"),
            ProcessingFailureDisposition.PERMANENT,
            "PROJECT_INVENTORY_INVALID_ARCHIVE",
        ),
        (
            RuntimeError("temporary storage outage"),
            ProcessingFailureDisposition.RETRYABLE,
            "PROJECT_INVENTORY_FAILED",
        ),
    ],
)
def test_project_inventory_failures_use_durable_operation_dispositions(
    error: Exception,
    disposition: ProcessingFailureDisposition,
    error_code: str,
) -> None:
    actual_disposition, actual_error_code, _ = _classify_failure(
        error,
        ProcessingOperationType.PROJECT_INVENTORY,
    )

    assert actual_disposition == disposition
    assert actual_error_code == error_code
