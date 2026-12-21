from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import stat
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast


@dataclass(slots=True)
class _LocalLockEntry:
    lock: threading.Lock
    references: int = 0


_LOCAL_LOCKS: dict[str, _LocalLockEntry] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()
_ACTIVE_DESCRIPTORS: set[int] = set()
_ACTIVE_DESCRIPTORS_GUARD = threading.Lock()


class _MsvcrtModule(Protocol):
    LK_NBLCK: int
    LK_UNLCK: int

    def locking(self, descriptor: int, mode: int, nbytes: int, /) -> None: ...


def _reset_after_fork() -> None:
    global _ACTIVE_DESCRIPTORS, _ACTIVE_DESCRIPTORS_GUARD
    global _LOCAL_LOCKS, _LOCAL_LOCKS_GUARD

    inherited_descriptors = tuple(_ACTIVE_DESCRIPTORS)
    _ACTIVE_DESCRIPTORS = set()
    _ACTIVE_DESCRIPTORS_GUARD = threading.Lock()
    _LOCAL_LOCKS = {}
    _LOCAL_LOCKS_GUARD = threading.Lock()
    for descriptor in inherited_descriptors:
        with suppress(OSError):
            os.close(descriptor)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def _canonical_path(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path.expanduser().resolve())))


def _local_lock(identity: str) -> _LocalLockEntry:
    with _LOCAL_LOCKS_GUARD:
        entry = _LOCAL_LOCKS.get(identity)
        if entry is None:
            entry = _LocalLockEntry(threading.Lock())
            _LOCAL_LOCKS[identity] = entry
        entry.references += 1
        return entry


def _release_local_lock(identity: str, entry: _LocalLockEntry) -> None:
    with _LOCAL_LOCKS_GUARD:
        entry.references -= 1
        if entry.references == 0 and _LOCAL_LOCKS.get(identity) is entry:
            del _LOCAL_LOCKS[identity]


