import hashlib
import io
import stat
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from backend.app.models.enums import ReconstructionOutcome
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation import (
    GenerationLineage,
    ReconstructionGenerationError,
    build_generated_project,
    build_generated_project_from_inventory,
    verify_generated_project_archive,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryContent,
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
)
from backend.app.services.reconstruction_packaging import (
    ReconstructionPackagingError,
    build_output_package,
    verify_output_package_archive,
)
from backend.app.validation.contracts import ValidationExecutionStatus


def _generation_inputs() -> tuple[GenerationLineage, dict[str, object], dict[str, object]]:
    job_id = uuid4()
    report_id = uuid4()
    plan_id = uuid4()
    source_manifest_sha256 = hashlib.sha256(b"pinned-source-manifest").hexdigest()
    report_payload: dict[str, object] = {
        "version": 2,
        "source_manifest_sha256": source_manifest_sha256,
        "findings": [],
        "evidence": [],
        "limitations": [],
    }
    report_sha256 = canonical_artifact_sha256(report_payload)
    plan_payload: dict[str, object] = {
        "plan_id": "plan_fixture_stable_id",
        "lineage": {
            "job_id": str(job_id),
            "source_manifest_sha256": source_manifest_sha256,
            "analysis_report_id": str(report_id),
            "analysis_report_revision": 2,
            "analysis_report_sha256": report_sha256,
            "strategy": "faithful",
        },
        "pages": [{"source_path": "index.html", "route_candidate": "/"}],
        "limitations": [],
        "unknowns": [],
    }
    lineage = GenerationLineage(
        job_id=job_id,
        parent_project_id=uuid4(),
        source_manifest_sha256=source_manifest_sha256,
        report_id=report_id,
        report_revision=2,
        report_sha256=report_sha256,
        report_payload_schema_version=1,
        report_canonicalization_version=1,
        plan_id=plan_id,
        plan_revision=1,
        plan_sha256=canonical_artifact_sha256(plan_payload),
        plan_payload_schema_version=1,
        plan_canonicalization_version=1,
        strategy="faithful",
    )
    return lineage, report_payload, plan_payload


def test_standalone_html_generates_reproducible_react_project() -> None:
    lineage, report, plan = _generation_inputs()
    source_files = {
        "index.html": b"<!doctype html><html><head><title>Catalog</title></head>"
        b"<body><main><h1>Catalog</h1></main></body></html>"
    }

    first = build_generated_project(source_files, lineage, report, plan)
    second = build_generated_project(source_files, lineage, report, plan)

    assert first.files == second.files
    assert first.archive_bytes == second.archive_bytes
    assert first.archive_sha256 == second.archive_sha256
    assert first.files["public/source/index.html"] == source_files["index.html"]
    page_component_path = next(path for path in first.files if path.startswith("src/pages/index-"))
    assert b"<main>" in first.files[page_component_path]
    assert b"Catalog" in first.files[page_component_path]
    assert b"SourcePageFrame" not in first.files[page_component_path]
    assert b"react" in first.files["package.json"].lower()
    assert first.files["README.md"].startswith(b"# Reconstructed project")
    verify_generated_project_archive(first.archive_bytes, first.manifest)


def test_multifile_project_preserves_styles_scripts_assets_and_hashes() -> None:
    lineage, report, plan = _generation_inputs()
    source_files = {
        "index.html": b'<link rel="stylesheet" href="styles/site.css">'
        b'<script src="scripts/site.js"></script><img src="/assets/logo.svg">',
        "styles/site.css": b"body{color:#123456}",
        "scripts/site.js": b"document.body.dataset.ready='true';",
        "assets/logo.svg": b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
    }

    result = build_generated_project(source_files, lineage, report, plan)

    assert result.files["public/source/styles/site.css"] == source_files["styles/site.css"]
    assert result.files["public/source/scripts/site.js"] == source_files["scripts/site.js"]
    assert result.files["public/source/assets/logo.svg"] == source_files["assets/logo.svg"]
    assert result.files["public/assets/logo.svg"] == source_files["assets/logo.svg"]
    page = result.files[next(path for path in result.files if path.startswith("src/pages/index-"))]
    assert b"SourcePageFrame" not in page
    assert b"/source/scripts/site.js" in page
    for path, digest in result.manifest["files"].items():
        assert hashlib.sha256(result.files[path]).hexdigest() == digest["sha256"]
    assert result.manifest["lineage"]["source_manifest_sha256"] == lineage.source_manifest_sha256


