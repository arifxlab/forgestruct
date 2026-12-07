import asyncio
import struct
import threading
import warnings
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest
from backend.app.core.config import Settings
from backend.app.services import xlsx_extraction as xlsx_extraction_module
from backend.app.services.file_format_detection import DetectedFileFormat, detect_file_format
from backend.app.services.xlsx_extraction import (
    InvalidXlsxError,
    UnsupportedXlsxError,
    XlsxExtractionResult,
    XlsxInputDirectory,
    XlsxResourceLimitError,
    extract_xlsx,
)
from docx import Document
from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.utils.datetime import MAC_EPOCH  # type: ignore[import-untyped]

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def build_workbook(*, date_1904: bool = False) -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Main"
    worksheet["A1"] = "shared value"
    worksheet["B1"] = Decimal("9007199254740993.125")
    worksheet["C1"] = True
    worksheet["D1"] = "=SUM(1,2)"
    worksheet["E1"] = "=SUM(2,3)"
    worksheet["F1"] = "#DIV/0!"
    worksheet["F1"].data_type = "e"
    worksheet["G1"] = datetime(2024, 1, 2)
    worksheet["G1"].number_format = "yyyy-mm-dd"
    worksheet["H3"] = "sparse"
    worksheet["I1"] = ""

    hidden = workbook.create_sheet("Hidden")
    hidden.sheet_state = "hidden"
    very_hidden = workbook.create_sheet("VeryHidden")
    very_hidden.sheet_state = "veryHidden"
    workbook.create_sheet("Empty")
    workbook.properties.title = "Workbook title"
    workbook.properties.creator = "Workbook creator"
    workbook.properties.created = datetime(2024, 1, 2, 3, 4, 5)
    workbook.properties.modified = datetime(2024, 2, 3, 4, 5, 6)
    if date_1904:
        workbook.epoch = MAC_EPOCH

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def rewrite_workbook(source: bytes, update_parts: dict[str, bytes | None]) -> bytes:
    output = BytesIO()
    with ZipFile(BytesIO(source)) as original, ZipFile(output, "w", ZIP_DEFLATED) as rewritten:
        for info in original.infolist():
            if info.filename in update_parts:
                replacement = update_parts.pop(info.filename)
                if replacement is not None:
                    rewritten.writestr(info.filename, replacement)
                continue
            rewritten.writestr(info, original.read(info.filename))
        for part_name, contents in update_parts.items():
            if contents is not None:
                rewritten.writestr(part_name, contents)
    return output.getvalue()


def add_shared_string_and_formula_cache(source: bytes) -> bytes:
    with ZipFile(BytesIO(source)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        for cell in sheet.findall(f".//{{{_MAIN_NS}}}c"):
            if cell.attrib.get("r") == "A1":
                cell.attrib["t"] = "s"
                for child in list(cell):
                    cell.remove(child)
                value = ElementTree.SubElement(cell, f"{{{_MAIN_NS}}}v")
                value.text = "0"
            if cell.attrib.get("r") == "D1":
                cached_value = cell.find(f"{{{_MAIN_NS}}}v")
                if cached_value is None:
                    cached_value = ElementTree.SubElement(cell, f"{{{_MAIN_NS}}}v")
                cached_value.text = "3"
            if cell.attrib.get("r") == "E1":
                formula = cell.find(f"{{{_MAIN_NS}}}f")
                assert formula is not None
                formula.text = None
            if cell.attrib.get("r") == "B1":
                numeric_value = cell.find(f"{{{_MAIN_NS}}}v")
                assert numeric_value is not None
                numeric_value.text = "9007199254740993.125"

        workbook_rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        shared_strings_relationship = ElementTree.SubElement(
            workbook_rels,
            f"{{{_PACKAGE_REL_NS}}}Relationship",
        )
        shared_strings_relationship.attrib.update(
            {
                "Id": "rIdSharedStrings",
                "Type": f"{_REL_NS}/sharedStrings",
                "Target": "sharedStrings.xml",
            }
        )
        content_types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
        shared_strings_override = ElementTree.SubElement(
            content_types,
            f"{{{_CONTENT_TYPES_NS}}}Override",
        )
        shared_strings_override.attrib.update(
            {
                "PartName": "/xl/sharedStrings.xml",
                "ContentType": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
                ),
            }
        )

        updates: dict[str, bytes | None] = {
            "xl/worksheets/sheet1.xml": ElementTree.tostring(sheet, encoding="utf-8"),
            "xl/_rels/workbook.xml.rels": ElementTree.tostring(workbook_rels, encoding="utf-8"),
            "[Content_Types].xml": ElementTree.tostring(content_types, encoding="utf-8"),
            "xl/sharedStrings.xml": (
                f'<sst xmlns="{_MAIN_NS}" count="2" uniqueCount="2">'
                "<si><t>shared value</t></si><si><t>unused</t></si></sst>"
            ).encode(),
        }
    return rewrite_workbook(source, updates)