class FileSystemGate:
    """Cross-process lock for one logical object in a local filesystem namespace."""

    def __init__(self, root: str | Path, namespace: str, object_identity: str) -> None:
        canonical_root = _canonical_path(Path(root))
        namespace_identity = f"{namespace}\0{object_identity}"
        root_digest = hashlib.sha256(canonical_root.encode("utf-8")).hexdigest()
        object_digest = hashlib.sha256(namespace_identity.encode("utf-8")).hexdigest()
        self._lock_path = (
            Path(canonical_root).parent
            / ".forgestruct-gates"
            / root_digest
            / f"{object_digest}.lock"
        )
        self.identity = _canonical_path(self._lock_path)

    def _open_lock_file(self) -> int:
        lock_directory = self._lock_path.parent
        lock_directory.parent.mkdir(parents=True, exist_ok=True)
        lock_directory.mkdir(exist_ok=True)

        for directory in (lock_directory.parent, lock_directory):
            if not stat.S_ISDIR(directory.lstat().st_mode):
                raise RuntimeError("Filesystem gate directories must be real directories.")

        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self._lock_path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise RuntimeError("Filesystem gate file must be a regular file.")
            if os.fstat(descriptor).st_size == 0:
                os.lseek(descriptor, 0, os.SEEK_SET)
                os.write(descriptor, b"\0")
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    @staticmethod
    def _try_os_lock(descriptor: int) -> bool:
        if os.name == "nt":
            import msvcrt

            windows_locking = cast(_MsvcrtModule, msvcrt)
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                windows_locking.locking(descriptor, windows_locking.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(
                    exc,
                    "winerror",
                    None,
                ) in (32, 33, 36):
                    return False
                raise
            return True

        if os.name == "posix":
            fcntl = cast(Any, __import__("fcntl"))

            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

        raise RuntimeError(f"Filesystem gates are unsupported on operating system {os.name!r}.")

    @staticmethod
    def _unlock_os(descriptor: int) -> None:
        if os.name == "nt":
            import msvcrt

            windows_locking = cast(_MsvcrtModule, msvcrt)
            os.lseek(descriptor, 0, os.SEEK_SET)
            windows_locking.locking(descriptor, windows_locking.LK_UNLCK, 1)
        elif os.name == "posix":
            fcntl = cast(Any, __import__("fcntl"))

            fcntl.flock(descriptor, fcntl.LOCK_UN)
        else:
            raise RuntimeError(f"Filesystem gates are unsupported on operating system {os.name!r}.")

    def acquire(self) -> FileSystemGateLease:
        """Block until this process owns the OS gate and return its lease."""

        process_lock_entry = _local_lock(self.identity)
        process_lock_acquired = False
        descriptor: int | None = None
        try:
            process_lock_entry.lock.acquire()
            process_lock_acquired = True
            descriptor = self._open_lock_file()
            while not self._try_os_lock(descriptor):
                time.sleep(0.025)
            with _ACTIVE_DESCRIPTORS_GUARD:
                _ACTIVE_DESCRIPTORS.add(descriptor)
            return FileSystemGateLease(
                descriptor,
                self.identity,
                process_lock_entry,
                os.getpid(),
            )
        except BaseException:
            if descriptor is not None:
                os.close(descriptor)
            if process_lock_acquired:
                process_lock_entry.lock.release()
            _release_local_lock(self.identity, process_lock_entry)
            raise


class FileSystemGateLease:
    def __init__(
        self,
        descriptor: int,
        identity: str,
        process_lock_entry: _LocalLockEntry,
        owner_pid: int,
    ) -> None:
        self._descriptor = descriptor
        self._identity = identity
        self._process_lock_entry = process_lock_entry
        self._owner_pid = owner_pid
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._owner_pid != os.getpid():
            return
        with _ACTIVE_DESCRIPTORS_GUARD:
            _ACTIVE_DESCRIPTORS.discard(self._descriptor)
        try:
            FileSystemGate._unlock_os(self._descriptor)
        finally:
            try:
                os.close(self._descriptor)
            finally:
                self._process_lock_entry.lock.release()
                _release_local_lock(self._identity, self._process_lock_entry)


@contextmanager
def acquire_filesystem_gates(gates: Iterable[FileSystemGate]) -> Iterator[None]:
    """Acquire distinct gates in canonical path order and release in reverse."""

    ordered = sorted(
        {gate.identity: gate for gate in gates}.values(),
        key=lambda gate: gate.identity,
    )
    leases: list[FileSystemGateLease] = []
    try:
        for gate in ordered:
            leases.append(gate.acquire())
        yield
    finally:
        for lease in reversed(leases):
            lease.release()


async def run_blocking_to_completion[ResultT](
    function: Callable[..., ResultT],
    *args: object,
    **kwargs: object,
) -> ResultT:
    """Run blocking work and defer cancellation until its thread has terminated."""

    operation = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    cancellation_requested = False

    while not operation.done():
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError:
            cancellation_requested = True

    if cancellation_requested:
        with suppress(BaseException):
            operation.result()
        raise asyncio.CancelledError

    return operation.result()


async def _acquire_gate(gate: FileSystemGate) -> FileSystemGateLease:
    acquisition = asyncio.create_task(asyncio.to_thread(gate.acquire))
    cancellation_requested = False

    while not acquisition.done():
        try:
            await asyncio.shield(acquisition)
        except asyncio.CancelledError:
            cancellation_requested = True

    lease = acquisition.result()
    if cancellation_requested:
        await run_blocking_to_completion(lease.release)
        raise asyncio.CancelledError
    return lease


@asynccontextmanager
async def hold_filesystem_gates(gates: Iterable[FileSystemGate]) -> AsyncIterator[None]:
    """Hold distinct gates in canonical order across asynchronous coordination."""

    ordered = sorted(
        {gate.identity: gate for gate in gates}.values(),
        key=lambda gate: gate.identity,
    )
    leases: list[FileSystemGateLease] = []
    try:
        for gate in ordered:
            leases.append(await _acquire_gate(gate))
        yield
    finally:
        for lease in reversed(leases):
            await run_blocking_to_completion(lease.release)


@asynccontextmanager
async def hold_filesystem_gate(gate: FileSystemGate) -> AsyncIterator[None]:
    """Hold an OS gate across async work, including terminal filesystem calls."""

    async with hold_filesystem_gates((gate,)):
        yield
