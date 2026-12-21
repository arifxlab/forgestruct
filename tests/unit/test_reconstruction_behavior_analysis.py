import hashlib
from uuid import uuid4

import pytest
from backend.app.services.reconstruction_behavior_analysis import (
    ReconstructionBehaviorAnalysisLimitError,
    build_reconstruction_behavior_evidence,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventorySource,
    ReconstructionInventoryTextFile,
)


def make_inventory(
    files: list[tuple[str, str, bytes | None, str | None]],
) -> ReconstructionInventoryResult:
    asset_id = uuid4()
    entries = tuple(
        ReconstructionInventoryEntry(
            file_asset_id=asset_id,
            source_path="source.zip",
            role="primary",
            source_entry_path=path,
            logical_path=path,
            size_bytes=len(content or b""),
            sha256=hashlib.sha256(content or b"").hexdigest(),
            file_type=file_type,
        )
        for path, file_type, content, _ in files
    )
    text_files = tuple(
        ReconstructionInventoryTextFile(
            file_asset_id=asset_id,
            source_path="source.zip",
            role="primary",
            source_entry_path=path,
            logical_path=path,
            source_root="",
            content=content,
            limitation=limitation,
        )
        for path, _, content, limitation in files
        if content is not None or limitation is not None
    )
    return ReconstructionInventoryResult(
        reconstruction_job_id=uuid4(),
        manifest_sha256="b" * 64,
        sources=(
            ReconstructionInventorySource(
                file_asset_id=asset_id,
                source_path="source.zip",
                role="primary",
                source_filename="source.zip",
                source_sha256="c" * 64,
                source_size_bytes=sum(len(content or b"") for _, _, content, _ in files),
                source_format="zip",
                inventory_sha256="d" * 64,
                file_count=len(entries),
                total_bytes=sum(len(content or b"") for _, _, content, _ in files),
            ),
        ),
        entries=entries,
        file_count=len(entries),
        total_input_bytes=sum(len(content or b"") for _, _, content, _ in files),
        total_expanded_bytes=sum(len(content or b"") for _, _, content, _ in files),
        max_path_depth=max((len(path.split("/")) for path, _, _, _ in files), default=0),
        text_files=text_files,
    )


def test_behavior_evidence_is_deterministic_provenanced_and_complete_snapshot() -> None:
    inventory = make_inventory(
        [
            (
                "index.html",
                "html",
                b"""<!doctype html><html><head><title>Catalog</title><style>
                .layout { display: grid; gap: 1rem; }
                </style></head><body><main style='display:flex'><h1>Items</h1>
                <nav><a href='about.html'>About</a></nav>
                <form><label>Name<input name='name'></label>
                <button>Save</button></form></main></body></html>""",
                None,
            ),
            ("about.html", "html", b"<main><h1>About</h1></main>", None),
            ("styles/site.css", "css", b".card { display: flex; padding: 1rem; }", None),
            (
                "src/main.tsx",
                "typescript",
                b"""import { View } from './view';
                const [value, setValue] = useState('');
                export const App = () => <form onSubmit={submit}>
                  <button onClick={save}>Save</button>
                </form>;
                navigate('/about.html'); fetch('/api/items'); throw new Error('not executed');""",
                None,
            ),
            ("src/view.tsx", "typescript", b"export const View = () => null;", None),
        ]
    )
    source_report: dict[str, object] = {
        "schema_version": 1,
        "manifest_sha256": inventory.manifest_sha256,
        "references": [{"status": "resolved", "target_path": "about.html"}],
        "findings": [{"code": "SOURCE_FACT"}],
        "report_sha256": "source-report-hash",
    }

    first = build_reconstruction_behavior_evidence(inventory, source_report)
    second = build_reconstruction_behavior_evidence(inventory, source_report)

    assert first == second
    assert {key: first[key] for key in source_report} == source_report
    behavior = first["behavior_ui"]
    evidence = behavior["evidence"]
    kinds = {item["kind"] for item in evidence}
    assert {
        "html_element",
        "visible_text",
        "form",
        "interactive_control",
        "form_flow_inference",
        "navigation_link",
        "css_selector",
        "css_style_signal",
        "inline_style_signal",
        "jsx_element",
        "event_binding",
        "state_signal",
        "module_import",
        "navigation_signal",
        "service_integration_signal",
        "runtime_behavior_unknown",
    } <= kinds
    assert any(
        item["kind"] == "module_import" and item["details"]["status"] == "resolved"
        for item in evidence
    )
    assert any(
        item["kind"] == "css_style_signal" and item["details"]["property"] == "display"
        for item in evidence
    )
    assert any(
        item["kind"] == "inline_style_signal" and item["details"]["property"] == "display"
        for item in evidence
    )
    assert all(
        item["provenance"]["source_sha256"]
        and item["provenance"]["file_asset_id"]
        and item["provenance"]["locator"]["line"] >= 1
        for item in evidence
    )
    assert all(
        support in {item["evidence_id"] for item in evidence}
        for item in evidence
        if item["classification"] == "inferred"
        for support in item.get("supports", [])
    )
    assert behavior["coverage"]["label"] == "high"