def settings(**overrides: object) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "postgres_password": "unused",
        "secret_key": "test-secret-key-with-at-least-thirty-two-characters",
        "database_url": "postgresql+asyncpg://unused:unused@localhost/unused",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/0",
        "celery_result_backend": "redis://localhost:6379/0",
    }
    values.update(overrides)
    return Settings(**values)


async def parse_bytes(
    data: bytes,
    tmp_path: Path,
    *,
    parser_settings: Settings | None = None,
) -> XlsxExtractionResult:
    path = tmp_path / "workbook.xlsx"
    path.write_bytes(data)
    directory = XlsxInputDirectory()
    return await extract_xlsx(
        path,
        parser_settings or settings(),
        input_directory=directory,
    )


def test_detection_distinguishes_xlsx_from_arbitrary_zip_and_docx(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "misleading.bin"
    xlsx_path.write_bytes(build_workbook())
    detection = detect_file_format(xlsx_path)
    assert detection.file_format == DetectedFileFormat.XLSX
    assert detection.media_type == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    arbitrary_zip = tmp_path / "archive.xlsx"
    with ZipFile(arbitrary_zip, "w") as archive:
        archive.writestr("notes.txt", "not an Office document")
    assert detect_file_format(arbitrary_zip).file_format == DetectedFileFormat.ZIP

    document = Document()
    document.add_paragraph("DOCX content")
    docx_path = tmp_path / "word.xlsx"
    document.save(str(docx_path))
    assert detect_file_format(docx_path).file_format == DetectedFileFormat.DOCX
    assert (
        detect_file_format(
            docx_path,
            settings=settings(processing_xlsx_max_archive_member_bytes=1),
        ).file_format
        == DetectedFileFormat.DOCX
    )


@pytest.mark.asyncio
async def test_extracts_typed_values_formula_cache_and_ordered_worksheet_metadata(
    tmp_path: Path,
) -> None:
    workbook_bytes = add_shared_string_and_formula_cache(build_workbook())
    result = await parse_bytes(workbook_bytes, tmp_path)

    assert result.metadata.title == "Workbook title"
    assert result.metadata.creator == "Workbook creator"
    assert result.metadata.date_system == "1900"
    assert [worksheet.name for worksheet in result.worksheets] == [
        "Main",
        "Hidden",
        "VeryHidden",
        "Empty",
    ]
    assert [worksheet.visibility for worksheet in result.worksheets] == [
        "visible",
        "hidden",
        "veryHidden",
        "visible",
    ]
    main = result.worksheets[0]
    assert (main.min_row, main.max_row, main.min_column, main.max_column) == (1, 3, 1, 9)
    cells = {cell.coordinate: cell for cell in main.cells}
    assert cells["A1"].value_type == "string"
    assert cells["A1"].value == "shared value"
    assert cells["B1"].value_type == "number"
    assert cells["B1"].value == "9007199254740993.125"
    assert cells["C1"].value_type == "boolean"
    assert cells["C1"].value is True
    assert cells["D1"].value_type == "formula"
    assert cells["D1"].formula == "=SUM(1,2)"
    assert cells["D1"].cached_value_type == "number"
    assert cells["D1"].cached_value == "3"
    assert cells["E1"].value_type == "formula"
    assert cells["E1"].formula is None
    assert cells["E1"].cached_value is None
    assert cells["F1"].value_type == "error"
    assert cells["F1"].value == "#DIV/0!"
    assert cells["G1"].value_type == "date"
    assert cells["G1"].value == "2024-01-02"
    assert cells["H3"].value == "sparse"
    assert "I1" not in cells
    assert result.worksheets[3].min_row is None
    assert result.worksheets[3].cells == ()


@pytest.mark.asyncio
async def test_preserves_1904_date_system(tmp_path: Path) -> None:
    result = await parse_bytes(build_workbook(date_1904=True), tmp_path)
    assert result.metadata.date_system == "1904"
    cells = {cell.coordinate: cell for cell in result.worksheets[0].cells}
    assert cells["G1"].value_type == "date"
    assert cells["G1"].value == "2024-01-02"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unsupported_content_type",
    [
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
        "application/vnd.ms-excel.sheet.binary.macroEnabled.main",
    ],
)
async def test_rejects_xlsm_xltx_and_xlsb_packages(
    tmp_path: Path,
    unsupported_content_type: str,
) -> None:
    source = build_workbook()
    with ZipFile(BytesIO(source)) as archive:
        content_types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
    for override in content_types.findall(f"{{{_CONTENT_TYPES_NS}}}Override"):
        if override.attrib.get("ContentType") == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
        ):
            override.attrib["ContentType"] = unsupported_content_type
    unsupported_package = rewrite_workbook(
        source,
        {"[Content_Types].xml": ElementTree.tostring(content_types, encoding="utf-8")},
    )
    unsupported_path = tmp_path / "other-ooxml.xlsx"
    unsupported_path.write_bytes(unsupported_package)
    expected_format = {
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml": DetectedFileFormat.XLSM,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml": (
            DetectedFileFormat.XLTX
        ),
        "application/vnd.ms-excel.sheet.binary.macroEnabled.main": DetectedFileFormat.XLSB,
    }[unsupported_content_type]
    assert detect_file_format(unsupported_path).file_format == expected_format
    with pytest.raises(UnsupportedXlsxError):
        await parse_bytes(unsupported_package, tmp_path)


