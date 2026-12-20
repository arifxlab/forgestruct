from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_behavior_analysis import (
    build_reconstruction_behavior_evidence,
)
from backend.app.services.reconstruction_generation import (
    GenerationLineage,
    build_generated_project,
    verify_generated_project_archive,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventorySource,
    ReconstructionInventoryTextFile,
)
from backend.app.services.reconstruction_packaging import (
    build_output_package,
    verify_output_package_archive,
)
from backend.app.services.reconstruction_planning import build_reconstruction_plan
from backend.app.services.reconstruction_source_analysis import build_reconstruction_source_report
from backend.app.validation.contracts import ValidationExecutionStatus

CORPUS_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "reconstruction" / "m12.9-v1" / "corpus.json"
)
_TEXT_SUFFIXES = {".css", ".htm", ".html", ".js", ".jsx", ".mjs", ".ts", ".tsx"}
_FILE_TYPES = {
    ".css": "css",
    ".html": "html",
    ".htm": "html",
    ".js": "javascript",
    ".json": "json",
    ".svg": "image",
    ".woff": "font",
    ".woff2": "font",
}


def _inventory_for_case(
    case_id: str, source_files: Mapping[str, bytes]
) -> ReconstructionInventoryResult:
    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path, content in sorted(source_files.items()):
            member = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, content)
    archive_bytes = archive_buffer.getvalue()

    asset_id = uuid4()
    source_path = f"benchmark/{case_id}.zip"
    entries = tuple(
        ReconstructionInventoryEntry(
            file_asset_id=asset_id,
            source_path=source_path,
            role="primary",
            source_entry_path=path,
            logical_path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            file_type=_FILE_TYPES.get(Path(path).suffix.casefold(), "text"),
        )
        for path, content in sorted(source_files.items())
    )
    inventory_sha256 = hashlib.sha256(
        json.dumps(
            [
                {"path": entry.logical_path, "sha256": entry.sha256, "size_bytes": entry.size_bytes}
                for entry in entries
            ],
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    source_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    manifest_sha256 = hashlib.sha256(
        json.dumps(
            {
                "source_path": source_path,
                "source_sha256": source_sha256,
                "inventory_sha256": inventory_sha256,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    total_expanded_bytes = sum(len(content) for content in source_files.values())
    text_files = tuple(
        ReconstructionInventoryTextFile(
            file_asset_id=asset_id,
            source_path=source_path,
            role="primary",
            source_entry_path=path,
            logical_path=path,
            source_root="",
            content=content,
            limitation=None,
        )
        for path, content in sorted(source_files.items())
        if Path(path).suffix.casefold() in _TEXT_SUFFIXES
    )
    return ReconstructionInventoryResult(
        reconstruction_job_id=uuid4(),
        manifest_sha256=manifest_sha256,
        sources=(
            ReconstructionInventorySource(
                file_asset_id=asset_id,
                source_path=source_path,
                role="primary",
                source_filename=f"{case_id}.zip",
                source_sha256=source_sha256,
                source_size_bytes=len(archive_bytes),
                source_format="zip",
                inventory_sha256=inventory_sha256,
                file_count=len(entries),
                total_bytes=total_expanded_bytes,
            ),
        ),
        entries=entries,
        file_count=len(entries),
        total_input_bytes=len(archive_bytes),
        total_expanded_bytes=total_expanded_bytes,
        max_path_depth=max((len(path.split("/")) for path in source_files), default=0),
        text_files=text_files,
    )


def _assert_package_integrity(
    generated,
    lineage: GenerationLineage,
) -> None:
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
        outcome="success",
        limitation_codes=generated.manifest["limitations"],
    )
    validation_results = [
        SimpleNamespace(
            id=uuid4(),
            profile=profile,
            profile_version="generated-project-profile-v1",
            runtime_version="synthetic-benchmark-only",
            input_sha256=hashlib.sha256(profile.encode("utf-8")).hexdigest(),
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
    package = build_output_package(revision, generated.archive_bytes, validation_results)
    package_replay = build_output_package(revision, generated.archive_bytes, validation_results)
    assert package.archive_bytes == package_replay.archive_bytes
    assert package.archive_sha256 == package_replay.archive_sha256
    verify_output_package_archive(package.archive_bytes, package.package_manifest)
    assert package.package_manifest["production_readiness_claim"] is False


def test_development_corpus_measures_source_evidence_and_package_integrity() -> None:
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))

    assert corpus["corpus_version"] == "m12.9-v1"
    assert "synthetic" in corpus["provenance"]
    assert corpus["evaluation_policy"]["comparative_quality_claims_enabled"] is False
    assert corpus["evaluation_policy"]["held_out_cases_executed_by_tests"] is False
    assert corpus["evaluation_policy"]["runtime_behavior_evaluated"] is False
    assert corpus["evaluation_policy"]["typescript_or_production_build_evaluated"] is False
    assert (
        "observable behavior preservation or runtime interaction equivalence"
        in corpus["not_measured"]
    )
    development_cases = [case for case in corpus["cases"] if case["split"] == "development"]
    held_out_cases = [case for case in corpus["cases"] if case["split"] == "held_out"]
    assert len(development_cases) == 4
    assert len(held_out_cases) == 1
    assert held_out_cases[0]["adjudication_status"] == "pending_independent_review"

    completed = 0
    required_evidence_kind_checks = 0
    resolved_reference_checks = 0
    required_assets = 0
    preserved_assets = 0
    deterministic_archive_cases = 0
    package_integrity_cases = 0
    for case in development_cases:
        source_files = {path: content.encode("utf-8") for path, content in case["files"].items()}
        inventory = _inventory_for_case(case["case_id"], source_files)
        source_report = build_reconstruction_source_report(inventory)
        enriched_report = build_reconstruction_behavior_evidence(inventory, source_report)
        evidence = enriched_report["behavior_ui"]["evidence"]
        evidence_kinds = {item["kind"] for item in evidence}

        assert source_report["manifest_sha256"] == inventory.manifest_sha256
        assert source_report["report_sha256"]
        assert evidence
        assert set(case["required_evidence_kinds"]) <= evidence_kinds
        required_evidence_kind_checks += len(case["required_evidence_kinds"])
        assert all(item["provenance"]["source_sha256"] for item in evidence)

        resolved_targets = {
            reference["target_path"]
            for reference in source_report["references"]
            if reference["status"] == "resolved" and reference.get("target_path")
        }
        assert set(case["resolved_reference_targets"]) <= resolved_targets
        resolved_reference_checks += len(case["resolved_reference_targets"])

        job_id = inventory.reconstruction_job_id
        report_id = uuid4()
        plan = build_reconstruction_plan(
            enriched_report,
            job_id=str(job_id),
            source_manifest_sha256=inventory.manifest_sha256,
            analysis_report_id=str(report_id),
            analysis_report_revision=2,
            analysis_report_sha256=canonical_artifact_sha256(enriched_report),
            strategy=ReconstructionStrategy.FAITHFUL,
        )
        assert plan.payload["behavior_state"]["runtime_behavior_verified"] is False

        lineage = GenerationLineage(
            job_id=job_id,
            parent_project_id=uuid4(),
            source_manifest_sha256=inventory.manifest_sha256,
            report_id=report_id,
            report_revision=2,
            report_sha256=canonical_artifact_sha256(enriched_report),
            report_payload_schema_version=1,
            report_canonicalization_version=1,
            plan_id=uuid4(),
            plan_revision=1,
            plan_sha256=plan.content_sha256,
            plan_payload_schema_version=1,
            plan_canonicalization_version=1,
            strategy=ReconstructionStrategy.FAITHFUL.value,
        )
        generated = build_generated_project(source_files, lineage, enriched_report, plan.payload)
        replay = build_generated_project(source_files, lineage, enriched_report, plan.payload)
        assert generated.archive_bytes == replay.archive_bytes
        assert generated.archive_sha256 == replay.archive_sha256
        verify_generated_project_archive(generated.archive_bytes, generated.manifest)
        deterministic_archive_cases += 1

        for path in case["required_preserved_assets"]:
            required_assets += 1
            assert generated.files[f"public/source/{path}"] == source_files[path]
            preserved_assets += 1
        for path in case.get("excluded_source_paths", []):
            assert f"public/source/{path}" not in generated.files
            assert source_files[path] not in generated.archive_bytes
            secret_marker = source_files[path].decode("utf-8")
            assert secret_marker not in json.dumps(enriched_report)
            assert secret_marker not in json.dumps(plan.payload)
        for path in case.get("inert_source_configuration", []):
            assert f"public/source/{path}" in generated.files
            assert f"public/{path}" not in generated.files

        limitations = set(generated.manifest["limitations"])
        if "DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES" in limitations:
            source_frame = generated.files["src/components/SourcePageFrame.tsx"].decode("utf-8")
            assert 'sandbox=""' in source_frame
            assert "allow-scripts" not in source_frame
        if any(
            Path(path).suffix.casefold() in {".js", ".mjs", ".jsx", ".ts", ".tsx"}
            for path in source_files
        ):
            assert limitations & {
                "SOURCE_SCRIPTS_PRESERVED_NOT_EXECUTED_DURING_GENERATION",
                "DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES",
            }
        if any(item["classification"] == "unknown" for item in evidence):
            assert plan.payload["behavior_state"]["runtime_behavior_verified"] is False

        _assert_package_integrity(generated, lineage)
        package_integrity_cases += 1
        completed += 1

    assert completed == len(development_cases)
    assert required_evidence_kind_checks == 9
    assert resolved_reference_checks == 5
    assert preserved_assets == required_assets
    assert required_assets == 7
    assert deterministic_archive_cases == 4
    assert package_integrity_cases == 4
