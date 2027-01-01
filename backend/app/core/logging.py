import json
import logging
import logging.config
import re
import sys
from datetime import UTC, datetime
from typing import Any

from backend.app.core.exception_reporting import describe_exception
from backend.app.core.request_context import get_log_context, get_request_id

_EVENT_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,79}\Z")
_SAFE_EVENTS = frozenset(
    {
        "administration_actor_missing",
        "api_rate_limit_clock_changed",
        "api_rate_limit_degraded",
        "api_rate_limit_lease_failed",
        "api_rate_limit_restored",
        "api_rate_limit_shared",
        "api_rate_limit_split",
        "application_event",
        "application_shutdown",
        "application_startup",
        "application_startup_cleanup_failed",
        "authentication_failed",
        "authorization_denied",
        "database_engine_dispose",
        "file_asset_quarantined",
        "file_inspection_backfill_failed",
        "http_request_completed",
        "metrics_query_failed",
        "orphan_storage_cleanup_failed",
        "processing_attempts_exhausted",
        "processing_lease_renewal_failed",
        "processing_operation_attempt_failed",
        "processing_operation_execution_failed",
        "processing_operation_lease_recovered",
        "processing_operation_manual_retry_scheduled",
        "processing_operation_processed",
        "processing_operation_recovered",
        "processing_operation_recovery_skipped",
        "processing_operation_transitioned",
        "processing_retry_scheduled",
        "processing_worker_heartbeat_failed",
        "processing_worker_iteration_failed",
        "processing_worker_started",
        "processing_worker_stopped",
        "storage_quota_rejected",
        "readiness_dependency_unavailable",
        "registration_attempts_exhausted",
        "registration_commit_recovered",
        "registration_discard_cleanup_deferred",
        "registration_lease_renewal_failed",
        "registration_operation_attempt_failed",
        "registration_operation_data_invalid",
        "registration_operation_lease_recovered",
        "registration_operation_processed",
        "registration_operation_transitioned",
        "registration_outcome_unknown",
        "registration_quarantined",
        "registration_retry_scheduled",
        "registration_staging_cleanup_deferred",
        "registration_staging_cleanup_recovered",
        "registration_staging_cleanup_recovery_failed",
        "registration_staging_recovery_iteration_failed",
        "registration_storage_cleanup_iteration_failed",
        "registration_storage_cleanup_failed",
        "registration_worker_heartbeat_failed",
        "registration_worker_iteration_failed",
        "registration_worker_started",
        "registration_worker_stopped",
        "redis_connection_close",
        "request_throttled",
        "safe_failure",
        "staging_activity_renewal_failed",
        "staging_cleanup_failed",
        "staging_file_inspection_failed",
        "staging_file_removal_failed",
        "staging_file_publication_cleanup_failed",
        "staging_intent_cleanup_failed",
        "storage_capacity_exhausted",
        "storage_descriptor_close_failed",
        "storage_reconciliation_cycle_failed",
        "storage_reconciliation_cycle_unresolved",
        "storage_temporary_file_cleanup_failed",
        "unhandled_http_exception",
    }
)


class JsonFormatter(logging.Formatter):
    """Format log records as structured JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC)

        payload: dict[str, Any] = {
            "timestamp": timestamp.isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": _safe_event(getattr(record, "event", None)),
        }

        for field in (
            "request_id",
            "workspace_id",
            "project_id",
            "file_asset_id",
            "operation_id",
            "worker_id",
            "actor_user_id",
            "account_digest",
            "source_address",
            "method",
            "path",
            "status_code",
            "duration_ms",
            "outcome",
            "error_code",
            "signature",
            "object_kind",
            "object_key",
            "next_attempt_at",
            "retry_delay_seconds",
            "exception_type",
            "exception_trace",
            "quota_error_type",
            "environment",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value

        if record.exc_info and record.exc_info[1] is not None:
            for field, value in describe_exception(record.exc_info[1]).items():
                payload.setdefault(field, value)

        return json.dumps(payload, default=str, ensure_ascii=False)


def _safe_event(value: object) -> str:
    if isinstance(value, str) and value in _SAFE_EVENTS and _EVENT_PATTERN.fullmatch(value):
        return value
    return "application_event"


class RequestContextFilter(logging.Filter):
    """Attach correlation and tenant IDs without copying untrusted log fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = get_request_id()
        for key, value in get_log_context().items():
            if not getattr(record, key, None):
                setattr(record, key, value)
        return True


def configure_logging(log_level: str = "INFO") -> None:
    """Configure consistent application-wide structured logging."""

    level = getattr(logging, log_level.upper(), None)

    if not isinstance(level, int):
        raise ValueError(f"Unsupported logging level: {log_level}")

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestContextFilter())

    logging.basicConfig(
        level=level,
        handlers=[handler],
        force=True,
    )

    logging.captureWarnings(True)


def get_logger(name: str) -> logging.Logger:
    """Return a named application logger."""

    return logging.getLogger(name)
