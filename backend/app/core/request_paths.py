"""Recognize the few routes that admission control treats differently, before routing."""

from starlette.types import Scope


def _segments(scope: Scope) -> list[str]:
    # The proxy deployment sets a root path, which the ASGI path includes.
    path: str = scope.get("path", "")
    root_path = scope.get("root_path", "").rstrip("/")
    if root_path and path.startswith(f"{root_path}/"):
        path = path[len(root_path) :]
    return path.rstrip("/").split("/")


def is_upload_request(scope: Scope) -> bool:
    """Match POST /projects/{project_id}/files."""

    segments = _segments(scope)
    return (
        scope.get("method") == "POST"
        and len(segments) == 4
        and segments[1] == "projects"
        and bool(segments[2])
        and segments[3] == "files"
    )


def is_download_request(scope: Scope) -> bool:
    """Match every route that copies a stored object to /tmp and sends it.

    These are the content routes under /files, and the archives of reconstruction jobs. A test
    compares this with all routes of the application that respond with a file.
    """

    segments = _segments(scope)
    if scope.get("method") != "GET" or len(segments) < 4:
        return False
    if segments[1] == "files":
        return segments[-1] == "content"
    return (
        segments[1] == "projects"
        and segments[3] == "reconstruction-projects"
        and segments[-1] == "archive"
    )


def is_liveness_request(scope: Scope) -> bool:
    return scope.get("method") in {"GET", "HEAD"} and _segments(scope) == ["", "health", "live"]
