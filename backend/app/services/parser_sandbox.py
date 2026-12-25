import ctypes
import errno
import os
import platform
import signal
import sys
import sysconfig
from pathlib import Path
from typing import Any


class ParserSandboxError(RuntimeError):
    """Raised when mandatory parser isolation cannot be established."""


_LANDLOCK_CREATE_RULESET = 444
_LANDLOCK_ADD_RULE = 445
_LANDLOCK_RESTRICT_SELF = 446
_LANDLOCK_CREATE_RULESET_VERSION = 1
_LANDLOCK_RULE_PATH_BENEATH = 1
_LANDLOCK_ACCESS_FS_WRITE_FILE = 1 << 1
_LANDLOCK_ACCESS_FS_READ_FILE = 1 << 2
_LANDLOCK_ACCESS_FS_READ_DIR = 1 << 3
_LANDLOCK_ACCESS_FS_REMOVE_FILE = 1 << 5
_LANDLOCK_ACCESS_FS_MAKE_REG = 1 << 8
_LANDLOCK_ACCESS_FS_TRUNCATE = 1 << 14
_LANDLOCK_ACCESS_NET_BIND_TCP = 1 << 0
_LANDLOCK_ACCESS_NET_CONNECT_TCP = 1 << 1
_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_DUMPABLE = 4
_PR_SET_PDEATHSIG = 1
_SCMP_ACT_ALLOW = 0x7FFF0000
_SCMP_ACT_ERRNO = 0x00050000
_SCMP_FLTATR_CTL_NNP = 3


class _LandlockRulesetAttr(ctypes.Structure):
    _fields_ = [
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
    ]


class _LandlockPathBeneathAttr(ctypes.Structure):
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int),
        ("reserved", ctypes.c_uint32),
    ]


def _raise_errno(operation: str) -> None:
    error_number = ctypes.get_errno()
    raise ParserSandboxError(f"Parser sandbox could not {operation}: {os.strerror(error_number)}")


def _landlock_syscall(libc: Any, number: int, *arguments: Any) -> int:
    result = libc.syscall(ctypes.c_long(number), *arguments)
    if result < 0:
        _raise_errno("apply filesystem restrictions")
    return int(result)


def prevent_parent_process_inspection() -> None:
    """Prevent same-UID parser children from reading the service process via procfs."""

    if not sys.platform.startswith("linux"):
        raise ParserSandboxError("Parent process isolation requires Linux.")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        _raise_errno("disable parent process inspection")


def set_parent_death_signal() -> None:
    """Kill an isolated child if its supervising service process exits unexpectedly."""

    if not sys.platform.startswith("linux"):
        return
    parent_pid = os.getppid()
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
        _raise_errno("configure parent-death signal")
    if os.getppid() != parent_pid or parent_pid == 1:
        os.kill(os.getpid(), signal.SIGKILL)


def _set_resource_limits(
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
) -> None:
    try:
        resource = __import__("resource")
    except ImportError as error:
        raise ParserSandboxError("OS resource limits are unavailable on this platform.") from error

    limits = (
        (resource.RLIMIT_AS, memory_bytes, memory_bytes),
        (resource.RLIMIT_CPU, max(1, cpu_seconds), max(2, cpu_seconds + 1)),
        (resource.RLIMIT_FSIZE, output_bytes, output_bytes),
        (resource.RLIMIT_NOFILE, 64, 64),
        (resource.RLIMIT_CORE, 0, 0),
    )
    for limit, soft, hard in limits:
        try:
            resource.setrlimit(limit, (soft, hard))
        except (OSError, ValueError) as error:
            raise ParserSandboxError("OS resource limits could not be enforced.") from error


