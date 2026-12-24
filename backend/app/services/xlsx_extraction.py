import asyncio
import json
import os
import posixpath
import re
import signal
import stat
import sys
import tempfile
import threading
import zlib
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, fields
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook  # type: ignore[import-untyped]
from openpyxl.formula.translate import Translator, TranslatorError  # type: ignore[import-untyped]
from openpyxl.styles.numbers import (  # type: ignore[import-untyped]
    BUILTIN_FORMATS,
    is_date_format,
)
from openpyxl.utils.cell import get_column_letter, range_boundaries  # type: ignore[import-untyped]
from openpyxl.utils.datetime import (  # type: ignore[import-untyped]
    MAC_EPOCH,
    WINDOWS_EPOCH,
    from_excel,
)

from backend.app.core.config import Settings, get_settings
from backend.app.services.parser_process import (
    ParserProcessCancelled,
    ParserProcessError,
    ParserProcessTimeout,
    build_parser_command,
    read_parser_result,
    run_parser_process,
    write_parser_result,
)
from backend.app.services.parser_sandbox import (
    ParserSandboxError,
    apply_office_parser_sandbox,
    prevent_parent_process_inspection,
)
from backend.app.services.zip_archive_safety import (
    ZipArchiveDuplicateEntryError,
    ZipArchiveEncryptedError,
    ZipArchiveLimitExceeded,
    ZipArchivePreflightError,
    preflight_zip_archive,
)

_PARSER_MAX_CONCURRENT = 2
_PARSER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_PARSER_MAX_CONCURRENT,
    thread_name_prefix="forgestruct-xlsx-parser",
)
_PARSER_ADMISSION = threading.BoundedSemaphore(_PARSER_MAX_CONCURRENT)
_PARSER_STATE_LOCK = threading.Lock()
_PARSER_ACTIVE: dict[Future[Any], threading.Event] = {}
_PARSER_ACCEPTING = True
_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_OFFICE_DOCUMENT_REL = f"{_REL_NS}/officeDocument"
_WORKSHEET_REL = f"{_REL_NS}/worksheet"
_SHARED_STRINGS_REL = f"{_REL_NS}/sharedStrings"
_STYLES_REL = f"{_REL_NS}/styles"
_CORE_PROPERTIES_REL = (
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
)
_XLSX_MAIN_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
)
_WORKSHEET_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
)
_SHARED_STRINGS_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
)
_STYLES_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
_CORE_PROPERTIES_CONTENT_TYPE = "application/vnd.openxmlformats-package.core-properties+xml"
_DC_NS = "http://purl.org/dc/elements/1.1/"
_DCTERMS_NS = "http://purl.org/dc/terms/"
_MAX_CONTENT_TYPES_BYTES = 1024 * 1024
_MAX_RELATIONSHIPS_BYTES = 1024 * 1024
_MAX_METADATA_XML_BYTES = 5 * 1024 * 1024
_MAX_STYLES_XML_BYTES = 8 * 1024 * 1024
_CELL_COORDINATE = re.compile(r"([A-Za-z]{1,3})([1-9][0-9]*)\Z")
_NUMERIC_VALUE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?\Z")


class XlsxExtractionError(Exception):
    """Base exception for XLSX extraction failures."""


class UnsupportedXlsxError(XlsxExtractionError):
    """Raised when input is not a supported XLSX workbook package."""


class InvalidXlsxError(XlsxExtractionError):
    """Raised when an XLSX package is malformed or cannot be parsed."""


class XlsxResourceLimitError(XlsxExtractionError):
    """Raised when an XLSX processing limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class XlsxParserOverloadedError(XlsxExtractionError):
    """Raised when all bounded XLSX parser slots are in use."""


class XlsxParserAdmissionClosedError(XlsxExtractionError):
    """Raised when XLSX parser admission is closed for worker shutdown."""


class XlsxProcessingInfrastructureError(XlsxExtractionError):
    """Raised when isolated XLSX parsing cannot start, finish, or clean up safely."""


@dataclass(frozen=True, slots=True)
class XlsxCell:
    row_index: int
    column_index: int
    coordinate: str
    value_type: str
    value: str | bool | None
    formula: str | None
    cached_value_type: str | None
    cached_value: str | bool | None


@dataclass(frozen=True, slots=True)
class XlsxWorksheet:
    ordinal: int
    name: str
    visibility: str
    min_row: int | None
    max_row: int | None
    min_column: int | None
    max_column: int | None
    cells: tuple[XlsxCell, ...]


@dataclass(frozen=True, slots=True)
class XlsxWorkbookMetadata:
    title: str | None
    creator: str | None
    created: str | None
    modified: str | None
    date_system: str


@dataclass(frozen=True, slots=True)
class XlsxExtractionResult:
    metadata: XlsxWorkbookMetadata
    worksheets: tuple[XlsxWorksheet, ...]


@dataclass(frozen=True, slots=True)
class _XlsxParserSettings:
    processing_xlsx_max_input_bytes: int
    processing_xlsx_max_archive_entries: int
    processing_xlsx_max_archive_uncompressed_bytes: int
    processing_xlsx_max_archive_member_bytes: int
    processing_xlsx_max_worksheets: int
    processing_xlsx_max_shared_strings_bytes: int
    processing_xlsx_max_defined_names: int
    processing_xlsx_max_xml_depth: int
    processing_xlsx_max_styles: int
    processing_xlsx_max_shared_strings: int
    processing_xlsx_max_cells: int
    processing_xlsx_max_output_bytes: int
    processing_xlsx_max_row: int
    processing_xlsx_max_column: int
    processing_xlsx_max_cell_content_bytes: int


@dataclass(frozen=True, slots=True)
class _WorksheetPart:
    ordinal: int
    name: str
    visibility: str
    part_name: str


@dataclass(frozen=True, slots=True)
class _XlsxPackage:
    workbook_part: str
    worksheets: tuple[_WorksheetPart, ...]
    shared_strings_part: str | None
    styles_part: str | None
    core_properties_part: str | None


class XlsxInputDirectory:
    """Temporary XLSX input whose cleanup transfers to an admitted parser thread."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory(prefix="forgestruct-xlsx-input-")
        self.path = Path(self._directory.name)
        self._lock = threading.Lock()
        self._owner = "caller"

    def transfer_to_parser(self) -> None:
        with self._lock:
            if self._owner != "caller":
                raise RuntimeError("XLSX input directory ownership has already transferred.")
            self._owner = "parser"

    def cleanup_if_caller_owned(self) -> None:
        with self._lock:
            if self._owner != "caller":
                return
            self._owner = "cleaned"
        self._directory.cleanup()

    def cleanup_after_parser(self) -> None:
        with self._lock:
            if self._owner != "parser":
                return
            self._owner = "cleaned"
        self._directory.cleanup()


def _validate_member_name(name: str) -> None:
    if not name or "\\" in name or "\x00" in name or name.startswith("/"):
        raise InvalidXlsxError("The XLSX package contains an unsafe part path.")
    decoded = unquote(name)
    if decoded.startswith("/") or "\\" in decoded or "\x00" in decoded:
        raise InvalidXlsxError("The XLSX package contains an unsafe part path.")
    segments = decoded.rstrip("/").split("/")
    if any(segment in {"", ".", ".."} or ":" in segment for segment in segments):
        raise InvalidXlsxError("The XLSX package contains an unsafe part path.")


def _resolve_relationship_target(source_part: str | None, target: str) -> str:
    decoded = unquote(target)
    if (
        not decoded
        or "\\" in decoded
        or "\x00" in decoded
        or "?" in decoded
        or "#" in decoded
        or ":" in decoded
    ):
        raise InvalidXlsxError("The XLSX package contains an unsafe relationship target.")
    if decoded.startswith("/"):
        normalized = posixpath.normpath(decoded.lstrip("/"))
    else:
        base = posixpath.dirname(source_part) if source_part else ""
        normalized = posixpath.normpath(posixpath.join(base, decoded))
    if not normalized or normalized == ".." or normalized.startswith("../"):
        raise InvalidXlsxError("The XLSX package contains an unsafe relationship target.")
    return normalized


def _source_part_for_relationships(relationships_part: str) -> str | None:
    directory, name = posixpath.split(relationships_part)
    if posixpath.basename(directory) != "_rels" or not name.endswith(".rels"):
        raise InvalidXlsxError("The XLSX package contains an invalid relationships part path.")
    source_directory = posixpath.dirname(posixpath.dirname(relationships_part))
    if not source_directory:
        return None
    return posixpath.join(source_directory, name.removesuffix(".rels"))