@pytest.mark.asyncio
async def test_parser_rejects_non_xlsx_oo_xml_and_malformed_archives(tmp_path: Path) -> None:
    with pytest.raises(UnsupportedXlsxError):
        await parse_bytes(b"not a zip", tmp_path)

    arbitrary_zip = BytesIO()
    with ZipFile(arbitrary_zip, "w") as archive:
        archive.writestr("notes.txt", "not a workbook")
    with pytest.raises(UnsupportedXlsxError):
        await parse_bytes(arbitrary_zip.getvalue(), tmp_path)

    docx = Document()
    docx.add_paragraph("Word")
    docx_bytes = BytesIO()
    docx.save(docx_bytes)
    with pytest.raises(UnsupportedXlsxError):
        await parse_bytes(docx_bytes.getvalue(), tmp_path)

    with pytest.raises(InvalidXlsxError):
        await parse_bytes(b"PK\x03\x04truncated", tmp_path)


@pytest.mark.asyncio
async def test_shared_formula_followers_are_translated_and_cached_empty_is_distinct(
    tmp_path: Path,
) -> None:
    source = build_workbook()
    with ZipFile(BytesIO(source)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    for cell in sheet.findall(f".//{{{_MAIN_NS}}}c"):
        coordinate = cell.attrib.get("r")
        if coordinate not in {"D1", "E1", "F1"}:
            continue
        formula = cell.find(f"{{{_MAIN_NS}}}f")
        if formula is not None:
            cell.remove(formula)
        if coordinate == "D1":
            shared_formula = ElementTree.Element(f"{{{_MAIN_NS}}}f")
            shared_formula.attrib.update({"t": "shared", "si": "0", "ref": "D1:F1"})
            shared_formula.text = "SUM(A1:A1)"
        else:
            shared_formula = ElementTree.Element(f"{{{_MAIN_NS}}}f")
            shared_formula.attrib.update({"t": "shared", "si": "0"})
        cell.insert(0, shared_formula)
    source = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": ElementTree.tostring(sheet, encoding="utf-8")},
    )
    with ZipFile(BytesIO(source)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    for cell in sheet.findall(f".//{{{_MAIN_NS}}}c"):
        if cell.attrib.get("r") == "D1":
            cell.attrib["t"] = "str"
            cache = cell.find(f"{{{_MAIN_NS}}}v")
            if cache is None:
                cache = ElementTree.SubElement(cell, f"{{{_MAIN_NS}}}v")
            cache.text = None
        elif cell.attrib.get("r") == "E1":
            cell.attrib["t"] = "str"
            cache = cell.find(f"{{{_MAIN_NS}}}v")
            if cache is not None:
                cell.remove(cache)
    source = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": ElementTree.tostring(sheet, encoding="utf-8")},
    )

    result = await parse_bytes(source, tmp_path)
    cells = {cell.coordinate: cell for cell in result.worksheets[0].cells}
    assert cells["D1"].formula == "=SUM(A1:A1)"
    assert cells["E1"].formula == "=SUM(B1:B1)"
    assert cells["F1"].formula == "=SUM(C1:C1)"
    assert cells["D1"].cached_value_type == "string"
    assert cells["D1"].cached_value == ""
    assert cells["E1"].cached_value_type is None
    assert cells["E1"].cached_value is None


