import codecs
import re
import zlib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from posixpath import dirname, normpath
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from backend.app.core.config import Settings, get_settings
from backend.app.services.file_signatures import identify_binary_signature
from backend.app.services.text_content import contains_unsupported_text_controls
from backend.app.services.zip_archive_safety import (
    ZipArchivePreflight,
    preflight_zip_archive,
)


class DetectedFileFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    XLSM = "xlsm"
    XLTX = "xltx"
    XLSB = "xlsb"
    TXT = "txt"
    ZIP = "zip"
    PNG = "png"
    JPEG = "jpeg"
    GIF = "gif"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class FileFormatDetection:
    file_format: DetectedFileFormat
    media_type: str | None


class FileDetectionError(Exception):
    """Raised when a file cannot be inspected for format detection."""


_HEADER_BYTES = 1024
_PDF_SIGNATURE = b"%PDF-"
# Without a usable position, the first object of a displaced PDF must start in the first 4 KiB. Its
# opening (number, generation, "obj", and the start of the value) may run into the next kilobyte. It
# needs a limit of its own, because comments of any length may stand between these parts.
_PDF_OBJECT_START_BYTES = 4 * _HEADER_BYTES
_PDF_START_BYTES = _PDF_OBJECT_START_BYTES + _HEADER_BYTES
_PDF_VERSION = re.compile(rb"%PDF-\d\.\d")
_GAP = rb"(?:[\s\0]|%(?!%EOF)[^\r\n]*[\r\n])"  # White space or a comment
_OBJECT = rb"\d{1,10}" + _GAP + rb"+\d{1,5}" + _GAP + rb"+obj"
_PDF_FIRST_OBJECT = re.compile(
    rb"%PDF-\d\.\d[ \t\f\0]*(?:%[^\r\n]*)?[\r\n]"
    + (
        _GAP
        + rb"*(?P<object>"
        + _OBJECT
        + rb")"
        + _GAP
        + rb"*(?:[<\[(/+\-.\d]|(?:true|false|null)\b)"
    )
)
_PDF_END = re.compile(rb"startxref" + _GAP + rb"+(\d+)" + _GAP + rb"+%%EOF")
_PDF_CROSS_REFERENCES = re.compile(rb"[\s\0]*(?:xref" + _GAP + rb"+\d|" + _OBJECT + rb"\b)")
_SIGNATURES: tuple[tuple[bytes, DetectedFileFormat, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", DetectedFileFormat.PNG, "image/png"),
    (b"\xff\xd8\xff", DetectedFileFormat.JPEG, "image/jpeg"),
    (b"GIF87a", DetectedFileFormat.GIF, "image/gif"),
    (b"GIF89a", DetectedFileFormat.GIF, "image/gif"),
)

_DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_DOCX_MAIN_PART_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_XLSX_MAIN_PART_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
_UNSUPPORTED_SPREADSHEET_TYPES = {
    "application/vnd.ms-excel.sheet.macroEnabled.main+xml": (
        DetectedFileFormat.XLSM,
        "application/vnd.ms-excel.sheet.macroEnabled.12",
    ),
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml": (
        DetectedFileFormat.XLTX,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
    ),
    "application/vnd.ms-excel.sheet.binary.macroEnabled.main": (
        DetectedFileFormat.XLSB,
        "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    ),
}
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_DOCUMENT_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_WORKSHEET_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
)


def _looks_like_text(header: bytes) -> bool:
    """Recognize bounded UTF-8 or BOM-marked UTF-16 text without trusting a name."""

    if not header:
        return False
    encoding = (
        "utf-16" if header.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    )
    decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
    try:
        # A shorter header is the whole file, so it must not end inside a character.
        sample = decoder.decode(header, final=len(header) < _HEADER_BYTES)
    except UnicodeDecodeError:
        return False
    return not contains_unsupported_text_controls(sample)