def _parse_xml(data: bytes, *, max_depth: int, part_name: str) -> ElementTree.Element:
    upper_data = data.upper().replace(b"\x00", b"")
    if b"<!DOCTYPE" in upper_data or b"<!ENTITY" in upper_data:
        raise InvalidXlsxError(f"XLSX XML part '{part_name}' contains a forbidden declaration.")
    depth = 0
    root: ElementTree.Element | None = None
    try:
        for event, element in ElementTree.iterparse(
            BytesIO(data),
            events=("start", "end"),
        ):
            if event == "start":
                depth += 1
                if depth > max_depth:
                    raise XlsxResourceLimitError(
                        "XLSX_XML_DEPTH_LIMIT_EXCEEDED",
                        "XLSX package XML exceeds the configured nesting limit.",
                    )
                if root is None:
                    root = element
            else:
                depth -= 1
    except ElementTree.ParseError as exc:
        raise InvalidXlsxError("The XLSX package contains malformed XML.") from exc
    if root is None:
        raise InvalidXlsxError("The XLSX package contains an empty XML part.")
    return root


def _read_part(
    archive: ZipFile,
    part_name: str,
    *,
    max_bytes: int,
) -> bytes:
    try:
        info = archive.getinfo(part_name)
        if info.file_size > max_bytes:
            raise XlsxResourceLimitError(
                "XLSX_XML_PART_LIMIT_EXCEEDED",
                "An XLSX package XML part exceeds its configured inspection limit.",
            )
        with archive.open(info) as source:
            data = source.read(max_bytes + 1)
    except (BadZipFile, KeyError, OSError, RuntimeError) as exc:
        raise InvalidXlsxError("An XLSX package part could not be read.") from exc
    if len(data) > max_bytes:
        raise XlsxResourceLimitError(
            "XLSX_XML_PART_LIMIT_EXCEEDED",
            "An XLSX package XML part exceeds its configured inspection limit.",
        )
    return data


def _validate_relationship_parts(
    archive: ZipFile,
    names: set[str],
    *,
    max_xml_depth: int,
) -> dict[str | None, dict[str, tuple[str, str]]]:
    relationships: dict[str | None, dict[str, tuple[str, str]]] = {}
    for relationship_part in sorted(name for name in names if name.endswith(".rels")):
        source_part = _source_part_for_relationships(relationship_part)
        root = _parse_xml(
            _read_part(archive, relationship_part, max_bytes=_MAX_RELATIONSHIPS_BYTES),
            max_depth=max_xml_depth,
            part_name=relationship_part,
        )
        if root.tag != f"{{{_PACKAGE_REL_NS}}}Relationships":
            raise InvalidXlsxError("The XLSX package contains malformed relationships.")
        mapping: dict[str, tuple[str, str]] = {}
        for relationship in root:
            if relationship.tag != f"{{{_PACKAGE_REL_NS}}}Relationship":
                continue
            relationship_id = relationship.attrib.get("Id", "")
            target = relationship.attrib.get("Target", "")
            relationship_type = relationship.attrib.get("Type", "")
            target_mode = relationship.attrib.get("TargetMode")
            if not relationship_id or relationship_id in mapping:
                raise InvalidXlsxError("The XLSX package contains duplicate relationship IDs.")
            if target_mode is not None:
                if target_mode.casefold() == "external":
                    raise UnsupportedXlsxError("External XLSX relationships are not supported.")
                if target_mode.casefold() != "internal":
                    raise InvalidXlsxError(
                        "The XLSX package contains an invalid relationship mode."
                    )
            resolved = _resolve_relationship_target(source_part, target)
            if resolved not in names:
                raise InvalidXlsxError("An XLSX relationship points to a missing package part.")
            mapping[relationship_id] = (relationship_type, resolved)
        relationships[source_part] = mapping
    return relationships