def _as_zip64(data: bytes) -> bytes:
    eocd_offset = data.rfind(b"PK\x05\x06")
    assert eocd_offset >= 0
    eocd = bytearray(data[eocd_offset:])
    _, disk, central_disk, entries_disk, entries, directory_size, directory_offset, _ = (
        struct.unpack("<4s4H2LH", eocd)
    )
    zip64_offset = eocd_offset
    zip64_record = struct.pack(
        "<4sQ2H2L4Q",
        b"PK\x06\x06",
        44,
        45,
        45,
        0,
        0,
        entries_disk,
        entries,
        directory_size,
        directory_offset,
    )
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, zip64_offset, 1)
    struct.pack_into(
        "<4H2L",
        eocd,
        4,
        disk,
        central_disk,
        0xFFFF,
        0xFFFF,
        0xFFFFFFFF,
        0xFFFFFFFF,
    )
    return data[:eocd_offset] + zip64_record + locator + eocd


@pytest.mark.asyncio
async def test_accepts_valid_zip64_directory_and_rejects_malformed_locator(
    tmp_path: Path,
) -> None:
    zip64_workbook = _as_zip64(build_workbook())
    result = await parse_bytes(zip64_workbook, tmp_path)
    assert result.worksheets[0].name == "Main"

    malformed = bytearray(zip64_workbook)
    locator_offset = malformed.rfind(b"PK\x06\x07")
    assert locator_offset >= 0
    struct.pack_into("<Q", malformed, locator_offset + 8, len(malformed) + 10)
    with pytest.raises(InvalidXlsxError, match="malformed or unreadable"):
        await parse_bytes(bytes(malformed), tmp_path)


@pytest.mark.asyncio
async def test_archive_preflight_bounds_entry_count_expansion_and_member_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    many_entries = BytesIO()
    with ZipFile(many_entries, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "x")
        archive.writestr("second.txt", "y")
    entry_path = tmp_path / "many-entries.xlsx"
    entry_path.write_bytes(many_entries.getvalue())

    def forbidden_zipfile(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZipFile must not be constructed before entry preflight.")

    monkeypatch.setattr(xlsx_extraction_module, "ZipFile", forbidden_zipfile)
    with pytest.raises(XlsxResourceLimitError, match="input exceeds"):
        await parse_bytes(
            entry_path.read_bytes(),
            tmp_path,
            parser_settings=settings(processing_xlsx_max_input_bytes=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="too many entries"):
        await parse_bytes(
            entry_path.read_bytes(),
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_entries=1),
        )
    monkeypatch.undo()

    large_directory = BytesIO()
    comment_info = ZipInfo("single.txt")
    comment_info.comment = b"c" * 5000
    with ZipFile(large_directory, "w", ZIP_DEFLATED) as archive:
        archive.writestr(comment_info, "one entry")
    with pytest.raises(XlsxResourceLimitError, match="metadata exceeds"):
        await parse_bytes(
            large_directory.getvalue(),
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_entries=1),
        )

    expanded_bytes = rewrite_workbook(
        build_workbook(),
        {"xl/expanded.bin": b"x" * 100_000},
    )
    with pytest.raises(XlsxResourceLimitError, match="expands beyond"):
        await parse_bytes(
            expanded_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_uncompressed_bytes=50_000),
        )

    member_bytes = rewrite_workbook(build_workbook(), {"xl/large.bin": b"z" * 10_000})
    with pytest.raises(XlsxResourceLimitError, match="member exceeds"):
        await parse_bytes(
            member_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_member_bytes=1000),
        )