def test_inventory_adapter_requires_complete_hash_verified_source_bytes() -> None:
    lineage, report, plan = _generation_inputs()
    source_files = {
        "index.html": b"<main>faithful</main>",
        "assets/logo.png": b"\x89PNG\r\n\x1a\nasset",
    }
    source_asset_id = uuid4()
    entries = tuple(
        ReconstructionInventoryEntry(
            file_asset_id=source_asset_id,
            source_path="upload.zip",
            role="source_project",
            source_entry_path=path,
            logical_path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            file_type="html" if path.endswith(".html") else "image/png",
        )
        for path, content in source_files.items()
    )
    contents = tuple(
        ReconstructionInventoryContent(
            file_asset_id=entry.file_asset_id,
            source_path=entry.source_path,
            role=entry.role,
            source_entry_path=entry.source_entry_path,
            logical_path=entry.logical_path,
            size_bytes=entry.size_bytes,
            sha256=entry.sha256,
            content=source_files[entry.logical_path],
        )
        for entry in entries
    )
    inventory = ReconstructionInventoryResult(
        reconstruction_job_id=lineage.job_id,
        manifest_sha256=lineage.source_manifest_sha256,
        sources=(),
        entries=entries,
        file_count=len(entries),
        total_input_bytes=sum(map(len, source_files.values())),
        total_expanded_bytes=sum(map(len, source_files.values())),
        max_path_depth=2,
        contents=contents,
    )

    result = build_generated_project_from_inventory(inventory, lineage, report, plan)

    assert result.files["public/source/index.html"] == source_files["index.html"]
    assert result.files["public/source/assets/logo.png"] == source_files["assets/logo.png"]

    incomplete_inventory = ReconstructionInventoryResult(
        reconstruction_job_id=lineage.job_id,
        manifest_sha256=lineage.source_manifest_sha256,
        sources=(),
        entries=entries,
        file_count=len(entries),
        total_input_bytes=inventory.total_input_bytes,
        total_expanded_bytes=inventory.total_expanded_bytes,
        max_path_depth=2,
        contents=contents[:-1],
    )
    with pytest.raises(ReconstructionGenerationError, match="incomplete"):
        build_generated_project_from_inventory(incomplete_inventory, lineage, report, plan)


def test_static_html_rewrites_internal_routes_and_asset_references() -> None:
    lineage, report, plan = _generation_inputs()
    plan["pages"] = [
        {"source_path": "index.html", "route_candidate": "/"},
        {"source_path": "about.html", "route_candidate": "/about"},
    ]
    lineage = replace(lineage, plan_sha256=canonical_artifact_sha256(plan))
    source_files = {
        "index.html": (
            b'<head><title>Home</title><link rel="stylesheet" href="styles/site.css"></head>'
            b'<body><main class="home"><a href="about.html">About</a>'
            b'<img src="/assets/logo.svg"></main></body>'
        ),
        "about.html": b"<main><h1>About</h1></main>",
        "styles/site.css": b".home{color:navy}",
        "assets/logo.svg": b"<svg></svg>",
    }

    result = build_generated_project(source_files, lineage, report, plan)

    page_component = result.files[
        next(path for path in result.files if path.startswith("src/pages/index-"))
    ].decode()
    assert 'href={"/about"}' in page_component
    assert 'href={"/source/styles/site.css"}' in page_component
    assert 'src={"/source/assets/logo.svg"}' in page_component
    assert (
        "DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES"
        not in result.manifest["limitations"]
    )


def test_secret_runtime_files_are_excluded_and_source_build_config_is_inert() -> None:
    lineage, report, plan = _generation_inputs()
    secret_value = b"API_KEY=superSecretValue0123456789"
    source_files = {
        "index.html": b"<main><h1>Public content</h1></main>",
        ".env": secret_value,
        "src/credentials.ts": secret_value,
        "node_modules/example/index.js": b"module.exports = 'runtime';",
        "package.json": b'{"scripts":{"postinstall":"unsafe"}}',
    }

    result = build_generated_project(source_files, lineage, report, plan)

    assert "public/source/.env" not in result.files
    assert "public/source/src/credentials.ts" not in result.files
    assert "public/source/node_modules/example/index.js" not in result.files
    assert "public/source/package.json" in result.files
    assert "public/package.json" not in result.files
    assert b"unsafe" not in result.files["package.json"]
    assert secret_value not in result.archive_bytes
    exclusions = {
        entry["path"]: entry["reason"] for entry in result.manifest["excluded_source_entries"]
    }
    assert exclusions[".env"] == "SENSITIVE_SOURCE_FILE_EXCLUDED"
    assert exclusions["src/credentials.ts"] == "SENSITIVE_SOURCE_CONTENT_EXCLUDED"
    assert exclusions["node_modules/example/index.js"] == "UNSAFE_RUNTIME_ARTIFACT_EXCLUDED"
    assert "SOURCE_CONFIGURATION_ROOT_ALIAS_BLOCKED" in result.manifest["limitations"]