def _validate_archive(
    path: Path,
    *,
    max_input_bytes: int,
    max_archive_entries: int,
    max_archive_uncompressed_bytes: int,
    max_archive_member_bytes: int,
    max_worksheets: int,
    max_shared_strings_bytes: int,
    max_defined_names: int,
    max_xml_depth: int,
) -> _XlsxPackage:
    try:
        file_stat = path.lstat()
    except OSError as exc:
        raise InvalidXlsxError("The XLSX source cannot be inspected.") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise InvalidXlsxError("The XLSX source must be a regular file.")
    if file_stat.st_size > max_input_bytes:
        raise XlsxResourceLimitError(
            "XLSX_INPUT_LIMIT_EXCEEDED",
            "XLSX input exceeds the configured size limit.",
        )
    try:
        with path.open("rb") as source:
            signature = source.read(4)
    except OSError as exc:
        raise InvalidXlsxError("The XLSX source cannot be inspected.") from exc
    if not signature.startswith(b"PK"):
        raise UnsupportedXlsxError("The file is not a ZIP-based XLSX package.")

    try:
        preflight = preflight_zip_archive(
            path,
            max_input_bytes=max_input_bytes,
            max_entries=max_archive_entries,
            max_expanded_bytes=max_archive_uncompressed_bytes,
            max_member_bytes=max_archive_member_bytes,
        )
    except ZipArchiveLimitExceeded as exc:
        limit_codes = {
            "input": ("XLSX_INPUT_LIMIT_EXCEEDED", "XLSX input exceeds the configured size limit."),
            "entries": (
                "XLSX_ARCHIVE_ENTRY_LIMIT_EXCEEDED",
                "XLSX archive contains too many entries.",
            ),
            "central_directory": (
                "XLSX_ARCHIVE_DIRECTORY_LIMIT_EXCEEDED",
                "XLSX archive metadata exceeds the configured bounds.",
            ),
            "expanded": (
                "XLSX_ARCHIVE_SIZE_LIMIT_EXCEEDED",
                "XLSX archive expands beyond the configured size limit.",
            ),
            "member": (
                "XLSX_ARCHIVE_MEMBER_LIMIT_EXCEEDED",
                "An XLSX archive member exceeds the configured size limit.",
            ),
            "member_name": (
                "XLSX_ARCHIVE_DIRECTORY_LIMIT_EXCEEDED",
                "XLSX archive metadata exceeds the configured bounds.",
            ),
        }
        error_code, message = limit_codes.get(
            exc.limit,
            ("XLSX_ARCHIVE_DIRECTORY_LIMIT_EXCEEDED", "XLSX archive metadata exceeds its bounds."),
        )
        raise XlsxResourceLimitError(error_code, message) from exc
    except ZipArchiveEncryptedError as exc:
        raise UnsupportedXlsxError("Encrypted XLSX package entries are not supported.") from exc
    except ZipArchiveDuplicateEntryError as exc:
        raise InvalidXlsxError("The XLSX archive contains duplicate package entries.") from exc
    except ZipArchivePreflightError as exc:
        raise InvalidXlsxError("The XLSX archive is malformed or unreadable.") from exc

    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) != preflight.entry_count:
                raise InvalidXlsxError("The XLSX archive entry count is inconsistent.")
            if len({entry.filename for entry in entries}) != len(entries):
                raise InvalidXlsxError("The XLSX archive contains duplicate package entries.")

            declared_size = 0
            for entry in entries:
                _validate_member_name(entry.filename)
                if entry.flag_bits & 0x1:
                    raise UnsupportedXlsxError("Encrypted XLSX package entries are not supported.")
                if entry.file_size > max_archive_member_bytes:
                    raise XlsxResourceLimitError(
                        "XLSX_ARCHIVE_MEMBER_LIMIT_EXCEEDED",
                        "An XLSX archive member exceeds the configured size limit.",
                    )
                declared_size += entry.file_size
            if declared_size > max_archive_uncompressed_bytes:
                raise XlsxResourceLimitError(
                    "XLSX_ARCHIVE_SIZE_LIMIT_EXCEEDED",
                    "XLSX archive expands beyond the configured size limit.",
                )

            actual_size = 0
            for entry in entries:
                inspect_xml = entry.filename.casefold().endswith((".xml", ".rels"))
                xml_tail = b""
                member_actual_size = 0
                with archive.open(entry) as source:
                    while chunk := source.read(1024 * 1024):
                        actual_size += len(chunk)
                        member_actual_size += len(chunk)
                        if member_actual_size > max_archive_member_bytes:
                            raise XlsxResourceLimitError(
                                "XLSX_ARCHIVE_MEMBER_LIMIT_EXCEEDED",
                                "An XLSX archive member exceeds the configured size limit.",
                            )
                        if actual_size > max_archive_uncompressed_bytes:
                            raise XlsxResourceLimitError(
                                "XLSX_ARCHIVE_SIZE_LIMIT_EXCEEDED",
                                "XLSX archive expands beyond the configured size limit.",
                            )
                        if inspect_xml:
                            candidate = (xml_tail + chunk).upper()
                            normalized_candidate = candidate.replace(b"\x00", b"")
                            if (
                                b"<!DOCTYPE" in normalized_candidate
                                or b"<!ENTITY" in normalized_candidate
                            ):
                                raise InvalidXlsxError(
                                    "The XLSX package contains a forbidden XML declaration."
                                )
                            xml_tail = candidate[-16:]
            if actual_size != declared_size:
                raise InvalidXlsxError("The XLSX archive has inconsistent expanded-size metadata.")

            names = {entry.filename for entry in entries if not entry.is_dir()}
            if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
                raise UnsupportedXlsxError("The package is not an XLSX workbook.")
            content_types_root = _parse_xml(
                _read_part(archive, "[Content_Types].xml", max_bytes=_MAX_CONTENT_TYPES_BYTES),
                max_depth=max_xml_depth,
                part_name="[Content_Types].xml",
            )
            if content_types_root.tag != f"{{{_CONTENT_TYPES_NS}}}Types":
                raise InvalidXlsxError("The XLSX package content-types part is malformed.")

            overrides: dict[str, str] = {}
            for override in content_types_root:
                if override.tag != f"{{{_CONTENT_TYPES_NS}}}Override":
                    continue
                part_name = override.attrib.get("PartName", "")
                if not part_name.startswith("/") or part_name in overrides:
                    raise InvalidXlsxError("The XLSX package has invalid content-type overrides.")
                _validate_member_name(part_name.lstrip("/"))
                overrides[part_name] = override.attrib.get("ContentType", "")

            workbook_parts = [
                part_name.lstrip("/")
                for part_name, content_type in overrides.items()
                if content_type == _XLSX_MAIN_CONTENT_TYPE
            ]
            if len(workbook_parts) != 1:
                raise UnsupportedXlsxError("The package is not a supported XLSX workbook.")
            workbook_part = workbook_parts[0]
            if workbook_part not in names:
                raise InvalidXlsxError("The XLSX workbook part is missing.")

            relationships = _validate_relationship_parts(
                archive,
                names,
                max_xml_depth=max_xml_depth,
            )
            root_relationships = relationships.get(None, {})
            office_document_parts = [
                target
                for relationship_type, target in root_relationships.values()
                if relationship_type == _OFFICE_DOCUMENT_REL
            ]
            if office_document_parts != [workbook_part]:
                raise InvalidXlsxError("The XLSX root relationship does not identify its workbook.")

            workbook_root = _parse_xml(
                _read_part(archive, workbook_part, max_bytes=_MAX_METADATA_XML_BYTES),
                max_depth=max_xml_depth,
                part_name=workbook_part,
            )
            if workbook_root.tag != f"{{{_MAIN_NS}}}workbook":
                raise InvalidXlsxError("The XLSX workbook part is malformed.")
            workbook_relationships = relationships.get(workbook_part, {})
            sheet_nodes = workbook_root.findall(f"{{{_MAIN_NS}}}sheets/{{{_MAIN_NS}}}sheet")
            if len(sheet_nodes) > max_worksheets:
                raise XlsxResourceLimitError(
                    "XLSX_WORKSHEET_LIMIT_EXCEEDED",
                    "XLSX workbook contains too many worksheets.",
                )
            if not sheet_nodes:
                raise InvalidXlsxError("The XLSX workbook does not contain any worksheets.")
            defined_name_count = len(
                workbook_root.findall(f"{{{_MAIN_NS}}}definedNames/{{{_MAIN_NS}}}definedName")
            )
            if defined_name_count > max_defined_names:
                raise XlsxResourceLimitError(
                    "XLSX_DEFINED_NAME_LIMIT_EXCEEDED",
                    "XLSX workbook contains too many defined names.",
                )

            worksheets: list[_WorksheetPart] = []
            seen_sheet_names: set[str] = set()
            seen_worksheet_parts: set[str] = set()
            seen_sheet_relationship_ids: set[str] = set()
            for ordinal, sheet in enumerate(sheet_nodes):
                name = sheet.attrib.get("name", "")
                relationship_id = sheet.attrib.get(f"{{{_REL_NS}}}id", "")
                state = sheet.attrib.get("state", "visible")
                relationship = workbook_relationships.get(relationship_id)
                if (
                    not name
                    or len(name) > 31
                    or name in seen_sheet_names
                    or relationship_id in seen_sheet_relationship_ids
                    or state not in {"visible", "hidden", "veryHidden"}
                    or relationship is None
                    or relationship[0] != _WORKSHEET_REL
                ):
                    raise InvalidXlsxError("The XLSX workbook contains an invalid worksheet entry.")
                part_name = relationship[1]
                if overrides.get(f"/{part_name}") != _WORKSHEET_CONTENT_TYPE:
                    raise InvalidXlsxError("An XLSX worksheet has an invalid content type.")
                if part_name in seen_worksheet_parts:
                    raise InvalidXlsxError(
                        "The XLSX workbook references a worksheet part more than once."
                    )
                seen_sheet_names.add(name)
                seen_worksheet_parts.add(part_name)
                seen_sheet_relationship_ids.add(relationship_id)
                worksheets.append(_WorksheetPart(ordinal, name, state, part_name))

            optional_parts: dict[str, str | None] = {
                _SHARED_STRINGS_REL: None,
                _STYLES_REL: None,
                _CORE_PROPERTIES_REL: None,
            }
            for relationship_type, target in root_relationships.values():
                if relationship_type == _CORE_PROPERTIES_REL:
                    optional_parts[_CORE_PROPERTIES_REL] = target
            for relationship_type, target in workbook_relationships.values():
                if relationship_type in {_SHARED_STRINGS_REL, _STYLES_REL}:
                    if optional_parts[relationship_type] is not None:
                        raise InvalidXlsxError(
                            "The XLSX workbook has duplicate metadata relationships."
                        )
                    optional_parts[relationship_type] = target

            shared_strings_part = optional_parts[_SHARED_STRINGS_REL]
            styles_part = optional_parts[_STYLES_REL]
            core_properties_part = optional_parts[_CORE_PROPERTIES_REL]
            if (
                shared_strings_part is not None
                and overrides.get(f"/{shared_strings_part}") != _SHARED_STRINGS_CONTENT_TYPE
            ):
                raise InvalidXlsxError("The XLSX shared-strings part has an invalid content type.")
            if styles_part is not None and overrides.get(f"/{styles_part}") != _STYLES_CONTENT_TYPE:
                raise InvalidXlsxError("The XLSX styles part has an invalid content type.")
            if (
                core_properties_part is not None
                and overrides.get(f"/{core_properties_part}") != _CORE_PROPERTIES_CONTENT_TYPE
            ):
                raise InvalidXlsxError("The XLSX core-properties part has an invalid content type.")
            if (
                shared_strings_part is not None
                and archive.getinfo(shared_strings_part).file_size > max_shared_strings_bytes
            ):
                raise XlsxResourceLimitError(
                    "XLSX_SHARED_STRINGS_LIMIT_EXCEEDED",
                    "XLSX shared strings exceed the configured size limit.",
                )

            return _XlsxPackage(
                workbook_part=workbook_part,
                worksheets=tuple(worksheets),
                shared_strings_part=shared_strings_part,
                styles_part=styles_part,
                core_properties_part=core_properties_part,
            )
    except (BadZipFile, OSError, KeyError, RuntimeError, zlib.error, EOFError) as exc:
        raise InvalidXlsxError("The XLSX archive is malformed or unreadable.") from exc


def _text_from_rich_string(element: ElementTree.Element) -> str:
    return "".join(node.text or "" for node in element.iter(f"{{{_MAIN_NS}}}t"))


