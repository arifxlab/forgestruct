import stat
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

_EOCD = struct.Struct("<4s4H2LH")
_ZIP64_EOCD = struct.Struct("<4sQ2H2L4Q")
_ZIP64_LOCATOR = struct.Struct("<4sLQL")
_CENTRAL_DIRECTORY_ENTRY = struct.Struct("<4s6H3L5H2L")
_MAX_ZIP_MEMBER_NAME_BYTES = 4096


class ZipArchivePreflightError(ValueError):
    """Raised when ZIP metadata is malformed or cannot be safely inspected."""


class ZipArchiveLimitExceeded(ZipArchivePreflightError):
    """Raised when a configured or fixed ZIP resource bound is exceeded."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class ZipArchiveEncryptedError(ZipArchivePreflightError):
    """Raised when an archive contains encrypted entries."""


class ZipArchiveDuplicateEntryError(ZipArchivePreflightError):
    """Raised when an archive contains duplicate member names."""


@dataclass(frozen=True, slots=True)
class ZipArchivePreflight:
    names: frozenset[str]
    entry_count: int
    expanded_bytes: int
    largest_member_bytes: int
    central_directory_bytes: int
    input_bytes: int


def _read_at(source: BinaryIO, offset: int, length: int) -> bytes:
    source.seek(offset)
    data = source.read(length)
    if len(data) != length:
        raise ZipArchivePreflightError("truncated ZIP structure")
    return data


def _zip64_sizes(
    extra: bytes,
    *,
    uncompressed_size: int,
    compressed_size: int,
    local_header_offset: int,
    disk_number: int,
) -> tuple[int, int, int]:
    cursor = 0
    zip64_data: bytes | None = None
    while cursor < len(extra):
        if cursor + 4 > len(extra):
            raise ZipArchivePreflightError("malformed ZIP extra field")
        field_id, field_size = struct.unpack_from("<HH", extra, cursor)
        cursor += 4
        field_end = cursor + field_size
        if field_end > len(extra):
            raise ZipArchivePreflightError("malformed ZIP extra field")
        if field_id == 0x0001:
            zip64_data = extra[cursor:field_end]
        cursor = field_end

    if any(
        value == sentinel
        for value, sentinel in (
            (uncompressed_size, 0xFFFFFFFF),
            (compressed_size, 0xFFFFFFFF),
            (local_header_offset, 0xFFFFFFFF),
            (disk_number, 0xFFFF),
        )
    ):
        if zip64_data is None:
            raise ZipArchivePreflightError("missing ZIP64 extra field")
        cursor = 0
        values: list[int] = []
        for value, sentinel, width, format_string in (
            (uncompressed_size, 0xFFFFFFFF, 8, "<Q"),
            (compressed_size, 0xFFFFFFFF, 8, "<Q"),
            (local_header_offset, 0xFFFFFFFF, 8, "<Q"),
            (disk_number, 0xFFFF, 4, "<L"),
        ):
            if value == sentinel:
                if cursor + width > len(zip64_data):
                    raise ZipArchivePreflightError("truncated ZIP64 extra field")
                values.append(struct.unpack_from(format_string, zip64_data, cursor)[0])
                cursor += width
            else:
                values.append(value)
        uncompressed_size, compressed_size, local_header_offset, disk_number = values

    if disk_number != 0:
        raise ZipArchivePreflightError("multi-disk ZIP entries are unsupported")
    return uncompressed_size, compressed_size, local_header_offset


def preflight_zip_archive(
    path: Path,
    *,
    max_input_bytes: int,
    max_entries: int,
    max_expanded_bytes: int,
    max_member_bytes: int,
    deadline_monotonic: float | None = None,
) -> ZipArchivePreflight:
    """Bound ZIP metadata and declared expansion before constructing ``ZipFile``."""

    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        raise ZipArchiveLimitExceeded("time")

    try:
        file_stat = path.lstat()
    except OSError as exc:
        raise ZipArchivePreflightError("ZIP source cannot be inspected") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise ZipArchivePreflightError("ZIP source is not a regular file")
    file_size = file_stat.st_size
    if file_size > max_input_bytes:
        raise ZipArchiveLimitExceeded("input")
    if file_size < _EOCD.size:
        raise ZipArchivePreflightError("ZIP end record is missing")

    tail_size = min(file_size, _EOCD.size + 65535)
    try:
        with path.open("rb") as source:
            source.seek(file_size - tail_size)
            tail = source.read(tail_size)
            if len(tail) != tail_size:
                raise ZipArchivePreflightError("ZIP end record is truncated")

            signature = b"PK\x05\x06"
            search_end = len(tail)
            eocd: tuple[int, tuple[object, ...]] | None = None
            while True:
                position = tail.rfind(signature, 0, search_end)
                if position < 0:
                    break
                if position + _EOCD.size <= len(tail):
                    values = _EOCD.unpack_from(tail, position)
                    if position + _EOCD.size + values[-1] == len(tail):
                        eocd = (file_size - tail_size + position, values)
                        break
                search_end = position
            if eocd is None:
                raise ZipArchivePreflightError("ZIP end record is malformed")

            eocd_offset, eocd_values = eocd
            (
                _,
                disk_number,
                central_disk,
                entries_on_disk,
                entries_total,
                cd_size32,
                cd_offset32,
                _,
            ) = eocd_values
            if disk_number != 0 or central_disk != 0 or entries_on_disk != entries_total:
                raise ZipArchivePreflightError("multi-disk ZIP archives are unsupported")

            locator_offset = eocd_offset - _ZIP64_LOCATOR.size
            locator_data = (
                _read_at(source, locator_offset, _ZIP64_LOCATOR.size)
                if locator_offset >= 0
                else b""
            )
            has_zip64_locator = bool(locator_data.startswith(b"PK\x06\x07"))
            needs_zip64 = (
                entries_on_disk == 0xFFFF
                or entries_total == 0xFFFF
                or cd_size32 == 0xFFFFFFFF
                or cd_offset32 == 0xFFFFFFFF
            )

            if has_zip64_locator:
                _, zip64_disk, zip64_offset, disk_count = _ZIP64_LOCATOR.unpack(locator_data)
                if zip64_disk != 0 or disk_count != 1 or zip64_offset >= locator_offset:
                    raise ZipArchivePreflightError("ZIP64 locator is malformed")
                zip64_header = _read_at(source, zip64_offset, _ZIP64_EOCD.size)
                (
                    zip64_signature,
                    record_size,
                    _version_made,
                    _version_needed,
                    zip64_disk_number,
                    zip64_central_disk,
                    zip64_entries_on_disk,
                    zip64_entries_total,
                    cd_size,
                    cd_offset,
                ) = _ZIP64_EOCD.unpack(zip64_header)
                if (
                    zip64_signature != b"PK\x06\x06"
                    or record_size < 44
                    or zip64_offset + 12 + record_size != locator_offset
                    or zip64_disk_number != 0
                    or zip64_central_disk != 0
                    or zip64_entries_on_disk != zip64_entries_total
                ):
                    raise ZipArchivePreflightError("ZIP64 end record is malformed")
                if entries_on_disk != 0xFFFF and entries_on_disk != zip64_entries_on_disk:
                    raise ZipArchivePreflightError("ZIP64 entry count is inconsistent")
                if entries_total != 0xFFFF and entries_total != zip64_entries_total:
                    raise ZipArchivePreflightError("ZIP64 entry count is inconsistent")
                if cd_size32 != 0xFFFFFFFF and cd_size32 != cd_size:
                    raise ZipArchivePreflightError("ZIP64 directory size is inconsistent")
                if cd_offset32 != 0xFFFFFFFF and cd_offset32 != cd_offset:
                    raise ZipArchivePreflightError("ZIP64 directory offset is inconsistent")
                entry_count = zip64_entries_total
                central_directory_size = cd_size
                central_directory_offset = cd_offset
                central_directory_end = zip64_offset
            else:
                if needs_zip64:
                    raise ZipArchivePreflightError("ZIP64 locator is missing")
                entry_count = entries_total
                central_directory_size = cd_size32
                central_directory_offset = cd_offset32
                central_directory_end = eocd_offset

            if entry_count > max_entries:
                raise ZipArchiveLimitExceeded("entries")
            central_directory_limit = min(max_input_bytes, max_entries * 4096)
            if central_directory_size > central_directory_limit:
                raise ZipArchiveLimitExceeded("central_directory")
            central_directory_start = central_directory_end - central_directory_size
            prefix_bytes = central_directory_start - central_directory_offset
            if central_directory_start < 0 or prefix_bytes < 0 or central_directory_end > file_size:
                raise ZipArchivePreflightError("ZIP directory offsets are invalid")

            cursor = central_directory_start
            names: set[str] = set()
            expanded_bytes = 0
            largest_member_bytes = 0
            parsed_entries = 0
            while cursor < central_directory_end:
                if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                    raise ZipArchiveLimitExceeded("time")
                if cursor + _CENTRAL_DIRECTORY_ENTRY.size > central_directory_end:
                    raise ZipArchivePreflightError("ZIP central directory is truncated")
                fixed = _CENTRAL_DIRECTORY_ENTRY.unpack(
                    _read_at(source, cursor, _CENTRAL_DIRECTORY_ENTRY.size)
                )
                (
                    entry_signature,
                    _version_made,
                    _version_needed,
                    flags,
                    _compression,
                    _modified_time,
                    _modified_date,
                    _crc,
                    compressed_size32,
                    uncompressed_size32,
                    name_size,
                    extra_size,
                    comment_size,
                    disk_start,
                    _internal_attributes,
                    _external_attributes,
                    local_header_offset,
                ) = fixed
                if entry_signature != b"PK\x01\x02":
                    raise ZipArchivePreflightError("ZIP central directory entry is malformed")
                if name_size > _MAX_ZIP_MEMBER_NAME_BYTES:
                    raise ZipArchiveLimitExceeded("member_name")
                variable_end = (
                    cursor + _CENTRAL_DIRECTORY_ENTRY.size + name_size + extra_size + comment_size
                )
                if variable_end > central_directory_end:
                    raise ZipArchivePreflightError("ZIP central directory entry is truncated")
                name_start = cursor + _CENTRAL_DIRECTORY_ENTRY.size
                name_bytes = _read_at(source, name_start, name_size)
                if b"\x00" in name_bytes:
                    raise ZipArchivePreflightError("ZIP member name is invalid")
                try:
                    name = name_bytes.decode("utf-8" if flags & 0x800 else "cp437")
                except UnicodeDecodeError as exc:
                    raise ZipArchivePreflightError("ZIP member name is invalid") from exc
                extra = _read_at(source, name_start + name_size, extra_size)
                if flags & (0x1 | 0x40):
                    raise ZipArchiveEncryptedError("encrypted ZIP entries are unsupported")
                uncompressed_size, _compressed_size, _local_offset = _zip64_sizes(
                    extra,
                    uncompressed_size=uncompressed_size32,
                    compressed_size=compressed_size32,
                    local_header_offset=local_header_offset,
                    disk_number=disk_start,
                )
                if uncompressed_size > max_member_bytes:
                    raise ZipArchiveLimitExceeded("member")
                largest_member_bytes = max(largest_member_bytes, uncompressed_size)
                expanded_bytes += uncompressed_size
                if expanded_bytes > max_expanded_bytes:
                    raise ZipArchiveLimitExceeded("expanded")
                if name in names:
                    raise ZipArchiveDuplicateEntryError("duplicate ZIP member")
                names.add(name)
                parsed_entries += 1
                if parsed_entries > max_entries:
                    raise ZipArchiveLimitExceeded("entries")
                cursor = variable_end

            if cursor != central_directory_end or parsed_entries != entry_count:
                raise ZipArchivePreflightError("ZIP entry count or directory size is inconsistent")

    except ZipArchivePreflightError:
        raise
    except (OSError, struct.error) as exc:
        raise ZipArchivePreflightError("ZIP archive cannot be inspected") from exc

    return ZipArchivePreflight(
        names=frozenset(names),
        entry_count=parsed_entries,
        expanded_bytes=expanded_bytes,
        largest_member_bytes=largest_member_bytes,
        central_directory_bytes=central_directory_size,
        input_bytes=file_size,
    )