@pytest.mark.asyncio
async def test_detection_and_extraction_reject_oversized_workbook_metadata_member(
    tmp_path: Path,
) -> None:
    oversized_workbook = build_workbook() + b" " * (5 * 1024 * 1024 + 1)
    data = rewrite_workbook(build_workbook(), {"xl/workbook.xml": oversized_workbook})
    path = tmp_path / "oversized-workbook.xlsx"
    path.write_bytes(data)
    assert detect_file_format(path).file_format == DetectedFileFormat.ZIP
    with pytest.raises(XlsxResourceLimitError, match="inspection limit"):
        await parse_bytes(data, tmp_path)


@pytest.mark.asyncio
async def test_rejects_encrypted_zip_entries_before_archive_construction(tmp_path: Path) -> None:
    encrypted = bytearray(build_workbook())
    central_entry = encrypted.find(b"PK\x01\x02")
    assert central_entry >= 0
    flags = struct.unpack_from("<H", encrypted, central_entry + 8)[0]
    struct.pack_into("<H", encrypted, central_entry + 8, flags | 0x1)
    with pytest.raises(UnsupportedXlsxError, match="Encrypted"):
        await parse_bytes(bytes(encrypted), tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "collection, child",
    [
        ("numFmts", "numFmt"),
        ("fonts", "font"),
        ("fills", "fill"),
        ("borders", "border"),
        ("cellStyleXfs", "xf"),
        ("cellXfs", "xf"),
        ("cellStyles", "cellStyle"),
        ("dxfs", "dxf"),
        ("tableStyles", "tableStyle"),
        ("indexedColors", "rgbColor"),
        ("mruColors", "color"),
    ],
)
async def test_style_collection_limits_apply_independently(
    tmp_path: Path,
    collection: str,
    child: str,
) -> None:
    with ZipFile(BytesIO(build_workbook())) as archive:
        styles = ElementTree.fromstring(archive.read("xl/styles.xml"))
    if collection in {"indexedColors", "mruColors"}:
        parent = styles.find(f"{{{_MAIN_NS}}}colors")
        if parent is None:
            parent = ElementTree.SubElement(styles, f"{{{_MAIN_NS}}}colors")
    else:
        parent = styles.find(f"{{{_MAIN_NS}}}{collection}")
        if parent is None:
            parent = ElementTree.SubElement(styles, f"{{{_MAIN_NS}}}{collection}")
    if collection in {"indexedColors", "mruColors"}:
        child_name = f"{{{_MAIN_NS}}}{collection}"
        child_parent = parent.find(child_name)
        if child_parent is None:
            child_parent = ElementTree.SubElement(parent, child_name)
        parent = child_parent
    for _ in range(5):
        ElementTree.SubElement(parent, f"{{{_MAIN_NS}}}{child}")
    data = rewrite_workbook(
        build_workbook(),
        {"xl/styles.xml": ElementTree.tostring(styles, encoding="utf-8")},
    )
    with pytest.raises(XlsxResourceLimitError, match="style records"):
        await parse_bytes(
            data,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_styles=4),
        )


@pytest.mark.asyncio
async def test_parser_rejects_external_relationships_unsafe_paths_and_xml_declarations(
    tmp_path: Path,
) -> None:
    source = build_workbook()
    with ZipFile(BytesIO(source)) as archive:
        root_relationships = ElementTree.fromstring(archive.read("_rels/.rels"))
        sheet_xml = archive.read("xl/worksheets/sheet1.xml")
    external_relationship = ElementTree.SubElement(
        root_relationships,
        f"{{{_PACKAGE_REL_NS}}}Relationship",
    )
    external_relationship.attrib.update(
        {
            "Id": "externalLink",
            "Type": "https://example.invalid/external",
            "Target": "https://example.invalid/data.xlsx",
            "TargetMode": "External",
        }
    )
    external_package = rewrite_workbook(
        source,
        {"_rels/.rels": ElementTree.tostring(root_relationships, encoding="utf-8")},
    )
    with pytest.raises(UnsupportedXlsxError, match="External"):
        await parse_bytes(external_package, tmp_path)

    unsafe_package = rewrite_workbook(source, {"../outside.xml": b"unsafe"})
    with pytest.raises(InvalidXlsxError, match="unsafe part path"):
        await parse_bytes(unsafe_package, tmp_path)

    declaration_xml = sheet_xml.replace(
        b"<worksheet",
        b"<!DOCTYPE worksheet [<!ENTITY x 'boom'>]><worksheet",
        1,
    )
    declaration_package = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": declaration_xml},
    )
    with pytest.raises(InvalidXlsxError, match="XML declaration"):
        await parse_bytes(declaration_package, tmp_path)

    utf16_declaration = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE worksheet [<!ENTITY x "boom">]>'
        f'<worksheet xmlns="{_MAIN_NS}"/>'
    ).encode("utf-16")
    utf16_package = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": utf16_declaration},
    )
    with pytest.raises(InvalidXlsxError, match="XML declaration"):
        await parse_bytes(utf16_package, tmp_path)