def _load_shared_strings(
    archive: ZipFile,
    part_name: str | None,
    *,
    max_bytes: int,
    max_strings: int,
    max_xml_depth: int,
) -> list[str]:
    if part_name is None:
        return []
    strings: list[str] = []
    output_bytes = 0
    depth = 0
    root: ElementTree.Element | None = None
    try:
        with archive.open(part_name) as source:
            for event, element in ElementTree.iterparse(source, events=("start", "end")):
                if event == "start":
                    depth += 1
                    if depth > max_xml_depth:
                        raise XlsxResourceLimitError(
                            "XLSX_XML_DEPTH_LIMIT_EXCEEDED",
                            "XLSX package XML exceeds the configured nesting limit.",
                        )
                    if root is None:
                        root = element
                    if depth == 1 and element.tag != f"{{{_MAIN_NS}}}sst":
                        raise InvalidXlsxError("The XLSX shared-strings part is malformed.")
                    continue
                depth -= 1
                if element.tag == f"{{{_MAIN_NS}}}si":
                    if len(strings) >= max_strings:
                        raise XlsxResourceLimitError(
                            "XLSX_SHARED_STRINGS_LIMIT_EXCEEDED",
                            "XLSX shared strings contain too many entries.",
                        )
                    value = _text_from_rich_string(element)
                    output_bytes += len(value.encode("utf-8"))
                    if output_bytes > max_bytes:
                        raise XlsxResourceLimitError(
                            "XLSX_SHARED_STRINGS_LIMIT_EXCEEDED",
                            "XLSX shared strings exceed the configured size limit.",
                        )
                    strings.append(value)
                    element.clear()
                    if root is not None:
                        root.clear()
                elif depth == 1:
                    element.clear()
    except XlsxExtractionError:
        raise
    except (BadZipFile, ElementTree.ParseError, OSError, RuntimeError) as exc:
        raise InvalidXlsxError("The XLSX shared-strings part is malformed.") from exc
    if root is None:
        raise InvalidXlsxError("The XLSX shared-strings part is empty.")
    return strings


def _load_date_styles(
    archive: ZipFile,
    part_name: str | None,
    *,
    max_styles: int,
    max_xml_depth: int,
) -> dict[int, str | None]:
    if part_name is None:
        return {0: None}
    data = _read_part(archive, part_name, max_bytes=_MAX_STYLES_XML_BYTES)
    root = _parse_xml(data, max_depth=max_xml_depth, part_name=part_name)
    if root.tag != f"{{{_MAIN_NS}}}styleSheet":
        raise InvalidXlsxError("The XLSX styles part is malformed.")

    style_collections = (
        "numFmts",
        "fonts",
        "fills",
        "borders",
        "cellStyleXfs",
        "cellXfs",
        "cellStyles",
        "dxfs",
        "tableStyles",
    )
    for collection_name in style_collections:
        collection = root.find(f"{{{_MAIN_NS}}}{collection_name}")
        if collection is not None and len(collection) > max_styles:
            raise XlsxResourceLimitError(
                "XLSX_STYLE_LIMIT_EXCEEDED",
                "XLSX workbook contains too many styles or style records.",
            )

    colors = root.find(f"{{{_MAIN_NS}}}colors")
    if colors is not None:
        for collection_name in ("indexedColors", "mruColors"):
            collection = colors.find(f"{{{_MAIN_NS}}}{collection_name}")
            if collection is not None and len(collection) > max_styles:
                raise XlsxResourceLimitError(
                    "XLSX_STYLE_LIMIT_EXCEEDED",
                    "XLSX workbook contains too many styles or color style records.",
                )

    custom_formats: dict[int, str] = {}
    number_formats = root.find(f"{{{_MAIN_NS}}}numFmts")
    if number_formats is not None:
        for number_format in number_formats:
            try:
                format_id = int(number_format.attrib["numFmtId"])
            except (KeyError, ValueError) as exc:
                raise InvalidXlsxError("The XLSX styles part contains an invalid format.") from exc
            custom_formats[format_id] = number_format.attrib.get("formatCode", "")
            if len(custom_formats) > max_styles:
                raise XlsxResourceLimitError(
                    "XLSX_STYLE_LIMIT_EXCEEDED",
                    "XLSX workbook contains too many styles or custom number formats.",
                )

    cell_formats = root.find(f"{{{_MAIN_NS}}}cellXfs")
    if cell_formats is None:
        raise InvalidXlsxError("The XLSX styles part does not contain cell formats.")
    styles: dict[int, str | None] = {}
    for style_id, cell_format in enumerate(cell_formats):
        try:
            number_format_id = int(cell_format.attrib.get("numFmtId", "0"))
        except ValueError as exc:
            raise InvalidXlsxError("The XLSX styles part contains an invalid format.") from exc
        format_code = custom_formats.get(
            number_format_id, BUILTIN_FORMATS.get(number_format_id, "")
        )
        styles[style_id] = format_code if is_date_format(format_code) else None
    return styles


def _read_core_properties(
    archive: ZipFile,
    part_name: str | None,
    *,
    max_xml_depth: int,
) -> tuple[str | None, str | None, str | None, str | None]:
    if part_name is None:
        return None, None, None, None
    root = _parse_xml(
        _read_part(archive, part_name, max_bytes=_MAX_METADATA_XML_BYTES),
        max_depth=max_xml_depth,
        part_name=part_name,
    )
    if (
        root.tag
        != "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}coreProperties"
    ):
        raise InvalidXlsxError("The XLSX core-properties part is malformed.")
    return (
        root.findtext(f"{{{_DC_NS}}}title"),
        root.findtext(f"{{{_DC_NS}}}creator"),
        root.findtext(f"{{{_DCTERMS_NS}}}created"),
        root.findtext(f"{{{_DCTERMS_NS}}}modified"),
    )


def _format_has_time_component(format_code: str) -> bool:
    format_without_literals = re.sub(r'"[^"]*"|\\.|_.|\*.', "", format_code)
    format_without_brackets = re.sub(r"\[[^]]*]", "", format_without_literals)
    return re.search(r"[hHsS]", format_without_brackets) is not None


def _excel_value(
    raw_value: str,
    cell_type: str,
    *,
    shared_strings: list[str],
    date_format: str | None,
    epoch: datetime,
) -> tuple[str, str | bool] | None:
    if cell_type == "s":
        try:
            shared_index = int(raw_value)
            if shared_index < 0:
                raise ValueError
            return "string", shared_strings[shared_index]
        except (ValueError, IndexError) as exc:
            raise InvalidXlsxError("An XLSX cell references an invalid shared string.") from exc
    if cell_type in {"str", "inlineStr"}:
        return "string", raw_value
    if cell_type == "b":
        if raw_value not in {"0", "1"}:
            raise InvalidXlsxError("An XLSX cell contains an invalid boolean value.")
        return "boolean", raw_value == "1"
    if cell_type == "e":
        return "error", raw_value
    if cell_type == "d":
        if "T" not in raw_value and " " not in raw_value:
            try:
                parsed_date = date.fromisoformat(raw_value)
            except ValueError as exc:
                raise InvalidXlsxError("An XLSX cell contains an invalid ISO date.") from exc
            return "date", parsed_date.isoformat()
        try:
            parsed_datetime = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise InvalidXlsxError("An XLSX cell contains an invalid ISO datetime.") from exc
        return "datetime", parsed_datetime.isoformat()

    if _NUMERIC_VALUE.fullmatch(raw_value) is None:
        raise InvalidXlsxError("An XLSX cell contains an invalid numeric value.")
    try:
        number = Decimal(raw_value)
    except InvalidOperation as exc:
        raise InvalidXlsxError("An XLSX cell contains an invalid numeric value.") from exc
    if not number.is_finite():
        raise InvalidXlsxError("An XLSX cell contains a non-finite numeric value.")
    if date_format is not None:
        try:
            parsed_value = from_excel(float(number), epoch=epoch)
        except (OverflowError, ValueError) as exc:
            raise InvalidXlsxError("An XLSX cell contains an invalid date serial.") from exc
        if isinstance(parsed_value, time):
            return "time", parsed_value.isoformat()
        if isinstance(parsed_value, datetime):
            value_type = (
                "date"
                if parsed_value.time() == time.min and not _format_has_time_component(date_format)
                else "datetime"
            )
            value = (
                parsed_value.date().isoformat()
                if value_type == "date"
                else parsed_value.isoformat()
            )
            return value_type, value
        return "date", parsed_value.isoformat()
    return "number", str(number)