@pytest.mark.parametrize("path", ["../escape.txt", "/absolute.txt", "C:/drive.txt", "a\\b.txt"])
def test_generation_rejects_unsafe_source_paths(path: str) -> None:
    lineage, report, plan = _generation_inputs()

    with pytest.raises(ReconstructionGenerationError):
        build_generated_project({path: b"unsafe"}, lineage, report, plan)


def test_generation_rejects_plan_with_different_report_lineage() -> None:
    lineage, report, plan = _generation_inputs()
    plan["lineage"]["analysis_report_sha256"] = "0" * 64  # type: ignore[index]

    with pytest.raises(ReconstructionGenerationError):
        build_generated_project({"index.html": b"<main>content</main>"}, lineage, report, plan)


def test_archive_verification_rejects_symlink_members() -> None:
    lineage, report, plan = _generation_inputs()
    result = build_generated_project({"index.html": b"<main>content</main>"}, lineage, report, plan)
    source = io.BytesIO(result.archive_bytes)
    malformed = io.BytesIO()
    with ZipFile(source) as source_archive, ZipFile(malformed, "w") as target_archive:
        for member in source_archive.infolist():
            data = source_archive.read(member.filename)
            if member.filename == "public/source/index.html":
                member.create_system = 3
                member.external_attr = (stat.S_IFLNK | 0o777) << 16
            target_archive.writestr(member, data)

    with pytest.raises(ReconstructionGenerationError):
        verify_generated_project_archive(malformed.getvalue(), result.manifest)


def test_output_package_is_deterministic_lineage_linked_and_integrity_checked() -> None:
    lineage, report, plan = _generation_inputs()
    generated = build_generated_project(
        {"index.html": b"<main><h1>Catalog</h1></main>"},
        lineage,
        report,
        plan,
    )
    revision = SimpleNamespace(
        id=uuid4(),
        parent_project_id=lineage.parent_project_id,
        reconstruction_job_id=lineage.job_id,
        revision_number=1,
        source_manifest_sha256=lineage.source_manifest_sha256,
        analysis_report_id=lineage.report_id,
        analysis_report_revision=lineage.report_revision,
        analysis_report_sha256=lineage.report_sha256,
        reconstruction_plan_id=lineage.plan_id,
        reconstruction_plan_revision=lineage.plan_revision,
        reconstruction_plan_sha256=lineage.plan_sha256,
        archive_sha256=generated.archive_sha256,
        file_manifest=generated.manifest,
        outcome=ReconstructionOutcome.SUCCESS,
        limitation_codes=[],
    )
    validation_results = [
        SimpleNamespace(
            id=uuid4(),
            profile=profile,
            profile_version="generated-project-profile-v2",
            runtime_version="docker-runtime-test-v1",
            input_sha256=hashlib.sha256(profile.encode()).hexdigest(),
            status=ValidationExecutionStatus.SUCCEEDED.value,
            exit_code=0,
            cleanup_succeeded=True,
            reconstruction_job_id=lineage.job_id,
            generated_project_revision_id=revision.id,
            source_manifest_sha256=lineage.source_manifest_sha256,
            archive_sha256=generated.archive_sha256,
        )
        for profile in (
            "generated_project_security",
            "generated_project_typecheck",
            "generated_project_build",
        )
    ]

    first = build_output_package(revision, generated.archive_bytes, validation_results)
    second = build_output_package(revision, generated.archive_bytes, validation_results)

    assert first.archive_bytes == second.archive_bytes
    assert first.archive_sha256 == second.archive_sha256
    assert first.package_manifest_sha256 == second.package_manifest_sha256
    assert first.outcome == ReconstructionOutcome.SUCCESS
    assert first.package_manifest["lineage"]["source_manifest_sha256"] == (
        lineage.source_manifest_sha256
    )
    assert first.package_manifest["production_readiness_claim"] is False
    verify_output_package_archive(first.archive_bytes, first.package_manifest)

    damaged = io.BytesIO()
    with ZipFile(io.BytesIO(first.archive_bytes)) as source, ZipFile(damaged, "w") as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "public/source/index.html":
                contents = b"<main>tampered</main>"
            target.writestr(item, contents)
    with pytest.raises(ReconstructionPackagingError):
        verify_output_package_archive(damaged.getvalue(), first.package_manifest)