@pytest.mark.asyncio
async def test_parser_enforces_physical_cell_shared_string_output_and_input_limits(
    tmp_path: Path,
) -> None:
    workbook_bytes = add_shared_string_and_formula_cache(build_workbook())
    with pytest.raises(XlsxResourceLimitError, match="physical cells"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_cells=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="shared strings"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_shared_strings_bytes=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="too many entries"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_shared_strings=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="styles"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_styles=1),
        )
    with ZipFile(BytesIO(workbook_bytes)) as archive:
        workbook_xml = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    defined_names = ElementTree.SubElement(workbook_xml, f"{{{_MAIN_NS}}}definedNames")
    for name in ("First", "Second"):
        defined_name = ElementTree.SubElement(defined_names, f"{{{_MAIN_NS}}}definedName")
        defined_name.attrib["name"] = name
        defined_name.text = "Main!$A$1"
    assert len(workbook_xml.findall(f"{{{_MAIN_NS}}}definedNames/{{{_MAIN_NS}}}definedName")) == 2
    too_many_names = rewrite_workbook(
        workbook_bytes,
        {"xl/workbook.xml": ElementTree.tostring(workbook_xml, encoding="utf-8")},
    )
    defined_names_path = tmp_path / "defined-names.xlsx"
    defined_names_path.write_bytes(too_many_names)
    name_limit_settings = settings(processing_xlsx_max_defined_names=1)
    assert name_limit_settings.processing_xlsx_max_defined_names == 1
    with ZipFile(defined_names_path) as archive:
        parsed_workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        assert (
            len(parsed_workbook.findall(f"{{{_MAIN_NS}}}definedNames/{{{_MAIN_NS}}}definedName"))
            == 2
        )
        validated_root = xlsx_extraction_module._parse_xml(
            archive.read("xl/workbook.xml"),
            max_depth=name_limit_settings.processing_xlsx_max_xml_depth,
            part_name="xl/workbook.xml",
        )
        assert (
            len(validated_root.findall(f"{{{_MAIN_NS}}}definedNames/{{{_MAIN_NS}}}definedName"))
            == 2
        )
    with pytest.raises(XlsxResourceLimitError, match="defined names"):
        xlsx_extraction_module._validate_archive(
            defined_names_path,
            max_input_bytes=name_limit_settings.processing_xlsx_max_input_bytes,
            max_archive_entries=name_limit_settings.processing_xlsx_max_archive_entries,
            max_archive_uncompressed_bytes=(
                name_limit_settings.processing_xlsx_max_archive_uncompressed_bytes
            ),
            max_archive_member_bytes=name_limit_settings.processing_xlsx_max_archive_member_bytes,
            max_worksheets=name_limit_settings.processing_xlsx_max_worksheets,
            max_shared_strings_bytes=name_limit_settings.processing_xlsx_max_shared_strings_bytes,
            max_defined_names=name_limit_settings.processing_xlsx_max_defined_names,
            max_xml_depth=name_limit_settings.processing_xlsx_max_xml_depth,
        )
    with pytest.raises(XlsxResourceLimitError, match="defined names"):
        await parse_bytes(
            too_many_names,
            tmp_path,
            parser_settings=name_limit_settings,
        )
    with pytest.raises(XlsxResourceLimitError, match="output"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_output_bytes=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="cell value"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_cell_content_bytes=2),
        )
    with pytest.raises(XlsxResourceLimitError, match="input"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_input_bytes=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="too many entries"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_entries=2),
        )
    with pytest.raises(XlsxResourceLimitError, match="worksheets"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_worksheets=1),
        )
    with pytest.raises(XlsxResourceLimitError, match="archive expands"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_archive_uncompressed_bytes=100),
        )
    with pytest.raises(XlsxResourceLimitError, match="nesting limit"):
        await parse_bytes(
            workbook_bytes,
            tmp_path,
            parser_settings=settings(processing_xlsx_max_xml_depth=1),
        )