def _validate_extracted_value_size(
    value: str | bool,
    *,
    max_cell_content_bytes: int,
) -> None:
    if isinstance(value, str) and len(value.encode("utf-8")) > max_cell_content_bytes:
        raise XlsxResourceLimitError(
            "XLSX_CELL_CONTENT_LIMIT_EXCEEDED",
            "An XLSX cell value exceeds the configured content limit.",
        )


def _parse_coordinate(
    coordinate: str,
    *,
    max_row: int,
    max_column: int,
) -> tuple[int, int]:
    match = _CELL_COORDINATE.fullmatch(coordinate)
    if match is None:
        raise InvalidXlsxError("An XLSX worksheet contains an invalid cell coordinate.")
    column_letters, row_text = match.groups()
    if len(row_text) > len(str(max_row)):
        raise XlsxResourceLimitError(
            "XLSX_COORDINATE_LIMIT_EXCEEDED",
            "An XLSX cell coordinate exceeds configured worksheet bounds.",
        )
    row_index = int(row_text)
    column_index = 0
    for character in column_letters.upper():
        column_index = column_index * 26 + ord(character) - ord("A") + 1
    if row_index > max_row or column_index > max_column:
        raise XlsxResourceLimitError(
            "XLSX_COORDINATE_LIMIT_EXCEEDED",
            "An XLSX cell coordinate exceeds configured worksheet bounds.",
        )
    return row_index, column_index


def _read_worksheet_cells(
    archive: ZipFile,
    worksheet: _WorksheetPart,
    *,
    shared_strings: list[str],
    date_styles: dict[int, str | None],
    epoch: datetime,
    max_cells: int,
    max_row: int,
    max_column: int,
    max_cell_content_bytes: int,
    max_xml_depth: int,
    output_bytes: list[int],
    max_output_bytes: int,
) -> tuple[tuple[XlsxCell, ...], tuple[int | None, int | None, int | None, int | None], int]:
    cells: list[XlsxCell] = []
    min_row: int | None = None
    max_seen_row: int | None = None
    min_column: int | None = None
    max_seen_column: int | None = None
    physical_cell_count = 0
    seen_coordinates: set[str] = set()
    shared_formula_masters: dict[
        str,
        tuple[str, str, tuple[int, int, int, int]],
    ] = {}
    shared_formula_followers: list[tuple[int, str, str]] = []
    depth = 0
    root: ElementTree.Element | None = None
    try:
        with archive.open(worksheet.part_name) as source:
            for event, element in ElementTree.iterparse(source, events=("start", "end")):
                if event == "start":
                    depth += 1
                    if depth > max_xml_depth:
                        raise XlsxResourceLimitError(
                            "XLSX_XML_DEPTH_LIMIT_EXCEEDED",
                            "XLSX worksheet XML exceeds the configured nesting limit.",
                        )
                    if root is None:
                        root = element
                        if root.tag != f"{{{_MAIN_NS}}}worksheet":
                            raise InvalidXlsxError(
                                "An XLSX worksheet part has an invalid root element."
                            )
                    continue

                if element.tag == f"{{{_MAIN_NS}}}c":
                    physical_cell_count += 1
                    if physical_cell_count > max_cells:
                        raise XlsxResourceLimitError(
                            "XLSX_CELL_LIMIT_EXCEEDED",
                            "XLSX worksheet contains more physical cells than configured.",
                        )
                    coordinate = element.attrib.get("r", "")
                    if coordinate in seen_coordinates:
                        raise InvalidXlsxError(
                            "An XLSX worksheet contains a duplicate cell coordinate."
                        )
                    seen_coordinates.add(coordinate)
                    row_index, column_index = _parse_coordinate(
                        coordinate,
                        max_row=max_row,
                        max_column=max_column,
                    )
                    min_row = row_index if min_row is None else min(min_row, row_index)
                    max_seen_row = (
                        row_index if max_seen_row is None else max(max_seen_row, row_index)
                    )
                    min_column = (
                        column_index if min_column is None else min(min_column, column_index)
                    )
                    max_seen_column = (
                        column_index
                        if max_seen_column is None
                        else max(max_seen_column, column_index)
                    )

                    formula_node = element.find(f"{{{_MAIN_NS}}}f")
                    value_node = element.find(f"{{{_MAIN_NS}}}v")
                    inline_node = element.find(f"{{{_MAIN_NS}}}is")
                    cell_type = element.attrib.get("t", "n")
                    if cell_type not in {"s", "str", "inlineStr", "b", "e", "d", "n"}:
                        raise InvalidXlsxError("An XLSX cell uses an unsupported value type.")
                    formula: str | None = None
                    shared_formula_id: str | None = None
                    has_formula = formula_node is not None
                    if formula_node is not None:
                        formula_text = formula_node.text or ""
                        if len(formula_text.encode("utf-8")) > max_cell_content_bytes:
                            raise XlsxResourceLimitError(
                                "XLSX_CELL_CONTENT_LIMIT_EXCEEDED",
                                "An XLSX formula exceeds the configured content limit.",
                            )
                        if formula_node.attrib.get("t") == "shared":
                            shared_formula_id = formula_node.attrib.get("si")
                            if not shared_formula_id:
                                raise InvalidXlsxError(
                                    "A shared XLSX formula has no group identifier."
                                )
                            if formula_text:
                                reference = formula_node.attrib.get("ref")
                                try:
                                    formula_bounds = range_boundaries(reference or "")
                                except ValueError as exc:
                                    raise InvalidXlsxError(
                                        "A shared XLSX formula has an invalid range."
                                    ) from exc
                                if any(bound is None for bound in formula_bounds):
                                    raise InvalidXlsxError(
                                        "A shared XLSX formula has an invalid range."
                                    )
                                bounds = (
                                    int(formula_bounds[0]),
                                    int(formula_bounds[1]),
                                    int(formula_bounds[2]),
                                    int(formula_bounds[3]),
                                )
                                (
                                    min_formula_column,
                                    min_formula_row,
                                    max_formula_column,
                                    max_formula_row,
                                ) = bounds
                                canonical_coordinate = (
                                    f"{get_column_letter(column_index)}{row_index}"
                                )
                                if not (
                                    min_formula_column <= column_index <= max_formula_column
                                    and min_formula_row <= row_index <= max_formula_row
                                ):
                                    raise InvalidXlsxError(
                                        "A shared XLSX formula master is outside its range."
                                    )
                                if shared_formula_id in shared_formula_masters:
                                    raise InvalidXlsxError(
                                        "A shared XLSX formula group has multiple masters."
                                    )
                                formula = f"={formula_text}"
                                shared_formula_masters[shared_formula_id] = (
                                    canonical_coordinate,
                                    formula,
                                    bounds,
                                )
                            elif "ref" in formula_node.attrib:
                                raise InvalidXlsxError(
                                    "A shared XLSX formula master has no formula text."
                                )
                        else:
                            formula = f"={formula_text}" if formula_text else None

                    raw_value: str | None = value_node.text if value_node is not None else None
                    value_present = value_node is not None and raw_value is not None
                    if (
                        has_formula
                        and cell_type == "str"
                        and value_node is not None
                        and raw_value is None
                    ):
                        raw_value = ""
                        value_present = True
                    if cell_type == "inlineStr" and inline_node is not None:
                        raw_value = _text_from_rich_string(inline_node)
                        value_present = True

                    if (
                        raw_value is not None
                        and len(raw_value.encode("utf-8")) > max_cell_content_bytes
                    ):
                        raise XlsxResourceLimitError(
                            "XLSX_CELL_CONTENT_LIMIT_EXCEEDED",
                            "An XLSX cell value exceeds the configured content limit.",
                        )

                    if has_formula:
                        cached: tuple[str, str | bool] | None = None
                        if value_present and raw_value is not None:
                            try:
                                style_id = int(element.attrib.get("s", "0"))
                            except ValueError as exc:
                                raise InvalidXlsxError(
                                    "An XLSX cell has an invalid style index."
                                ) from exc
                            if style_id not in date_styles:
                                raise InvalidXlsxError("An XLSX cell references a missing style.")
                            cached = _excel_value(
                                raw_value,
                                cell_type,
                                shared_strings=shared_strings,
                                date_format=date_styles.get(style_id),
                                epoch=epoch,
                            )
                            if cached is not None:
                                _validate_extracted_value_size(
                                    cached[1],
                                    max_cell_content_bytes=max_cell_content_bytes,
                                )
                        cell = XlsxCell(
                            row_index=row_index,
                            column_index=column_index,
                            coordinate=f"{get_column_letter(column_index)}{row_index}",
                            value_type="formula",
                            value=None,
                            formula=formula,
                            cached_value_type=cached[0] if cached is not None else None,
                            cached_value=cached[1] if cached is not None else None,
                        )
                    elif value_present and raw_value is not None:
                        try:
                            style_id = int(element.attrib.get("s", "0"))
                        except ValueError as exc:
                            raise InvalidXlsxError(
                                "An XLSX cell has an invalid style index."
                            ) from exc
                        if style_id not in date_styles:
                            raise InvalidXlsxError("An XLSX cell references a missing style.")
                        parsed = _excel_value(
                            raw_value,
                            cell_type,
                            shared_strings=shared_strings,
                            date_format=date_styles.get(style_id),
                            epoch=epoch,
                        )
                        if parsed is not None and not (parsed[0] == "string" and parsed[1] == ""):
                            _validate_extracted_value_size(
                                parsed[1],
                                max_cell_content_bytes=max_cell_content_bytes,
                            )
                            cell = XlsxCell(
                                row_index=row_index,
                                column_index=column_index,
                                coordinate=f"{get_column_letter(column_index)}{row_index}",
                                value_type=parsed[0],
                                value=parsed[1],
                                formula=None,
                                cached_value_type=None,
                                cached_value=None,
                            )
                        else:
                            cell = None
                    else:
                        cell = None

                    if cell is not None:
                        cell_index = len(cells)
                        cells.append(cell)
                        if shared_formula_id is not None and formula is None:
                            shared_formula_followers.append(
                                (
                                    cell_index,
                                    shared_formula_id,
                                    cell.coordinate,
                                )
                            )
                        output_bytes[0] += len(
                            json.dumps(
                                {
                                    "coordinate": cell.coordinate,
                                    "type": cell.value_type,
                                    "value": cell.value,
                                    "formula": cell.formula,
                                    "cached_type": cell.cached_value_type,
                                    "cached_value": cell.cached_value,
                                },
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ).encode("utf-8")
                        )
                        if output_bytes[0] > max_output_bytes:
                            raise XlsxResourceLimitError(
                                "XLSX_OUTPUT_LIMIT_EXCEEDED",
                                "XLSX extracted output exceeds the configured size limit.",
                            )
                    element.clear()
                elif element.tag == f"{{{_MAIN_NS}}}row":
                    element.clear()
                    if root is not None:
                        root.clear()
                depth -= 1
    except XlsxExtractionError:
        raise
    except (BadZipFile, ElementTree.ParseError, OSError, RuntimeError, zlib.error) as exc:
        raise InvalidXlsxError("An XLSX worksheet is malformed or unreadable.") from exc

    for cell_index, formula_id, coordinate in shared_formula_followers:
        master = shared_formula_masters.get(formula_id)
        if master is None:
            raise InvalidXlsxError("A shared XLSX formula has no master formula.")
        master_coordinate, master_formula, bounds = master
        min_formula_column, min_formula_row, max_formula_column, max_formula_row = bounds
        follower = cells[cell_index]
        if not (
            min_formula_column <= follower.column_index <= max_formula_column
            and min_formula_row <= follower.row_index <= max_formula_row
        ):
            raise InvalidXlsxError("A shared XLSX formula follower is outside its master range.")
        try:
            translated_formula = Translator(
                master_formula,
                origin=master_coordinate,
            ).translate_formula(coordinate)
        except (TranslatorError, ValueError, TypeError) as exc:
            raise UnsupportedXlsxError(
                "A shared XLSX formula cannot be safely reconstructed."
            ) from exc
        if len(translated_formula.encode("utf-8")) > max_cell_content_bytes:
            raise XlsxResourceLimitError(
                "XLSX_CELL_CONTENT_LIMIT_EXCEEDED",
                "A translated XLSX formula exceeds the configured content limit.",
            )
        cells[cell_index] = XlsxCell(
            row_index=follower.row_index,
            column_index=follower.column_index,
            coordinate=follower.coordinate,
            value_type=follower.value_type,
            value=follower.value,
            formula=translated_formula,
            cached_value_type=follower.cached_value_type,
            cached_value=follower.cached_value,
        )

    return (
        tuple(cells),
        (min_row, max_seen_row, min_column, max_seen_column),
        physical_cell_count,
    )