def _prepare_seccomp() -> tuple[Any, Any]:
    try:
        library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    except OSError as error:
        raise ParserSandboxError("The libseccomp runtime could not be loaded.") from error

    library.seccomp_init.argtypes = [ctypes.c_uint]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    library.seccomp_rule_add.restype = ctypes.c_int
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_load.restype = ctypes.c_int
    library.seccomp_attr_set.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32]
    library.seccomp_attr_set.restype = ctypes.c_int
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    library.seccomp_release.restype = None

    context = library.seccomp_init(_SCMP_ACT_ALLOW)
    if not context:
        raise ParserSandboxError("A seccomp policy could not be created.")

    denied_syscalls = (
        "socket",
        "socketpair",
        "connect",
        "bind",
        "listen",
        "accept",
        "accept4",
        "sendto",
        "recvfrom",
        "sendmsg",
        "recvmsg",
        "shutdown",
        "ptrace",
        "process_vm_readv",
        "process_vm_writev",
        "pidfd_getfd",
        "pidfd_send_signal",
        "io_uring_setup",
        "io_uring_enter",
        "io_uring_register",
        "kill",
        "tkill",
        "tgkill",
        "fork",
        "vfork",
        "clone",
        "clone3",
        "execve",
        "execveat",
        "mount",
        "umount2",
        "pivot_root",
        "unshare",
        "setns",
        "bpf",
        "keyctl",
        "perf_event_open",
        "init_module",
        "finit_module",
        "delete_module",
        "kexec_load",
        "open_by_handle_at",
        "userfaultfd",
    )
    resolved_count = 0
    required_syscalls = {"socket", "socketpair", "connect", "sendto", "recvfrom"}
    resolved_required: set[str] = set()
    try:
        for name in denied_syscalls:
            syscall_number = library.seccomp_syscall_resolve_name(name.encode("ascii"))
            if syscall_number < 0:
                continue
            action = _SCMP_ACT_ERRNO | errno.EPERM
            if library.seccomp_rule_add(context, action, syscall_number, 0) < 0:
                raise ParserSandboxError("A seccomp rule could not be added.")
            resolved_count += 1
            if name in required_syscalls:
                resolved_required.add(name)
        if resolved_count == 0 or resolved_required != required_syscalls:
            raise ParserSandboxError("Required network syscalls could not be blocked.")
    except BaseException:
        library.seccomp_release(context)
        raise
    return library, context


def _apply_landlock(
    source_paths: tuple[Path, ...],
    result_path: Path,
    scratch_path: Path | None = None,
) -> None:
    if platform.machine().lower() not in {"x86_64", "amd64", "aarch64", "arm64"}:
        raise ParserSandboxError("Landlock is unsupported on this processor architecture.")

    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi_version = _landlock_syscall(
        libc,
        _LANDLOCK_CREATE_RULESET,
        ctypes.c_void_p(),
        ctypes.c_size_t(0),
        ctypes.c_uint32(_LANDLOCK_CREATE_RULESET_VERSION),
    )
    if abi_version < 1:
        raise ParserSandboxError("The Linux kernel does not provide Landlock filesystem rules.")

    handled_access_fs = (1 << 13) - 1
    if abi_version >= 2:
        handled_access_fs |= 1 << 13
    if abi_version >= 3:
        handled_access_fs |= 1 << 14
    handled_access_net = 0
    if abi_version >= 4:
        handled_access_net = _LANDLOCK_ACCESS_NET_BIND_TCP | _LANDLOCK_ACCESS_NET_CONNECT_TCP

    ruleset_attr = _LandlockRulesetAttr(handled_access_fs, handled_access_net)
    attr_size = ctypes.sizeof(ruleset_attr) if abi_version >= 4 else ctypes.sizeof(ctypes.c_uint64)
    ruleset_fd = _landlock_syscall(
        libc,
        _LANDLOCK_CREATE_RULESET,
        ctypes.byref(ruleset_attr),
        ctypes.c_size_t(attr_size),
        ctypes.c_uint32(0),
    )
    path_fds: list[int] = []

    def add_path(path: Path, access: int) -> None:
        flags = getattr(os, "O_PATH", os.O_RDONLY) | getattr(os, "O_CLOEXEC", 0)
        descriptor = os.open(path, flags)
        path_fds.append(descriptor)
        rule = _LandlockPathBeneathAttr(access, descriptor, 0)
        result = _landlock_syscall(
            libc,
            _LANDLOCK_ADD_RULE,
            ctypes.c_int(ruleset_fd),
            ctypes.c_uint32(_LANDLOCK_RULE_PATH_BENEATH),
            ctypes.byref(rule),
            ctypes.c_uint32(0),
        )
        if result != 0:
            raise ParserSandboxError("A Landlock path rule could not be added.")

    try:
        read_access = _LANDLOCK_ACCESS_FS_READ_FILE | _LANDLOCK_ACCESS_FS_READ_DIR
        runtime_roots = {
            Path(sys.prefix).resolve(),
            Path(sys.base_prefix).resolve(),
        }
        for key in ("stdlib", "platstdlib", "purelib", "platlib"):
            value = sysconfig.get_paths().get(key)
            if value:
                runtime_roots.add(Path(value).resolve())
        for runtime_root in sorted(runtime_roots):
            if runtime_root.exists() and runtime_root.is_dir():
                add_path(runtime_root, read_access)

        sources = tuple(source_path.resolve(strict=True) for source_path in source_paths)
        result_file = result_path.resolve(strict=True)
        if not sources or result_file in sources:
            raise ParserSandboxError("The parser input and result paths are invalid.")
        if not result_file.is_file():
            raise ParserSandboxError("The parser result target is not a regular file.")
        for parent in sorted({source.parent for source in sources}):
            add_path(parent, _LANDLOCK_ACCESS_FS_READ_DIR)
        for source in sources:
            if not source.is_file():
                raise ParserSandboxError("A parser input target is not a regular file.")
            add_path(source, _LANDLOCK_ACCESS_FS_READ_FILE)
        result_access = _LANDLOCK_ACCESS_FS_WRITE_FILE
        if abi_version >= 3:
            result_access |= _LANDLOCK_ACCESS_FS_TRUNCATE
        add_path(result_file, result_access)
        if scratch_path is not None:
            scratch = scratch_path.resolve(strict=True)
            if not scratch.is_dir() or scratch.parent != result_file.parent:
                raise ParserSandboxError("The parser scratch directory is outside its workspace.")
            scratch_access = (
                _LANDLOCK_ACCESS_FS_READ_FILE
                | _LANDLOCK_ACCESS_FS_READ_DIR
                | _LANDLOCK_ACCESS_FS_WRITE_FILE
                | _LANDLOCK_ACCESS_FS_MAKE_REG
                | _LANDLOCK_ACCESS_FS_REMOVE_FILE
            )
            if abi_version >= 3:
                scratch_access |= _LANDLOCK_ACCESS_FS_TRUNCATE
            add_path(scratch, scratch_access)

        if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            _raise_errno("set no-new-privileges")
        _landlock_syscall(
            libc,
            _LANDLOCK_RESTRICT_SELF,
            ctypes.c_int(ruleset_fd),
            ctypes.c_uint32(0),
        )
    except OSError as error:
        raise ParserSandboxError("A Landlock path could not be opened.") from error
    finally:
        for descriptor in path_fds:
            os.close(descriptor)
        os.close(ruleset_fd)