@pytest.mark.asyncio
async def test_parser_uses_observed_cells_not_declared_dimensions_and_rejects_hostile_coordinates(
    tmp_path: Path,
) -> None:
    source = build_workbook()
    with ZipFile(BytesIO(source)) as archive:
        sheet_root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    dimension = sheet_root.find(f"{{{_MAIN_NS}}}dimension")
    if dimension is not None:
        dimension.attrib["ref"] = "A1:XFD1048576"
    inflated_dimension = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": ElementTree.tostring(sheet_root, encoding="utf-8")},
    )
    result = await parse_bytes(inflated_dimension, tmp_path)
    assert result.worksheets[0].max_row == 3
    assert result.worksheets[0].max_column == 9

    hostile_cell = sheet_root.find(f".//{{{_MAIN_NS}}}c")
    assert hostile_cell is not None
    hostile_cell.attrib["r"] = "XFE1"
    hostile_coordinate = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": ElementTree.tostring(sheet_root, encoding="utf-8")},
    )
    with pytest.raises(XlsxResourceLimitError, match="coordinate"):
        await parse_bytes(hostile_coordinate, tmp_path)

    huge_row_root = ElementTree.fromstring(
        ZipFile(BytesIO(source)).read("xl/worksheets/sheet1.xml")
    )
    huge_row_cell = huge_row_root.find(f".//{{{_MAIN_NS}}}c")
    assert huge_row_cell is not None
    huge_row_cell.attrib["r"] = f"A{'9' * 5000}"
    huge_row_coordinate = rewrite_workbook(
        source,
        {"xl/worksheets/sheet1.xml": ElementTree.tostring(huge_row_root, encoding="utf-8")},
    )
    with pytest.raises(XlsxResourceLimitError, match="coordinate"):
        await parse_bytes(huge_row_coordinate, tmp_path)


def test_parser_rejects_duplicate_zip_entries(tmp_path: Path) -> None:
    data = build_workbook()
    path = tmp_path / "duplicate.xlsx"
    with ZipFile(BytesIO(data)) as original, ZipFile(path, "w", ZIP_DEFLATED) as duplicate:
        for info in original.infolist():
            duplicate.writestr(info, original.read(info.filename))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            duplicate.writestr("xl/workbook.xml", b"duplicate")
    parser_directory = XlsxInputDirectory()
    with pytest.raises(InvalidXlsxError, match="duplicate"):
        asyncio.run(
            extract_xlsx(
                path,
                settings(),
                input_directory=parser_directory,
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("wait_exit", ["cancel", "timeout"])
async def test_wait_exit_keeps_parser_slot_and_temporary_directory_until_thread_exits(
    monkeypatch: pytest.MonkeyPatch,
    wait_exit: str,
) -> None:
    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(xlsx_extraction_module, "_PARSER_ADMISSION", threading.BoundedSemaphore(1))

    def blocked_parser(path: Path, *, settings: Settings) -> XlsxExtractionResult:
        del path, settings
        started.set()
        release.wait(timeout=5)
        return XlsxExtractionResult(
            metadata=xlsx_extraction_module.XlsxWorkbookMetadata(
                title=None,
                creator=None,
                created=None,
                modified=None,
                date_system="1900",
            ),
            worksheets=(),
        )

    monkeypatch.setattr(xlsx_extraction_module, "_extract_xlsx_sync", blocked_parser)
    input_directory = XlsxInputDirectory()
    xlsx_path = input_directory.path / "asset.xlsx"
    xlsx_path.write_bytes(b"not parsed by this controlled test")
    parser_settings = settings(
        processing_xlsx_timeout_seconds=0.01 if wait_exit == "timeout" else 120.0
    )
    task = asyncio.create_task(
        extract_xlsx(
            xlsx_path,
            parser_settings,
            input_directory=input_directory,
        )
    )
    try:
        assert await asyncio.to_thread(started.wait, 2)
        if wait_exit == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(XlsxResourceLimitError, match="time limit"):
                await task
        assert input_directory.path.exists()
        assert not xlsx_extraction_module._PARSER_ADMISSION.acquire(blocking=False)
    finally:
        release.set()

    for _ in range(100):
        if not input_directory.path.exists():
            break
        await asyncio.sleep(0.01)
    assert not input_directory.path.exists()
    assert xlsx_extraction_module._PARSER_ADMISSION.acquire(blocking=False)
    xlsx_extraction_module._PARSER_ADMISSION.release()
