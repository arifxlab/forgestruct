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
    """Match the routes under /files that copy a stored object to /tmp and send it."""

    segments = _segments(scope)
    return (
        scope.get("method") == "GET"
        and len(segments) >= 4
        and segments[1] == "files"
        and segments[-1] == "content"
    )


def is_liveness_request(scope: Scope) -> bool:
    return scope.get("method") in {"GET", "HEAD"} and _segments(scope) == ["", "health", "live"]