def test_dynamic_and_malformed_sources_are_reported_as_unknown() -> None:
    inventory = make_inventory(
        [
            (
                "src/dynamic.js",
                "javascript",
                b"eval(route); const route = `/items/${itemId}`;",
                None,
            ),
            ("src/broken.ts", "typescript", b"const label = 'unfinished", None),
        ]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"schema_version": 1, "manifest_sha256": inventory.manifest_sha256},
    )
    evidence = report["behavior_ui"]["evidence"]

    assert any(item["kind"] == "dynamic_value_limitation" for item in evidence)
    assert any(item["kind"] == "dynamic_code_limitation" for item in evidence)
    assert any(
        item["kind"] == "analysis_limitation"
        and item["details"]["limitation_code"] == "JAVASCRIPT_SOURCE_UNSUPPORTED"
        for item in evidence
    )
    assert report["behavior_ui"]["coverage"]["parse_error_count"] == 2


def test_inline_javascript_is_analyzed_with_html_source_locations() -> None:
    html = (
        b"<html>\n<body>\n<script>\n"
        b"document.addEventListener('click', handle);\n"
        b"fetch('/api/items');\n</script>\n</body></html>"
    )
    inventory = make_inventory([("index.html", "html", html, None)])

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    evidence = report["behavior_ui"]["evidence"]
    event = next(item for item in evidence if item["kind"] == "event_binding")
    service = next(item for item in evidence if item["kind"] == "service_integration_signal")

    assert event["provenance"]["logical_path"] == "index.html"
    assert event["provenance"]["locator"] == {"line": 4, "column": 10}
    assert service["provenance"]["locator"] == {"line": 5, "column": 1}
    assert report["behavior_ui"]["coverage"]["label"] == "high"


def test_multiple_inline_scripts_keep_distinct_provenance_and_supported_types() -> None:
    html = (
        b"<html>\n"
        b'<script type="text/javascript; charset=utf-8">'
        b"fetch('/first');</script>\n"
        b"<script type=\"module\">\nfetch('/second');\n</script>\n</html>"
    )
    inventory = make_inventory([("index.html", "html", html, None)])

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    services = [
        item
        for item in report["behavior_ui"]["evidence"]
        if item["kind"] == "service_integration_signal"
    ]

    assert {item["details"]["target"] for item in services} == {"/first", "/second"}
    assert len({item["provenance"]["locator"]["line"] for item in services}) == 2
    assert len({item["evidence_id"] for item in services}) == 2