def _extract_xlsx_sync(
    path: Path,
    *,
    settings: _XlsxParserSettings,
) -> XlsxExtractionResult:
    package = _validate_archive(
        path,
        max_input_bytes=settings.processing_xlsx_max_input_bytes,
        max_archive_entries=settings.processing_xlsx_max_archive_entries,
        max_archive_uncompressed_bytes=settings.processing_xlsx_max_archive_uncompressed_bytes,
        max_archive_member_bytes=settings.processing_xlsx_max_archive_member_bytes,
        max_worksheets=settings.processing_xlsx_max_worksheets,
        max_shared_strings_bytes=settings.processing_xlsx_max_shared_strings_bytes,
        max_defined_names=settings.processing_xlsx_max_defined_names,
        max_xml_depth=settings.processing_xlsx_max_xml_depth,
    )

    with ZipFile(path) as archive:
        shared_strings = _load_shared_strings(
            archive,
            package.shared_strings_part,
            max_bytes=settings.processing_xlsx_max_shared_strings_bytes,
            max_strings=settings.processing_xlsx_max_shared_strings,
            max_xml_depth=settings.processing_xlsx_max_xml_depth,
        )
        date_styles = _load_date_styles(
            archive,
            package.styles_part,
            max_styles=settings.processing_xlsx_max_styles,
            max_xml_depth=settings.processing_xlsx_max_xml_depth,
        )
        title, creator, created, modified = _read_core_properties(
            archive,
            package.core_properties_part,
            max_xml_depth=settings.processing_xlsx_max_xml_depth,
        )

    workbook: Any | None = None
    try:
        try:
            workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        except Exception as exc:
            raise InvalidXlsxError("The XLSX workbook metadata could not be parsed.") from exc

        if [sheet.title for sheet in workbook.worksheets] != [
            worksheet.name for worksheet in package.worksheets
        ]:
            raise InvalidXlsxError("The XLSX workbook worksheet relationships are inconsistent.")

        metadata = XlsxWorkbookMetadata(
            title=title,
            creator=creator,
            created=created,
            modified=modified,
            date_system="1904" if workbook.epoch == MAC_EPOCH else "1900",
        )
        output_bytes = [
            sum(
                len((value or "").encode("utf-8"))
                for value in (
                    metadata.title,
                    metadata.creator,
                    metadata.created,
                    metadata.modified,
                )
            )
        ]
        if output_bytes[0] > settings.processing_xlsx_max_output_bytes:
            raise XlsxResourceLimitError(
                "XLSX_OUTPUT_LIMIT_EXCEEDED",
                "XLSX extracted output exceeds the configured size limit.",
            )

        worksheets: list[XlsxWorksheet] = []
        total_physical_cells = 0
        with ZipFile(path) as archive:
            epoch = MAC_EPOCH if metadata.date_system == "1904" else WINDOWS_EPOCH

            for package_worksheet, workbook_worksheet in zip(
                package.worksheets,
                workbook.worksheets,
                strict=True,
            ):
                cells, bounds, physical_count = _read_worksheet_cells(
                    archive,
                    package_worksheet,
                    shared_strings=shared_strings,
                    date_styles=date_styles,
                    epoch=epoch,
                    max_cells=settings.processing_xlsx_max_cells - total_physical_cells,
                    max_row=settings.processing_xlsx_max_row,
                    max_column=settings.processing_xlsx_max_column,
                    max_cell_content_bytes=settings.processing_xlsx_max_cell_content_bytes,
                    max_xml_depth=settings.processing_xlsx_max_xml_depth,
                    output_bytes=output_bytes,
                    max_output_bytes=settings.processing_xlsx_max_output_bytes,
                )
                total_physical_cells += physical_count
                if total_physical_cells > settings.processing_xlsx_max_cells:
                    raise XlsxResourceLimitError(
                        "XLSX_CELL_LIMIT_EXCEEDED",
                        "XLSX workbook contains more physical cells than configured.",
                    )
                output_bytes[0] += len(package_worksheet.name.encode("utf-8")) + len(
                    package_worksheet.visibility.encode("utf-8")
                )
                if output_bytes[0] > settings.processing_xlsx_max_output_bytes:
                    raise XlsxResourceLimitError(
                        "XLSX_OUTPUT_LIMIT_EXCEEDED",
                        "XLSX extracted output exceeds the configured size limit.",
                    )
                if workbook_worksheet.sheet_state != package_worksheet.visibility:
                    raise InvalidXlsxError(
                        "The XLSX worksheet visibility metadata is inconsistent."
                    )
                worksheets.append(
                    XlsxWorksheet(
                        ordinal=package_worksheet.ordinal,
                        name=package_worksheet.name,
                        visibility=package_worksheet.visibility,
                        min_row=bounds[0],
                        max_row=bounds[1],
                        min_column=bounds[2],
                        max_column=bounds[3],
                        cells=cells,
                    )
                )

        return XlsxExtractionResult(metadata=metadata, worksheets=tuple(worksheets))
    finally:
        if workbook is not None:
            workbook.close()