def _is_displaced_pdf(path: Path, header: bytes) -> bool:
    """Accept a PDF behind leading junk, as PDF readers do, but not a PDF inside another file.

    The markers alone prove nothing, because text about PDF files contains them too. The file must
    also end like a PDF, and either an object follows the header closely, or the end gives the
    position of the cross-references. The second proof finds a valid PDF however much space or
    comment precedes its first object. The first one keeps PDFs whose positions are wrong.

    Every read has a fixed size, whatever the size of the file: 4 KiB after the header, 1 KiB at the
    end, and 2 KiB at the position. With the header that is 8 KiB.
    """

    if b"%" not in header or identify_binary_signature(header) is not None:
        return False
    with path.open("rb") as source:
        source.seek(len(header))
        sample = header + source.read(_PDF_START_BYTES - _HEADER_BYTES)
        starts = [match.start() for match in _PDF_VERSION.finditer(sample)]
        starts = [start for start in starts if start < _HEADER_BYTES]
        if not starts:
            return False
        size = source.seek(0, 2)
        source.seek(max(0, size - _HEADER_BYTES))
        ends = _PDF_END.findall(source.read(_HEADER_BYTES))
        if not ends:
            return False
        first_object = _PDF_FIRST_OBJECT.search(sample)
        if (
            first_object is not None
            and first_object.start() < _HEADER_BYTES
            and first_object.start("object") < _PDF_OBJECT_START_BYTES
        ):
            return True
        position = int(ends[-1])
        if position >= size:
            return False
        source.seek(position)
        # Positions normally count from the header, so one read covers every possible header and
        # at least the kilobyte after it.
        target = source.read(2 * _HEADER_BYTES)
    return any(_PDF_CROSS_REFERENCES.match(target, start) for start in (0, *starts))


def _read_bounded_member(archive: ZipFile, name: str, *, max_bytes: int) -> bytes | None:
    try:
        member = archive.getinfo(name)
        # Office packages allow only these two methods. The others can claim much more memory.
        if member.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or member.file_size > max_bytes:
            return None
        with archive.open(member) as source:
            contents = source.read(max_bytes + 1)
    except (BadZipFile, EOFError, KeyError, OSError, RuntimeError, ValueError, zlib.error):
        return None
    return contents if len(contents) <= max_bytes else None


def _content_types_root(
    archive: ZipFile,
    names: frozenset[str],
) -> ElementTree.Element | None:
    if "[Content_Types].xml" not in names:
        return None
    data = _read_bounded_member(archive, "[Content_Types].xml", max_bytes=1024 * 1024)
    if data is None:
        return None
    return _safe_parse_xml(data)


def _safe_parse_xml(data: bytes) -> ElementTree.Element | None:
    normalized = data.upper().replace(b"\x00", b"")
    if b"<!DOCTYPE" in normalized or b"<!ENTITY" in normalized:
        return None
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, LookupError, RecursionError, ValueError):
        # The content chooses its own encoding name, which can be unknown or unusable.
        return None


def _is_docx_package(
    names: frozenset[str],
    content_types: ElementTree.Element | None,
) -> bool:
    if content_types is None or "word/document.xml" not in names:
        return False
    return any(
        element.attrib.get("PartName") == "/word/document.xml"
        and element.attrib.get("ContentType") == _DOCX_MAIN_PART_TYPE
        for element in content_types
    )


def _has_xlsx_main_content_type(content_types: ElementTree.Element | None) -> bool:
    return content_types is not None and any(
        element.attrib.get("ContentType") == _XLSX_MAIN_PART_TYPE for element in content_types
    )


def _within_archive_limits(
    preflight: ZipArchivePreflight,
    *,
    max_input_bytes: int,
    max_entries: int,
    max_expanded_bytes: int,
    max_member_bytes: int,
) -> bool:
    return (
        preflight.input_bytes <= max_input_bytes
        and preflight.entry_count <= max_entries
        and preflight.expanded_bytes <= max_expanded_bytes
        and preflight.largest_member_bytes <= max_member_bytes
    )


def _resolve_package_target(target: str, *, base_part: str | None = None) -> str | None:
    target = unquote(target)
    if not target or "\\" in target or "\x00" in target or "?" in target or "#" in target:
        return None
    target_path = target.lstrip("/") if target.startswith("/") else target
    resolved = normpath(
        f"{dirname(base_part)}/{target_path}"
        if base_part and not target.startswith("/")
        else target_path
    )
    if resolved in {"", ".", ".."} or resolved.startswith("../"):
        return None
    return resolved