def test_json_script_data_block_is_not_lexed_as_javascript() -> None:
    inventory = make_inventory(
        [
            (
                "index.html",
                "html",
                b'<script type="application/json">{"template":"fetch(\'/api\')"}</script>',
                None,
            )
        ]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    evidence = report["behavior_ui"]["evidence"]

    assert any(item["kind"] == "script_data_block" for item in evidence)
    assert not any(item["kind"] == "service_integration_signal" for item in evidence)
    assert not any(item["kind"] == "runtime_behavior_unknown" for item in evidence)
    assert report["behavior_ui"]["coverage"]["label"] == "high"


def test_unsupported_inline_script_type_is_reported_and_reduces_coverage() -> None:
    inventory = make_inventory(
        [("index.html", "html", b'<script type="text/x-template">fetch("/api")</script>', None)]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    behavior = report["behavior_ui"]

    assert "INLINE_SCRIPT_TYPE_UNSUPPORTED" in {
        limitation["code"] for limitation in behavior["limitations"]
    }
    assert any(
        item["kind"] == "analysis_limitation"
        and item["details"]["limitation_code"] == "INLINE_SCRIPT_TYPE_UNSUPPORTED"
        for item in behavior["evidence"]
    )
    assert not any(item["kind"] == "service_integration_signal" for item in behavior["evidence"])
    assert behavior["coverage"]["parse_error_count"] == 1
    assert behavior["coverage"]["label"] == "medium"


def test_oversized_inline_script_is_bounded_and_lowers_coverage() -> None:
    oversized_script = b"fetch('/api');" + b" " * 262_145
    inventory = make_inventory(
        [("index.html", "html", b"<script>" + oversized_script + b"</script>", None)]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    behavior = report["behavior_ui"]

    assert "INLINE_SCRIPT_CONTENT_LIMIT" in {
        limitation["code"] for limitation in behavior["limitations"]
    }
    assert any(item["kind"] == "service_integration_signal" for item in behavior["evidence"])
    assert any(
        item["kind"] == "analysis_limitation"
        and item["details"]["limitation_code"] == "INLINE_SCRIPT_CONTENT_LIMIT"
        for item in behavior["evidence"]
    )
    assert behavior["coverage"]["label"] == "medium"


def test_external_javascript_analysis_remains_file_scoped() -> None:
    inventory = make_inventory([("src/app.js", "javascript", b"fetch('/api/items');", None)])

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
    )
    service = next(
        item
        for item in report["behavior_ui"]["evidence"]
        if item["kind"] == "service_integration_signal"
    )

    assert service["provenance"]["logical_path"] == "src/app.js"
    assert service["provenance"]["locator"] == {"line": 1, "column": 1}
    assert report["behavior_ui"]["coverage"]["label"] == "high"


def test_unavailable_and_unsupported_source_text_is_explicit() -> None:
    inventory = make_inventory(
        [
            ("src/large.ts", "typescript", None, "parser_file_bytes"),
            ("src/App.vue", "text", b"<template><button>Save</button></template>", None),
        ]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"schema_version": 1, "manifest_sha256": inventory.manifest_sha256},
    )
    evidence = report["behavior_ui"]["evidence"]
    limitation_codes = {item["code"] for item in report["behavior_ui"]["limitations"]}

    assert "PARSER_FILE_BYTES" in limitation_codes
    assert "FRAMEWORK_SOURCE_UNSUPPORTED" in limitation_codes
    assert sum(item["classification"] == "unknown" for item in evidence) >= 2
    assert report["behavior_ui"]["coverage"]["label"] == "low"


def test_evidence_count_and_deadline_limits_are_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    inventory = make_inventory(
        [("index.html", "html", b"<main><h1>One</h1><h2>Two</h2></main>", None)]
    )

    report = build_reconstruction_behavior_evidence(
        inventory,
        {"manifest_sha256": inventory.manifest_sha256},
        max_evidence=1,
    )
    assert len(report["behavior_ui"]["evidence"]) == 1
    assert {item["code"] for item in report["behavior_ui"]["limitations"]} == {
        "BEHAVIOR_EVIDENCE_COUNT_LIMIT"
    }

    import backend.app.services.reconstruction_behavior_analysis as behavior_analysis

    clock_values = iter((10.0, 11.0))
    monkeypatch.setattr(behavior_analysis.time, "monotonic", lambda: next(clock_values))
    with pytest.raises(ReconstructionBehaviorAnalysisLimitError):
        build_reconstruction_behavior_evidence(
            inventory,
            {"manifest_sha256": inventory.manifest_sha256},
            timeout_seconds=0.5,
        )