def _xlsx_result_from_payload(
    result: Any,
    *,
    settings: _XlsxParserSettings,
) -> XlsxExtractionResult:
    if not isinstance(result, dict) or set(result) != {"metadata", "worksheets"}:
        raise ValueError("Invalid XLSX result fields.")
    raw_metadata = result["metadata"]
    metadata_fields = set(XlsxWorkbookMetadata.__dataclass_fields__)
    if not isinstance(raw_metadata, dict) or set(raw_metadata) != metadata_fields:
        raise ValueError("Invalid XLSX metadata.")
    if any(
        value is not None and not isinstance(value, str)
        for name, value in raw_metadata.items()
        if name != "date_system"
    ) or raw_metadata["date_system"] not in {"1900", "1904"}:
        raise ValueError("Invalid XLSX metadata values.")
    metadata = XlsxWorkbookMetadata(**raw_metadata)

    raw_worksheets = result["worksheets"]
    if (
        not isinstance(raw_worksheets, list)
        or len(raw_worksheets) > settings.processing_xlsx_max_worksheets
    ):
        raise ValueError("Invalid XLSX worksheet list.")
    worksheets: list[XlsxWorksheet] = []
    total_cells = 0
    worksheet_fields = set(XlsxWorksheet.__dataclass_fields__)
    cell_fields = set(XlsxCell.__dataclass_fields__)
    for ordinal, worksheet in enumerate(raw_worksheets):
        if not isinstance(worksheet, dict) or set(worksheet) != worksheet_fields:
            raise ValueError("Invalid XLSX worksheet.")
        if (
            type(worksheet["ordinal"]) is not int
            or worksheet["ordinal"] != ordinal
            or not isinstance(worksheet["name"], str)
            or worksheet["visibility"] not in {"visible", "hidden", "veryHidden"}
        ):
            raise ValueError("Invalid XLSX worksheet values.")
        for bound in ("min_row", "max_row", "min_column", "max_column"):
            value = worksheet[bound]
            if value is not None and type(value) is not int:
                raise ValueError("Invalid XLSX worksheet bounds.")
        for minimum, maximum, configured_maximum in (
            (worksheet["min_row"], worksheet["max_row"], settings.processing_xlsx_max_row),
            (
                worksheet["min_column"],
                worksheet["max_column"],
                settings.processing_xlsx_max_column,
            ),
        ):
            if (minimum is None) != (maximum is None):
                raise ValueError("Invalid XLSX worksheet bounds.")
            if minimum is not None and (
                minimum < 1 or maximum is None or maximum < minimum or maximum > configured_maximum
            ):
                raise ValueError("XLSX worksheet bounds exceed their configured limits.")
        raw_cells = worksheet["cells"]
        if not isinstance(raw_cells, list):
            raise ValueError("Invalid XLSX worksheet cells.")
        total_cells += len(raw_cells)
        if total_cells > settings.processing_xlsx_max_cells:
            raise ValueError("XLSX result exceeds its cell limit.")
        cells: list[XlsxCell] = []
        for cell in raw_cells:
            if not isinstance(cell, dict) or set(cell) != cell_fields:
                raise ValueError("Invalid XLSX cell.")
            if (
                type(cell["row_index"]) is not int
                or type(cell["column_index"]) is not int
                or not 1 <= cell["row_index"] <= settings.processing_xlsx_max_row
                or not 1 <= cell["column_index"] <= settings.processing_xlsx_max_column
                or not isinstance(cell["coordinate"], str)
                or cell["coordinate"]
                != f"{get_column_letter(cell['column_index'])}{cell['row_index']}"
                or not isinstance(cell["value_type"], str)
                or (cell["formula"] is not None and not isinstance(cell["formula"], str))
                or (
                    cell["cached_value_type"] is not None
                    and not isinstance(cell["cached_value_type"], str)
                )
            ):
                raise ValueError("Invalid XLSX cell values.")
            for value_name in ("value", "cached_value"):
                value = cell[value_name]
                if value is not None and not isinstance(value, (str, bool)):
                    raise ValueError("Invalid XLSX cell content.")
            cells.append(XlsxCell(**cell))
        worksheets.append(
            XlsxWorksheet(
                ordinal=worksheet["ordinal"],
                name=worksheet["name"],
                visibility=worksheet["visibility"],
                min_row=worksheet["min_row"],
                max_row=worksheet["max_row"],
                min_column=worksheet["min_column"],
                max_column=worksheet["max_column"],
                cells=tuple(cells),
            )
        )
    return XlsxExtractionResult(metadata=metadata, worksheets=tuple(worksheets))


def _xlsx_result_file_limit(settings: Settings) -> int:
    return int(
        settings.processing_xlsx_max_output_bytes * 6
        + settings.processing_xlsx_max_cells * 192
        + settings.processing_xlsx_max_worksheets * 256
        + 65536
    )


def start_xlsx_parser_executions() -> None:
    """Reopen parser admission after a clean service restart."""

    global _PARSER_ACCEPTING
    with _PARSER_STATE_LOCK:
        if not _PARSER_ACCEPTING and _PARSER_ACTIVE:
            raise RuntimeError("XLSX parser children remain active after shutdown.")
        _PARSER_ACCEPTING = True


