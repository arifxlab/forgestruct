import multiprocessing
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.app.filesystem_gates import FileSystemGate


def _hold_gate_in_process(root: str, acquired, release) -> None:
    gate = FileSystemGate(root, "test-object", "shared-key")
    lease = gate.acquire()
    acquired.set()
    if not release.wait(10):
        os._exit(2)
    lease.release()


def _crash_while_holding_gate(root: str, acquired) -> None:
    FileSystemGate(root, "test-object", "shared-key").acquire()
    acquired.set()
    time.sleep(10)
    os._exit(3)


def test_gate_serializes_across_processes_and_keeps_lock_file(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    release = context.Event()
    process = context.Process(
        target=_hold_gate_in_process,
        args=(str(tmp_path / "objects"), acquired, release),
    )
    process.start()

    try:
        assert acquired.wait(5)
        gate = FileSystemGate(tmp_path / "objects", "test-object", "shared-key")
        with ThreadPoolExecutor(max_workers=1) as executor:
            waiting_lease = executor.submit(gate.acquire)
            time.sleep(0.1)
            assert not waiting_lease.done()
            release.set()
            lease = waiting_lease.result(timeout=5)
            lock_path = gate._lock_path
            lease.release()

        assert lock_path.is_file()
    finally:
        release.set()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    assert process.exitcode == 0


def test_process_exit_releases_gate_for_crash_recovery(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    acquired = context.Event()
    process = context.Process(
        target=_crash_while_holding_gate,
        args=(str(tmp_path / "objects"), acquired),
    )
    process.start()

    assert acquired.wait(5)
    process.terminate()
    process.join(timeout=5)
    assert not process.is_alive()

    gate = FileSystemGate(tmp_path / "objects", "test-object", "shared-key")
    with ThreadPoolExecutor(max_workers=1) as executor:
        lease = executor.submit(gate.acquire).result(timeout=5)
    lease.release()


def test_gate_identity_normalizes_root_aliases(tmp_path: Path) -> None:
    root = tmp_path / "objects"

    first = FileSystemGate(root, "test-object", "shared-key")
    second = FileSystemGate(root / ".", "test-object", "shared-key")

    assert first.identity == second.identity