def _is_xlsx_package(
    archive: ZipFile,
    names: frozenset[str],
    content_types: ElementTree.Element | None,
) -> bool:
    """Recognize XLSX using already bounded package names and metadata reads."""

    if content_types is None or "_rels/.rels" not in names:
        return False
    workbook_parts = [
        element.attrib.get("PartName", "")
        for element in content_types
        if element.attrib.get("ContentType") == _XLSX_MAIN_PART_TYPE
    ]
    if len(workbook_parts) != 1:
        return False
    workbook_part = _resolve_package_target(workbook_parts[0])
    if workbook_part is None:
        return False
    if workbook_part not in names:
        return False

    root_rels_data = _read_bounded_member(archive, "_rels/.rels", max_bytes=1024 * 1024)
    workbook_data = _read_bounded_member(archive, workbook_part, max_bytes=5 * 1024 * 1024)
    if root_rels_data is None or workbook_data is None:
        return False
    root_rels = _safe_parse_xml(root_rels_data)
    workbook = _safe_parse_xml(workbook_data)
    if root_rels is None or workbook is None:
        return False

    office_document_targets = [
        _resolve_package_target(element.attrib.get("Target", ""))
        for element in root_rels
        if element.tag == f"{{{_PACKAGE_REL_NS}}}Relationship"
        and element.attrib.get("Type") == _OFFICE_DOCUMENT_REL_TYPE
        and element.attrib.get("TargetMode") != "External"
    ]
    if office_document_targets != [workbook_part]:
        return False

    workbook_rels_path = f"{workbook_part.rsplit('/', maxsplit=1)[0]}/_rels/"
    workbook_rels_path += f"{workbook_part.rsplit('/', maxsplit=1)[-1]}.rels"
    if workbook_rels_path not in names:
        return False
    workbook_rels_data = _read_bounded_member(
        archive,
        workbook_rels_path,
        max_bytes=1024 * 1024,
    )
    if workbook_rels_data is None:
        return False
    workbook_rels = _safe_parse_xml(workbook_rels_data)
    if workbook_rels is None:
        return False

    worksheet_ids: set[str | None] = set()
    for relationship in workbook_rels:
        if (
            relationship.tag != f"{{{_PACKAGE_REL_NS}}}Relationship"
            or relationship.attrib.get("Type") != _WORKSHEET_REL_TYPE
            or relationship.attrib.get("TargetMode") == "External"
        ):
            continue
        target = _resolve_package_target(
            relationship.attrib.get("Target", ""),
            base_part=workbook_part,
        )
        if target is not None and target in names:
            worksheet_ids.add(relationship.attrib.get("Id"))

    spreadsheet_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheets = workbook.find(f"{{{spreadsheet_ns}}}sheets")
    if sheets is None:
        return False
    return any(
        element.tag == f"{{{spreadsheet_ns}}}sheet"
        and element.attrib.get(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        )
        in worksheet_ids
        for element in sheets
    )


def _unsupported_spreadsheet_format(
    names: frozenset[str],
    content_types: ElementTree.Element | None,
) -> FileFormatDetection | None:
    if content_types is None:
        return None
    for element in content_types:
        part_name = element.attrib.get("PartName", "")
        if not part_name.startswith("/"):
            continue
        resolved_part = _resolve_package_target(part_name)
        content_type = element.attrib.get("ContentType", "")
        unsupported = _UNSUPPORTED_SPREADSHEET_TYPES.get(content_type)
        if resolved_part in names and unsupported is not None:
            file_format, media_type = unsupported
            return FileFormatDetection(file_format=file_format, media_type=media_type)
    return None


