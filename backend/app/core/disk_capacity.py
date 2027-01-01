"""Keep a reserve of free space on every volume, and recognize a volume that is full.

The logical quotas count bytes that PostgreSQL knows about. They cannot see other users of the
same disk, so each write also asks the file system. The check and the write are not one atomic
step: concurrent writers can all pass the check and then use part of the reserve. The reserve
absorbs that, and a write that still finds the volume full is reported as a capacity error.
"""

import errno
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_FULL_VOLUME_ERRORS = frozenset({errno.ENOSPC, errno.EDQUOT})
# Windows reports a full volume as ERROR_HANDLE_DISK_FULL or ERROR_DISK_FULL.
_FULL_VOLUME_WINDOWS_ERRORS = frozenset({39, 112})


class InsufficientDiskSpaceError(OSError):
    """Raised before a write that would use the reserved free space of a volume."""

    def __init__(self) -> None:
        super().__init__(errno.ENOSPC, "The volume has too little free space.")


@dataclass(frozen=True, slots=True)
class VolumeSpace:
    total_bytes: int
    free_bytes: int


def measure_volume(path: str | Path) -> VolumeSpace:
    """Measure the volume that holds a path, whether or not the path exists yet."""

    candidate = Path(path).expanduser().absolute()
    while True:
        try:
            usage = shutil.disk_usage(candidate)
        except FileNotFoundError:
            if candidate == candidate.parent:
                raise
            candidate = candidate.parent
        else:
            return VolumeSpace(total_bytes=usage.total, free_bytes=usage.free)


def require_free_space(path: str | Path, *, needed_bytes: int, reserve_bytes: int) -> None:
    """Refuse a write that would leave less than the reserve free."""

    if measure_volume(path).free_bytes - needed_bytes < reserve_bytes:
        raise InsufficientDiskSpaceError


def has_free_space(reserves: Iterable[tuple[str | Path, int]]) -> bool:
    """Tell whether every volume is above its reserve. One that cannot be measured is not."""

    try:
        return all(measure_volume(path).free_bytes > reserve for path, reserve in reserves)
    except OSError:
        return False


def is_disk_full_error(error: BaseException) -> bool:
    """Tell whether an error, or anything that caused it, is a full volume."""

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError) and (
            current.errno in _FULL_VOLUME_ERRORS
            or getattr(current, "winerror", None) in _FULL_VOLUME_WINDOWS_ERRORS
        ):
            return True
        current = current.__cause__ or current.__context__
    return False
