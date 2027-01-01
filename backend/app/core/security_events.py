"""Structured log events for refused requests.

Anyone can cause these events, so they go to the log and never to the database. Authorized
security-sensitive changes are recorded in security_audit_events instead.
"""

from backend.app.core.logging import get_logger
from backend.app.core.request_context import get_source_address

logger = get_logger("forgestruct.security")

_EVENT_BY_STATUS = {
    401: "authentication_failed",
    403: "authorization_denied",
    429: "request_throttled",
}


def log_security_event(event: str, **fields: str) -> None:
    """Log a refusal with its source. The log context adds the request and the signed-in user."""

    logger.warning(
        "Request refused",
        extra={"event": event, "source_address": get_source_address(), **fields},
    )


def log_refused_status(status_code: int, *, method: str, path: str) -> None:
    """Log a response status that means the request was refused for a security reason."""

    event = _EVENT_BY_STATUS.get(status_code)
    if event is not None:
        log_security_event(event, method=method, path=path)