def _run_xlsx_process(
    path: Path,
    *,
    settings: Settings,
    cancellation: threading.Event,
) -> XlsxExtractionResult:
    try:
        source_stat = path.lstat()
    except OSError as error:
        raise InvalidXlsxError("The XLSX source cannot be inspected.") from error
    if not stat.S_ISREG(source_stat.st_mode):
        raise InvalidXlsxError("The XLSX source must be a regular file.")

    result_path = path.parent / "parser-result.json"
    try:
        result_path.touch(mode=0o600, exist_ok=False)
    except OSError:
        raise XlsxProcessingInfrastructureError(
            "The isolated XLSX result file could not be prepared."
        ) from None

    parser_settings = _XlsxParserSettings(
        **{field.name: getattr(settings, field.name) for field in fields(_XlsxParserSettings)}
    )
    limits = {
        field.name: getattr(parser_settings, field.name) for field in fields(_XlsxParserSettings)
    }
    result_file_limit = _xlsx_result_file_limit(settings)
    required = settings.app_env in {"staging", "production"}
    if sys.platform.startswith("linux"):
        try:
            prevent_parent_process_inspection()
        except ParserSandboxError:
            raise XlsxProcessingInfrastructureError(
                "The service process could not be isolated from the XLSX parser."
            ) from None

    command = build_parser_command(
        "backend.app.services.xlsx_extraction",
        "_xlsx_process_cli",
        [
            str(path),
            str(result_path),
            json.dumps(limits, separators=(",", ":")),
            "1" if required else "0",
            str(settings.processing_xlsx_max_memory_bytes),
            str(settings.processing_xlsx_cpu_limit_seconds),
            str(result_file_limit),
        ],
    )
    try:
        exit_code = run_parser_process(
            command,
            timeout_seconds=settings.processing_xlsx_timeout_seconds,
            cancellation=cancellation,
        )
    except ParserProcessTimeout as error:
        raise XlsxResourceLimitError(
            "XLSX_PROCESSING_TIMEOUT",
            "XLSX parsing exceeded the configured time limit.",
        ) from error
    except ParserProcessCancelled as error:
        raise XlsxProcessingInfrastructureError(
            "The XLSX parser was stopped during worker shutdown."
        ) from error
    except ParserProcessError as error:
        raise XlsxProcessingInfrastructureError(
            "The isolated XLSX processor could not start or finish safely."
        ) from error

    if exit_code == -getattr(signal, "SIGXCPU", -1):
        raise XlsxResourceLimitError(
            "XLSX_CPU_LIMIT_EXCEEDED",
            "XLSX parsing exceeded the configured CPU time limit.",
        )
    if exit_code == -getattr(signal, "SIGXFSZ", -1):
        raise XlsxResourceLimitError(
            "XLSX_RESULT_LIMIT_EXCEEDED",
            "XLSX parser result exceeded its file-size limit.",
        )
    if exit_code == -getattr(signal, "SIGKILL", -1):
        raise XlsxResourceLimitError(
            "XLSX_MEMORY_LIMIT_EXCEEDED",
            "XLSX parsing exceeded its operating-system memory limit.",
        )

    try:
        payload = read_parser_result(result_path, max_bytes=result_file_limit)
        status = payload.get("status")
        if status == "resource_limit":
            error_code = payload.get("error_code")
            message = payload.get("message")
            if (
                not isinstance(error_code, str)
                or not re.fullmatch(r"[A-Z0-9_]{1,80}", error_code)
                or not isinstance(message, str)
                or len(message) > 512
            ):
                raise ValueError("Invalid XLSX resource-limit code.")
            raise XlsxResourceLimitError(error_code, message)
        if status == "unsupported":
            message = payload.get("message")
            if not isinstance(message, str) or len(message) > 512:
                raise ValueError("Invalid XLSX unsupported-result message.")
            raise UnsupportedXlsxError(message)
        if status == "invalid":
            message = payload.get("message")
            if not isinstance(message, str) or len(message) > 512:
                raise ValueError("Invalid XLSX error message.")
            raise InvalidXlsxError(message)
        if status == "sandbox_failed":
            raise XlsxProcessingInfrastructureError(
                "The required XLSX parser sandbox could not be established."
            )
        if status != "complete" or exit_code != 0:
            raise XlsxProcessingInfrastructureError(
                "The isolated XLSX processor failed to return a valid result."
            )
        return _xlsx_result_from_payload(payload.get("result"), settings=parser_settings)
    except (OSError, ValueError, TypeError, KeyError, ParserProcessError):
        raise XlsxProcessingInfrastructureError(
            "The isolated XLSX processor returned an invalid result."
        ) from None
    finally:
        with suppress(OSError):
            result_path.unlink()


def _xlsx_process_cli() -> None:
    arguments = sys.argv[1:]
    if len(arguments) != 7:
        return
    source_path, result_path, limits_json, required, memory_bytes, cpu_seconds, result_limit = (
        arguments
    )
    result_file = Path(result_path)
    try:
        limits = json.loads(limits_json)
        if not isinstance(limits, dict):
            raise ValueError("Invalid parser limits.")
        parser_settings = _XlsxParserSettings(**limits)
        if sys.platform.startswith("linux"):
            apply_office_parser_sandbox(
                Path(source_path),
                result_file,
                memory_bytes=int(memory_bytes),
                cpu_seconds=int(cpu_seconds),
                output_bytes=int(result_limit),
            )
        elif required == "1":
            raise ParserSandboxError("The configured environment requires Linux isolation.")
        result = _extract_xlsx_sync(Path(source_path), settings=parser_settings)
        write_parser_result(result_file, {"status": "complete", "result": result})
    except XlsxResourceLimitError as error:
        write_parser_result(
            result_file,
            {
                "status": "resource_limit",
                "error_code": error.error_code,
                "message": str(error)[:512],
            },
        )
    except UnsupportedXlsxError as error:
        write_parser_result(
            result_file,
            {"status": "unsupported", "message": str(error)[:512]},
        )
    except InvalidXlsxError as error:
        write_parser_result(result_file, {"status": "invalid", "message": str(error)[:512]})
    except MemoryError:
        write_parser_result(
            result_file,
            {"status": "resource_limit", "error_code": "XLSX_MEMORY_LIMIT_EXCEEDED"},
        )
    except ParserSandboxError:
        write_parser_result(result_file, {"status": "sandbox_failed"})
    except OSError as error:
        if error.errno == getattr(os, "EFBIG", 27):
            write_parser_result(
                result_file,
                {"status": "resource_limit", "error_code": "XLSX_RESULT_LIMIT_EXCEEDED"},
            )
        else:
            write_parser_result(result_file, {"status": "failed"})
    except Exception:
        write_parser_result(result_file, {"status": "failed"})


def _bridge_parser_future(
    future: Future[XlsxExtractionResult],
) -> asyncio.Future[XlsxExtractionResult]:
    loop = asyncio.get_running_loop()
    wrapped_future: asyncio.Future[XlsxExtractionResult] = loop.create_future()

    def consume_result(completed: asyncio.Future[XlsxExtractionResult]) -> None:
        if not completed.cancelled():
            completed.exception()

    def transfer_result(completed: Future[XlsxExtractionResult]) -> None:
        def deliver_result() -> None:
            if wrapped_future.done():
                return
            try:
                result = completed.result()
            except BaseException as exc:
                wrapped_future.set_exception(exc)
            else:
                wrapped_future.set_result(result)

        try:
            loop.call_soon_threadsafe(deliver_result)
        except RuntimeError:
            with suppress(BaseException):
                completed.exception()

    wrapped_future.add_done_callback(consume_result)
    future.add_done_callback(transfer_result)
    return wrapped_future


async def extract_xlsx(
    path: Path,
    settings: Settings | None = None,
    *,
    input_directory: XlsxInputDirectory,
) -> XlsxExtractionResult:
    """Parse an XLSX in a killable child without blocking the async worker."""

    effective_settings = settings or get_settings()
    if not _PARSER_ADMISSION.acquire(blocking=False):
        raise XlsxParserOverloadedError("All XLSX parser slots are currently occupied.")

    cancellation = threading.Event()
    try:
        input_directory.transfer_to_parser()
        with _PARSER_STATE_LOCK:
            if not _PARSER_ACCEPTING:
                raise XlsxParserAdmissionClosedError(
                    "XLSX parser admission is closed for worker shutdown."
                )
            future: Future[XlsxExtractionResult] = _PARSER_EXECUTOR.submit(
                _run_xlsx_process,
                path,
                settings=effective_settings,
                cancellation=cancellation,
            )
            _PARSER_ACTIVE[future] = cancellation
    except BaseException:
        _PARSER_ADMISSION.release()
        input_directory.cleanup_after_parser()
        raise

    def release_parser_resources(_future: Future[XlsxExtractionResult]) -> None:
        try:
            input_directory.cleanup_after_parser()
        finally:
            with _PARSER_STATE_LOCK:
                _PARSER_ACTIVE.pop(_future, None)
            _PARSER_ADMISSION.release()

    future.add_done_callback(release_parser_resources)
    wrapped_future = _bridge_parser_future(future)
    try:
        return await asyncio.wait_for(
            asyncio.shield(wrapped_future),
            timeout=effective_settings.processing_xlsx_timeout_seconds,
        )
    except TimeoutError as exc:
        cancellation.set()
        raise XlsxResourceLimitError(
            "XLSX_PROCESSING_TIMEOUT",
            "XLSX processing exceeded the configured time limit.",
        ) from exc
    except asyncio.CancelledError:
        cancellation.set()
        raise
    except XlsxExtractionError:
        raise
    except Exception as exc:
        raise InvalidXlsxError("XLSX parsing failed.") from exc


async def shutdown_xlsx_parser_executions(timeout_seconds: float = 5.0) -> int:
    """Stop parser admission, terminate active children, and wait for their reaping."""

    global _PARSER_ACCEPTING
    with _PARSER_STATE_LOCK:
        _PARSER_ACCEPTING = False
        active = tuple(_PARSER_ACTIVE.items())
    for _future, cancellation in active:
        cancellation.set()
    if not active:
        return 0
    wrapped = [asyncio.wrap_future(future) for future, _event in active]
    try:
        await asyncio.wait_for(
            asyncio.gather(*wrapped, return_exceptions=True),
            timeout=max(0.0, timeout_seconds),
        )
    except TimeoutError:
        with _PARSER_STATE_LOCK:
            return len(_PARSER_ACTIVE)
    return 0
