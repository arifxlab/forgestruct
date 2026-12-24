import json
import logging

from backend.app.core.logging import JsonFormatter


def test_json_formatter_preserves_allowlisted_storage_quota_error_category() -> None:
    record = logging.LogRecord(
        name="backend.app.api.file_registration",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="File registration rejected by project storage quota",
        args=(),
        exc_info=None,
    )
    record.event = "project_storage_quota_rejected"
    record.quota_error_type = "ProjectStorageUsageUnknownError"

    payload = json.loads(JsonFormatter().format(record))

    assert payload["event"] == "project_storage_quota_rejected"
    assert payload["quota_error_type"] == "ProjectStorageUsageUnknownError"
    assert "message" not in payload
