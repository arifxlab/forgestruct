"""Describe exceptions for logs without copying the messages they carry."""

import traceback
from pathlib import Path
from typing import TypedDict

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_MAX_CHAIN_LENGTH = 5
_MAX_FRAMES = 30
_INNERMOST_FRAMES = 5


class ExceptionTraceEntry(TypedDict):
    type: str
    frames: list[str]


class ExceptionDescription(TypedDict):
    exception_type: str
    exception_trace: list[ExceptionTraceEntry]


def describe_exception(error: BaseException) -> ExceptionDescription:
    """Return log fields naming an exception, its causes and where each was raised.

    Exception messages can hold credentials, SQL parameters or document contents, so only
    types and code locations are reported. Causes hidden by ``raise ... from None`` are
    included, because hiding the message is why the application uses it.
    """

    trace: list[ExceptionTraceEntry] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(trace) < _MAX_CHAIN_LENGTH:
        seen.add(id(current))
        trace.append({"type": type(current).__name__, "frames": _describe_frames(current)})
        current = current.__cause__ or current.__context__
    return {"exception_type": type(error).__name__, "exception_trace": trace}


def _describe_frames(error: BaseException) -> list[str]:
    """List application frames plus the innermost library frames, outermost first."""

    frames = [
        (frame.f_code.co_filename, line_number, frame.f_code.co_name)
        for frame, line_number in traceback.walk_tb(error.__traceback__)
    ]
    first_innermost = len(frames) - _INNERMOST_FRAMES
    described = []
    for index, (filename, line_number, function) in enumerate(frames):
        location, is_application = _describe_location(filename)
        if is_application or index >= first_innermost:
            described.append(f"{location}:{line_number} in {function}")
    return described[-_MAX_FRAMES:]


def _describe_location(filename: str) -> tuple[str, bool]:
    path = Path(filename)
    if "site-packages" in path.parts:
        return Path(*path.parts[path.parts.index("site-packages") + 1 :]).as_posix(), False
    if path.is_relative_to(_REPOSITORY_ROOT):
        return path.relative_to(_REPOSITORY_ROOT).as_posix(), True
    return path.name, False
