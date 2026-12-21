import json
from uuid import uuid4

import pytest
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventorySource,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryTextFile as ReconstructionTextFile,
)
from backend.app.services.reconstruction_source_analysis import (
    _extract_css_references,
    build_reconstruction_source_report,
    canonical_report_sha256,
)


def make_report_inventory(
    entries: list[tuple[str, str]],
    *,
    text_files: list[tuple[str, bytes | None, str | None]] | None = None,
) -> ReconstructionInventoryResult:
    asset_id = uuid4()
    source_path = "web/source.zip"
    inventory_entries = tuple(
        ReconstructionInventoryEntry(
            file_asset_id=asset_id,
            source_path=source_path,
            role="primary",
            source_entry_path=path,
            logical_path=f"web/{path}",
            size_bytes=1,
            sha256="a" * 64,
            file_type=file_type,
        )
        for path, file_type in entries
    )
    captured_text = tuple(
        ReconstructionTextFile(
            file_asset_id=asset_id,
            source_path=source_path,
            role="primary",
            source_entry_path=path,
            logical_path=f"web/{path}",
            source_root="web",
            content=content,
            limitation=limitation,
        )
        for path, content, limitation in text_files or []
    )
    return ReconstructionInventoryResult(
        reconstruction_job_id=uuid4(),
        manifest_sha256="b" * 64,
        sources=(
            ReconstructionInventorySource(
                file_asset_id=asset_id,
                source_path=source_path,
                role="primary",
                source_filename="source.zip",
                source_sha256="c" * 64,
                source_size_bytes=100,
                source_format="zip",
                inventory_sha256="d" * 64,
                file_count=len(inventory_entries),
                total_bytes=len(inventory_entries),
            ),
        ),
        entries=inventory_entries,
        file_count=len(inventory_entries),
        total_input_bytes=100,
        total_expanded_bytes=len(inventory_entries),
        max_path_depth=2,
        text_files=captured_text,
    )


def test_css_reference_scanner_skips_comments_and_strings_and_honors_its_cap() -> None:
    references, limit_reached = _extract_css_references(
        "/* url(ignored.png) */ .icon { content: 'url(fake.png)'; src: URL(icon.png); } "
        "@import 'theme.css';",
        max_references=1,
    )

    assert references == ["icon.png"]
    assert limit_reached


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        ([("index.html", "html")], "standalone_html"),
        ([("index.html", "html"), ("assets/logo.svg", "text")], "static_web_project"),
        (
            [("package.json", "json"), ("src/main.ts", "typescript")],
            "frontend_source_project",
        ),
        ([("src/main.ts", "typescript")], "ambiguous"),
        ([("document.pdf", "application/pdf")], "unsupported"),
    ],
)
def test_classification_is_rule_based_and_reports_ambiguous_inputs(
    entries: list[tuple[str, str]],
    expected: str,
) -> None:
    payload = build_reconstruction_source_report(make_report_inventory(entries))

    assert payload["classification"]["category"] == expected
    assert "signals" in payload["classification"]
    assert "limitations" in payload["classification"]


def test_html_and_css_references_resolve_and_report_external_unresolved_and_unsafe_paths() -> None:
    html = (
        b'<html><img src="assets/logo.svg"><link rel="stylesheet" href="styles/site.css">'
        b'<img src="/assets/logo.svg"><img src="missing.png"><img src="../../escape.png">'
        b'<script src="https://user:token@cdn.example/app.js?auth=secret"></script>'
        b'<img src="data:image/png;base64,not-stored"></html>'
    )
    css = b'@import "theme.css"; .x { background: url("../assets/logo.svg"); }'
    inventory = make_report_inventory(
        [
            ("index.html", "html"),
            ("assets/logo.svg", "text"),
            ("styles/site.css", "css"),
            ("styles/theme.css", "css"),
        ],
        text_files=[("index.html", html, None), ("styles/site.css", css, None)],
    )

    payload = build_reconstruction_source_report(inventory)
    references = payload["references"]
    statuses = {reference["value"]: reference["status"] for reference in references}

    assert statuses["assets/logo.svg"] == "resolved"
    assert statuses["/assets/logo.svg"] == "resolved"
    assert statuses["styles/site.css"] == "resolved"
    assert statuses["missing.png"] == "unresolved"
    assert statuses["../../escape.png"] == "unsafe"
    assert any(reference["status"] == "external" for reference in references)
    serialized = json.dumps(payload)
    assert "user" not in serialized
    assert "token" not in serialized
    assert "not-stored" not in serialized
    assert "LOCAL_REFERENCE_UNRESOLVED" in {finding["code"] for finding in payload["findings"]}
    assert canonical_report_sha256(payload) == payload["report_sha256"]


def test_dependency_manifest_is_parsed_as_data_and_sensitive_url_parts_are_redacted() -> None:
    manifest = (
        b'{"scripts":{"postinstall":"must-not-be-run"},'
        b'"dependencies":{"react":"^19.0.0",'
        b'"private":"https://user:token@packages.example/lib?auth=secret"}}'
    )
    inventory = make_report_inventory(
        [("package.json", "json"), ("src/main.ts", "typescript")],
        text_files=[("package.json", manifest, None)],
    )

    payload = build_reconstruction_source_report(inventory)
    declarations = payload["dependencies"]
    assert payload["classification"]["category"] == "frontend_source_project"
    assert {declaration["name"] for declaration in declarations} == {"react", "private"}
    assert "packages.example/lib" in json.dumps(declarations)
    serialized = json.dumps(payload)
    assert "user" not in serialized
    assert "token" not in serialized
    assert "auth=secret" not in serialized
    assert "must-not-be-run" not in serialized


@pytest.mark.parametrize(
    "manifest",
    [
        b'{"dependencies":{"react":"^19"},"dependencies":{"other":"1"}}',
        b'{"dependencies":[]}',
        b"not json",
    ],
)
def test_malformed_dependency_manifests_produce_typed_findings(manifest: bytes) -> None:
    payload = build_reconstruction_source_report(
        make_report_inventory(
            [("package.json", "json"), ("src/main.ts", "typescript")],
            text_files=[("package.json", manifest, None)],
        )
    )

    finding_codes = {finding["code"] for finding in payload["findings"]}
    assert finding_codes & {
        "DEPENDENCY_MANIFEST_MALFORMED",
        "DEPENDENCY_FIELD_INVALID",
    }


def test_parser_input_limit_is_reported_without_persisting_source_text() -> None:
    payload = build_reconstruction_source_report(
        make_report_inventory(
            [("index.html", "html")],
            text_files=[("index.html", None, "parser_file_bytes")],
        )
    )

    assert payload["findings"] == [
        {
            "code": "PARSER_INPUT_LIMIT",
            "source_path": "web/source.zip",
            "path": "web/index.html",
            "limit": "parser_file_bytes",
        }
    ]
    assert "content" not in payload
    assert canonical_report_sha256(payload) == payload["report_sha256"]