def detect_file_format(
    path: Path,
    *,
    settings: Settings | None = None,
    max_input_bytes: int | None = None,
) -> FileFormatDetection:
    """Detect a file's format using its content rather than its filename."""

    try:
        with path.open("rb") as source:
            header = source.read(_HEADER_BYTES)
    except OSError as exc:
        raise FileDetectionError("Unable to read the file for format detection.") from exc

    if header.startswith(_PDF_SIGNATURE):
        return FileFormatDetection(
            file_format=DetectedFileFormat.PDF,
            media_type="application/pdf",
        )

    if header.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"PK\x01\x02")):
        effective_settings = settings or get_settings()
        try:
            preflight = preflight_zip_archive(
                path,
                max_input_bytes=(
                    max_input_bytes
                    if max_input_bytes is not None
                    else max(
                        effective_settings.processing_docx_max_input_bytes,
                        effective_settings.processing_xlsx_max_input_bytes,
                    )
                ),
                max_entries=max(
                    effective_settings.processing_docx_max_archive_entries,
                    effective_settings.processing_xlsx_max_archive_entries,
                ),
                max_expanded_bytes=max(
                    effective_settings.processing_docx_max_archive_uncompressed_bytes,
                    effective_settings.processing_xlsx_max_archive_uncompressed_bytes,
                ),
                max_member_bytes=max(
                    effective_settings.processing_docx_max_archive_uncompressed_bytes,
                    effective_settings.processing_xlsx_max_archive_member_bytes,
                ),
            )
            with ZipFile(path) as archive:
                content_types = _content_types_root(archive, preflight.names)
                if _is_docx_package(preflight.names, content_types):
                    if not _within_archive_limits(
                        preflight,
                        max_input_bytes=effective_settings.processing_docx_max_input_bytes,
                        max_entries=effective_settings.processing_docx_max_archive_entries,
                        max_expanded_bytes=(
                            effective_settings.processing_docx_max_archive_uncompressed_bytes
                        ),
                        max_member_bytes=(
                            effective_settings.processing_docx_max_archive_uncompressed_bytes
                        ),
                    ):
                        return FileFormatDetection(
                            file_format=DetectedFileFormat.ZIP,
                            media_type="application/zip",
                        )
                    return FileFormatDetection(
                        file_format=DetectedFileFormat.DOCX,
                        media_type=_DOCX_MEDIA_TYPE,
                    )
                unsupported = _unsupported_spreadsheet_format(preflight.names, content_types)
                if unsupported is not None:
                    return unsupported
                if _has_xlsx_main_content_type(content_types) and not _within_archive_limits(
                    preflight,
                    max_input_bytes=(
                        max_input_bytes
                        if max_input_bytes is not None
                        else effective_settings.processing_xlsx_max_input_bytes
                    ),
                    max_entries=effective_settings.processing_xlsx_max_archive_entries,
                    max_expanded_bytes=(
                        effective_settings.processing_xlsx_max_archive_uncompressed_bytes
                    ),
                    max_member_bytes=effective_settings.processing_xlsx_max_archive_member_bytes,
                ):
                    return FileFormatDetection(
                        file_format=DetectedFileFormat.ZIP,
                        media_type="application/zip",
                    )
                if _is_xlsx_package(archive, preflight.names, content_types):
                    return FileFormatDetection(
                        file_format=DetectedFileFormat.XLSX,
                        media_type=_XLSX_MEDIA_TYPE,
                    )
        except (BadZipFile, OSError, KeyError, ValueError, RuntimeError):
            # Damaged, encrypted, or over a limit: still an archive, but no supported document.
            pass
        return FileFormatDetection(
            file_format=DetectedFileFormat.ZIP,
            media_type="application/zip",
        )

    for signature, file_format, media_type in _SIGNATURES:
        if header.startswith(signature):
            return FileFormatDetection(
                file_format=file_format,
                media_type=media_type,
            )

    try:
        displaced_pdf = _is_displaced_pdf(path, header)
    except OSError as exc:
        raise FileDetectionError("Unable to read the file for format detection.") from exc
    if displaced_pdf:
        return FileFormatDetection(
            file_format=DetectedFileFormat.PDF,
            media_type="application/pdf",
        )

    if _looks_like_text(header):
        return FileFormatDetection(
            file_format=DetectedFileFormat.TXT,
            media_type="text/plain",
        )

    return FileFormatDetection(
        file_format=DetectedFileFormat.UNKNOWN,
        media_type=None,
    )
