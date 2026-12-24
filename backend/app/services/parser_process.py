import errno
import json
import os
import stat
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import fields, is_dataclass
from pathlib import Path
from threading import Event
from typing import Any

_CHILD_ENVIRONMENT_ALLOWLIST = frozenset(
    {"LANG", "LC_ALL", "LC_CTYPE", "PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}
)
_POSIX_SIGKILL = 9


class ParserProcessError(RuntimeError):
    """Raised when an isolated parser process cannot be used safely."""


class ParserProcessCancelled(ParserProcessError):
    """Raised after a cancelled parser child has been terminated and reaped."""


class ParserProcessTimeout(ParserProcessError):
    """Raised after a parser child exceeds its wall-clock deadline."""


def build_parser_command(
    module_path: str,
    entrypoint: str,
    arguments: list[str],
) -> list[str]:
    project_root = Path(__file__).resolve().parents[3]
    bootstrap = (
        "import sys\n"
        f"sys.path.insert(0, {str(project_root)!r})\n"
        f"from {module_path} import {entrypoint}\n"
        f"{entrypoint}()\n"
    )
    return [sys.executable, "-I", "-c", bootstrap, *arguments]


def _child_environment() -> dict[str, str]:
    if sys.platform.startswith("linux"):
        return {"LC_CTYPE": "C.UTF-8"}
    if os.name != "nt":
        return {}
    return {key: os.environ[key] for key in _CHILD_ENVIRONMENT_ALLOWLIST if key in os.environ}


def _kill_and_reap(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        try:
            if os.name == "nt":
                process.kill()
            else:
                kill_process_group = getattr(os, "kill" + "pg", None)
                if kill_process_group is None:
                    process.kill()
                else:
                    kill_process_group(process.pid, _POSIX_SIGKILL)
        except OSError:
            with suppress(OSError):
                process.kill()
    process.wait()


def run_parser_process(
    command: list[str],
    *,
    timeout_seconds: float,
    cancellation: Event,
    cwd: Path | None = None,
) -> int:
    if timeout_seconds <= 0:
        raise ValueError("Parser process timeout must be positive.")
    if cancellation.is_set():
        raise ParserProcessCancelled("Parser execution was cancelled before startup.")

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_child_environment(),
            close_fds=True,
            start_new_session=os.name != "nt",
            cwd=cwd,
        )
    except OSError as error:
        raise ParserProcessError("The isolated parser process could not be started.") from error

    deadline = time.monotonic() + timeout_seconds
    try:
        while True:
            exit_code = process.poll()
            if exit_code is not None:
                return process.wait()
            if cancellation.is_set():
                raise ParserProcessCancelled("Parser execution was cancelled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ParserProcessTimeout("Parser execution exceeded its wall-clock limit.")
            cancellation.wait(min(0.05, remaining))
    except BaseException:
        _kill_and_reap(process)
        raise


def _json_default(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    raise TypeError(f"Unsupported parser result type: {type(value).__name__}")


def write_parser_result(path: Path, payload: dict[str, Any]) -> None:
    result_bytes = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_json_default,
    ).encode("utf-8")
    try:
        resource = __import__("resource")
    except ImportError:
        maximum_bytes = None
    else:
        maximum_bytes = resource.getrlimit(resource.RLIMIT_FSIZE)[0]
        if maximum_bytes == resource.RLIM_INFINITY:
            maximum_bytes = None
    if maximum_bytes is not None and len(result_bytes) > maximum_bytes:
        raise OSError(errno.EFBIG, "Parser result exceeds the operating-system file-size limit.")
    descriptor = os.open(path, os.O_WRONLY | os.O_TRUNC)
    with os.fdopen(descriptor, "wb") as result_file:
        result_file.write(result_bytes)


def read_parser_result(path: Path, *, max_bytes: int) -> dict[str, Any]:
    try:
        result_stat = path.lstat()
        if not stat.S_ISREG(result_stat.st_mode) or result_stat.st_size > max_bytes:
            raise ParserProcessError("The isolated parser returned an invalid result file.")
        result_bytes = path.read_bytes()
        if len(result_bytes) != result_stat.st_size or len(result_bytes) > max_bytes:
            raise ParserProcessError("The isolated parser result exceeded its size limit.")
        payload = json.loads(result_bytes)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ParserProcessError("The isolated parser returned an unreadable result.") from error
    if not isinstance(payload, dict):
        raise ParserProcessError("The isolated parser returned an invalid result envelope.")
    return payload
