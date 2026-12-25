import contextlib
import errno
import multiprocessing
import os
import signal
import socket
import sys
from pathlib import Path
from typing import Any

import pytest
from backend.app.services.parser_sandbox import (
    apply_csv_parser_sandbox,
    apply_office_parser_sandbox,
    apply_pdf_parser_sandbox,
    apply_text_parser_sandbox,
    apply_transformation_sandbox,
    prevent_parent_process_inspection,
)

_MEMORY_LIMIT_BYTES = 536870912


def _apply_sandbox(source_path: str, result_path: str, parser_kind: str, cpu_seconds: int) -> None:
    if parser_kind == "transformation":
        scratch_path = Path(result_path).parent / "transformation-scratch"
        scratch_path.mkdir(mode=0o700, exist_ok=True)
        scratch_file_limit = 8192
        apply_transformation_sandbox(
            (Path(source_path),),
            Path(result_path),
            scratch_path,
            memory_bytes=_MEMORY_LIMIT_BYTES,
            cpu_seconds=cpu_seconds,
            output_bytes=4096,
            file_size_bytes=scratch_file_limit,
        )
        return
    if parser_kind == "text":
        apply_text_parser_sandbox(
            Path(source_path),
            Path(result_path),
            memory_bytes=_MEMORY_LIMIT_BYTES,
            cpu_seconds=cpu_seconds,
            output_bytes=4096,
        )
        return
    if parser_kind == "csv":
        apply_csv_parser_sandbox(
            Path(source_path),
            Path(result_path),
            memory_bytes=_MEMORY_LIMIT_BYTES,
            cpu_seconds=cpu_seconds,
            output_bytes=4096,
        )
        return
    apply_sandbox = (
        apply_office_parser_sandbox if parser_kind == "office" else apply_pdf_parser_sandbox
    )
    apply_sandbox(
        Path(source_path),
        Path(result_path),
        memory_bytes=_MEMORY_LIMIT_BYTES,
        cpu_seconds=cpu_seconds,
        output_bytes=4096,
    )


def _sandbox_probe(
    result_pipe: Any,
    source_path: str,
    result_path: str,
    protected_path: str,
    parser_kind: str,
) -> None:
    try:
        _apply_sandbox(source_path, result_path, parser_kind, cpu_seconds=5)

        source_text = Path(source_path).read_text(encoding="utf-8")
        try:
            Path(protected_path).read_text(encoding="utf-8")
            protected_file_denied = False
        except PermissionError:
            protected_file_denied = True
        try:
            Path(f"/proc/{os.getppid()}/environ").read_bytes()
            parent_environment_denied = False
        except PermissionError:
            parent_environment_denied = True
        try:
            Path("/proc/self/environ").read_bytes()
            own_environment_denied = False
        except PermissionError:
            own_environment_denied = True
        try:
            Path("/etc/passwd").read_text(encoding="utf-8")
            host_file_denied = False
        except PermissionError:
            host_file_denied = True
        try:
            Path(protected_path).with_name("unauthorized-output.txt").write_text(
                "must not be written",
                encoding="utf-8",
            )
            unauthorized_write_denied = False
        except PermissionError:
            unauthorized_write_denied = True

        scratch_file_created = False
        if parser_kind == "transformation":
            scratch_file = Path(result_path).parent / "transformation-scratch" / "scratch.xml"
            scratch_file.write_bytes(b"x" * 5000)
            scratch_file_created = scratch_file.stat().st_size == 5000
            scratch_file.unlink()

        try:
            network_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            network_denied = False
        except OSError as error:
            network_denied = error.errno == errno.EPERM
        else:
            network_socket.close()

        try:
            child_pid = os.fork()
            if child_pid == 0:
                os._exit(0)
            os.waitpid(child_pid, 0)
            process_creation_denied = False
        except OSError as error:
            process_creation_denied = error.errno == errno.EPERM

        output_descriptor = os.open(result_path, os.O_WRONLY | os.O_APPEND)
        try:
            with contextlib.suppress(OSError):
                os.write(output_descriptor, b"x" * 8192)
            output_size = os.fstat(output_descriptor).st_size
        finally:
            os.close(output_descriptor)

        try:
            bytearray(1024 * 1024 * 1024)
            memory_denied = False
        except MemoryError:
            memory_denied = True

        import resource

        result_pipe.send(
            {
                "source_text": source_text,
                "protected_file_denied": protected_file_denied,
                "parent_environment_denied": parent_environment_denied,
                "own_environment_denied": own_environment_denied,
                "host_file_denied": host_file_denied,
                "unauthorized_write_denied": unauthorized_write_denied,
                "scratch_file_created": scratch_file_created,
                "network_denied": network_denied,
                "process_creation_denied": process_creation_denied,
                "output_size": output_size,
                "memory_denied": memory_denied,
                "memory_limit": resource.getrlimit(resource.RLIMIT_AS)[0],
                "cpu_limit": resource.getrlimit(resource.RLIMIT_CPU)[0],
                "file_size_limit": resource.getrlimit(resource.RLIMIT_FSIZE)[0],
                "descriptor_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
                "core_limit": resource.getrlimit(resource.RLIMIT_CORE)[0],
            }
        )
    except BaseException as error:
        result_pipe.send({"error": f"{type(error).__name__}: {error}"})
    finally:
        result_pipe.close()