def _apply_parser_sandbox(
    source_paths: tuple[Path, ...],
    result_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
    scratch_path: Path | None = None,
    file_size_bytes: int | None = None,
) -> None:
    """Confine a Linux parser child to bounded resources and its input/output paths."""

    if not sys.platform.startswith("linux"):
        raise ParserSandboxError("The Linux parser sandbox is unavailable on this platform.")
    if memory_bytes <= 0 or cpu_seconds <= 0 or output_bytes <= 0:
        raise ValueError("Parser sandbox limits must be positive.")
    effective_file_size = output_bytes if file_size_bytes is None else file_size_bytes
    if effective_file_size < output_bytes:
        raise ValueError("Parser file-size limit cannot be smaller than its output limit.")

    set_parent_death_signal()
    os.environ.clear()
    os.umask(0o077)
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    _set_resource_limits(
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=effective_file_size,
    )
    seccomp_library, seccomp_context = _prepare_seccomp()
    try:
        _apply_landlock(source_paths, result_path, scratch_path)
        if (
            seccomp_library.seccomp_attr_set(
                seccomp_context,
                _SCMP_FLTATR_CTL_NNP,
                1,
            )
            < 0
        ):
            raise ParserSandboxError("Seccomp no-new-privileges could not be enabled.")
        if seccomp_library.seccomp_load(seccomp_context) < 0:
            raise ParserSandboxError("The seccomp policy could not be loaded.")
    finally:
        seccomp_library.seccomp_release(seccomp_context)


def apply_pdf_parser_sandbox(
    source_path: Path,
    result_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
) -> None:
    """Confine a Linux PDF parser child to bounded resources and its input/output paths."""

    _apply_parser_sandbox(
        (source_path,),
        result_path,
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=output_bytes,
    )


def apply_office_parser_sandbox(
    source_path: Path,
    result_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
) -> None:
    """Confine a Linux DOCX/XLSX parser child to bounded resources and paths."""

    _apply_parser_sandbox(
        (source_path,),
        result_path,
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=output_bytes,
    )


def apply_csv_parser_sandbox(
    source_path: Path,
    result_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
) -> None:
    """Confine a Linux CSV parser child to bounded resources and paths."""

    _apply_parser_sandbox(
        (source_path,),
        result_path,
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=output_bytes,
    )


def apply_text_parser_sandbox(
    source_path: Path,
    result_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
) -> None:
    """Confine a Linux plain-text parser child to bounded resources and paths."""

    _apply_parser_sandbox(
        (source_path,),
        result_path,
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=output_bytes,
    )


def apply_transformation_sandbox(
    input_paths: tuple[Path, ...],
    result_path: Path,
    scratch_path: Path,
    *,
    memory_bytes: int,
    cpu_seconds: int,
    output_bytes: int,
    file_size_bytes: int,
) -> None:
    """Confine a Linux transformation child to bounded resources and exact file paths."""

    _apply_parser_sandbox(
        input_paths,
        result_path,
        memory_bytes=memory_bytes,
        cpu_seconds=cpu_seconds,
        output_bytes=output_bytes,
        scratch_path=scratch_path,
        file_size_bytes=file_size_bytes,
    )