def _cpu_limit_probe(source_path: str, result_path: str, parser_kind: str) -> None:
    _apply_sandbox(source_path, result_path, parser_kind, cpu_seconds=1)
    while True:
        pass


@pytest.mark.skipif(sys.platform != "linux", reason="Linux kernel sandbox controls are required")
@pytest.mark.parametrize("parser_kind", ["pdf", "office", "text", "csv", "transformation"])
def test_parser_sandbox_enforces_filesystem_network_memory_and_output_limits(
    tmp_path: Path,
    parser_kind: str,
) -> None:
    prevent_parent_process_inspection()
    source_directory = tmp_path / "source"
    result_directory = tmp_path / "result"
    source_directory.mkdir(mode=0o700)
    result_directory.mkdir(mode=0o700)
    source_path = source_directory / "input.pdf"
    protected_path = source_directory / "unapproved.txt"
    result_path = result_directory / "result.json"
    source_path.write_text("synthetic PDF source", encoding="utf-8")
    protected_path.write_text("must not be readable", encoding="utf-8")
    result_path.touch(mode=0o600)

    context = multiprocessing.get_context("spawn")
    parent_pipe, child_pipe = context.Pipe(duplex=False)
    process = context.Process(
        target=_sandbox_probe,
        args=(child_pipe, str(source_path), str(result_path), str(protected_path), parser_kind),
    )
    process.start()
    child_pipe.close()
    process.join(20)
    if process.is_alive():
        process.kill()
        process.join(5)
        pytest.fail("Sandbox probe did not finish within its test deadline.")

    assert process.exitcode == 0
    result = parent_pipe.recv()
    parent_pipe.close()
    assert "error" not in result, result
    assert result["source_text"] == "synthetic PDF source"
    assert result["protected_file_denied"] is True
    assert result["host_file_denied"] is True
    assert result["parent_environment_denied"] is True
    assert result["own_environment_denied"] is True
    assert result["unauthorized_write_denied"] is True
    assert result["scratch_file_created"] is (parser_kind == "transformation")
    assert result["network_denied"] is True
    assert result["process_creation_denied"] is True
    assert result["memory_denied"] is True
    assert result["memory_limit"] == _MEMORY_LIMIT_BYTES
    assert result["cpu_limit"] == 5
    expected_file_limit = 8192 if parser_kind == "transformation" else 4096
    assert result["file_size_limit"] == expected_file_limit
    assert result["descriptor_limit"] == 64
    assert result["core_limit"] == 0
    assert 0 < result["output_size"] <= expected_file_limit


@pytest.mark.skipif(sys.platform != "linux", reason="Linux kernel CPU limits are required")
@pytest.mark.parametrize("parser_kind", ["pdf", "office", "text", "csv", "transformation"])
def test_parser_sandbox_terminates_cpu_bound_child(
    tmp_path: Path,
    parser_kind: str,
) -> None:
    source_path = tmp_path / "input.pdf"
    result_directory = tmp_path / "result"
    result_path = result_directory / "result.json"
    source_path.write_text("synthetic PDF source", encoding="utf-8")
    result_directory.mkdir(mode=0o700)
    result_path.touch(mode=0o600)

    context = multiprocessing.get_context("spawn")
    process = context.Process(
        target=_cpu_limit_probe,
        args=(str(source_path), str(result_path), parser_kind),
    )
    process.start()
    process.join(8)
    if process.is_alive():
        process.kill()
        process.join(5)
        pytest.fail("CPU-limited parser process exceeded its hard CPU deadline.")
    assert process.exitcode == -signal.SIGXCPU
