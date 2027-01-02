"""Measure whether reconstructed projects build on their own and behave like their source.

    uv run python -m scripts.reconstruction_behavior_benchmark <corpus.json> <results.json>

For each case and strategy this generates the project with the production planner and generator,
unpacks the archive that a user would get, builds it with its own `npm run build`, and compares it
with the source in a real browser. Nothing is mocked. The corpora are written for this repository,
so their code runs on this machine: never point this script at an uploaded project.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_behavior_analysis import (
    build_reconstruction_behavior_evidence,
)
from backend.app.services.reconstruction_generation import (
    GENERATOR_VERSION,
    GeneratedProjectBuild,
    GenerationLineage,
    build_generated_project,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryEntry,
    ReconstructionInventoryResult,
    ReconstructionInventorySource,
    ReconstructionInventoryTextFile,
)
from backend.app.services.reconstruction_planning import build_reconstruction_plan
from backend.app.services.reconstruction_source_analysis import build_reconstruction_source_report

WEB_ROOT = Path(__file__).resolve().parents[1] / "apps" / "web"
BUILD_WORKERS = 4
COMMAND_TIMEOUT_SECONDS = 600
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


def inventory_for_files(
    case_id: str, source_files: Mapping[str, bytes]
) -> ReconstructionInventoryResult:
    archive_buffer = BytesIO()
    with ZipFile(archive_buffer, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path, content in sorted(source_files.items()):
            member = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, content)
    archive_bytes = archive_buffer.getvalue()

    asset_id = uuid5(NAMESPACE_URL, case_id)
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
        reconstruction_job_id=uuid5(NAMESPACE_URL, case_id),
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


def generate_project(
    case_id: str,
    source_files: Mapping[str, bytes],
    strategy: ReconstructionStrategy,
    *,
    framed_pages: frozenset[str] = frozenset(),
) -> GeneratedProjectBuild:
    """Run the production analysis, planning, and generation steps on in-memory source files."""

    inventory = inventory_for_files(case_id, source_files)
    report = build_reconstruction_behavior_evidence(
        inventory, build_reconstruction_source_report(inventory)
    )
    report_sha256 = canonical_artifact_sha256(report)
    report_id = uuid5(NAMESPACE_URL, f"{case_id}:report")
    plan = build_reconstruction_plan(
        report,
        job_id=str(inventory.reconstruction_job_id),
        source_manifest_sha256=inventory.manifest_sha256,
        analysis_report_id=str(report_id),
        analysis_report_revision=2,
        analysis_report_sha256=report_sha256,
        strategy=strategy,
    )
    lineage = GenerationLineage(
        job_id=inventory.reconstruction_job_id,
        parent_project_id=uuid5(NAMESPACE_URL, f"{case_id}:project"),
        source_manifest_sha256=inventory.manifest_sha256,
        report_id=report_id,
        report_revision=2,
        report_sha256=report_sha256,
        report_payload_schema_version=1,
        report_canonicalization_version=1,
        plan_id=uuid5(NAMESPACE_URL, f"{case_id}:plan"),
        plan_revision=1,
        plan_sha256=plan.content_sha256,
        plan_payload_schema_version=1,
        plan_canonicalization_version=1,
        strategy=strategy.value,
    )
    first, second = (
        build_generated_project(
            source_files, lineage, report, plan.payload, framed_pages=framed_pages
        )
        for _ in range(2)
    )
    if first.archive_sha256 != second.archive_sha256:
        raise RuntimeError(f"{case_id}: two generations of the same input differ.")
    return first


def case_files(corpus_path: Path, case: Mapping[str, Any]) -> dict[str, bytes]:
    if "files" in case:
        return {path: content.encode("utf-8") for path, content in case["files"].items()}
    root = corpus_path.parent / case["case_id"]
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def write_files(root: Path, files: Mapping[str, bytes]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def run(
    command: list[str], directory: Path, *, output_limit: int | None = 2000
) -> tuple[bool, str]:
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError(f"{command[0]} is not installed.")
    completed = subprocess.run(  # noqa: S603
        [executable, *command[1:]],
        cwd=directory,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=COMMAND_TIMEOUT_SECONDS,
        check=False,
    )
    output = completed.stdout + completed.stderr
    return completed.returncode == 0, output if output_limit is None else output[-output_limit:]


def build_case(workspace: Path, corpus_path: Path, case: dict[str, Any], strategy: str) -> Any:
    started = time.perf_counter()
    source_files = case_files(corpus_path, case)
    generated = generate_project(case["case_id"], source_files, ReconstructionStrategy(strategy))
    generated_seconds = time.perf_counter() - started
    project = workspace / f"{case['case_id']}-{strategy}"
    with ZipFile(BytesIO(generated.archive_bytes)) as archive:
        write_files(project, {name: archive.read(name) for name in archive.namelist()})
    source_root = workspace / f"{case['case_id']}-{strategy}-source"
    write_files(source_root, source_files)

    pages = generated.manifest["pages"]
    rendering = {page["source_path"]: page["rendering"] for page in pages}
    started = time.perf_counter()
    built, output = run(["npm", "run", "build"], project)
    result = {
        "case_id": case["case_id"],
        "strategy": strategy,
        "source_files": len(source_files),
        "generated_files": len(generated.files),
        "archive_bytes": len(generated.archive_bytes),
        "archive_sha256": generated.archive_sha256,
        "generation_seconds": round(generated_seconds, 2),
        "build_seconds": round(time.perf_counter() - started, 2),
        "built": built,
        "build_output": "" if built else output,
        "pages": pages,
        "rendering_as_expected": rendering == case.get("expected_rendering", rendering),
        "limitations": generated.manifest["limitations"],
        "modernization_changes": generated.manifest.get("modernization_changes", []),
    }
    baseline = case.get("baseline", "static")
    comparable = {
        page["source_path"]: page["route"]
        for page in pages
        if page["rendering"] != "source_document_frame"
    }
    if baseline == "build":
        source_built, output = run(["npx", "--no-install", "vite", "build"], source_root)
        if not source_built:
            raise RuntimeError(f"{case['case_id']}: the source baseline did not build: {output}")
        source_root /= "dist"
    comparison = None
    if built and comparable and baseline != "none":
        comparison = {
            "case_id": case["case_id"],
            "strategy": strategy,
            "source_root": str(source_root),
            "rebuilt_root": str(project / "dist"),
            "routes": comparable,
        }
    return result, comparison


def damaged_controls(workspace: Path, comparisons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy each rebuilt site with a defect that the comparison must notice.

    The defect removes the behavior, or also the images if the page has no scripts. Without this,
    a comparison that never finds anything would look like a perfect result.
    """

    controls = []
    for comparison in comparisons:
        name = f"{comparison['case_id']}-{comparison['strategy']}"
        rebuilt = workspace / f"{name}-damaged"
        shutil.copytree(comparison["rebuilt_root"], rebuilt)
        # Everything that the project publishes as it is, so not the bundle that the build made.
        published = Path(comparison["rebuilt_root"]).parent / "public"
        scripts = [rebuilt / path.relative_to(published) for path in published.rglob("*.js")]
        for script in scripts:
            script.write_text("", encoding="utf-8")
        if not scripts:
            for bundle in rebuilt.glob("assets/*.js"):
                text = bundle.read_text(encoding="utf-8")
                bundle.write_text(text.replace("onClick", "onIgnored"), encoding="utf-8")
            for suffix in ("svg", "png", "jpg"):
                for image in rebuilt.rglob(f"*.{suffix}"):
                    image.unlink()
        controls.append({**comparison, "strategy": "damaged", "rebuilt_root": str(rebuilt)})
    return controls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--split", default="development", choices=["development", "held_out"])
    parser.add_argument("--keep", type=Path, help="Keep the generated projects in this directory.")
    arguments = parser.parse_args()
    corpus_bytes = arguments.corpus.read_bytes()
    corpus = json.loads(corpus_bytes)
    cases = [
        case
        for case in corpus["cases"]
        if case.get("split", corpus.get("split")) == arguments.split
    ]

    # The path must not contain a link, because Vite compares resolved paths.
    workspace = Path(arguments.keep or tempfile.mkdtemp(prefix="forgestruct-benchmark-")).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        # Every generated project pins the same packages, so they can share one installation.
        sample = generate_project(
            cases[0]["case_id"],
            case_files(arguments.corpus, cases[0]),
            ReconstructionStrategy.FAITHFUL,
        )
        (workspace / "package.json").write_bytes(sample.files["package.json"])
        installed, output = run(["npm", "install", "--no-audit", "--no-fund"], workspace)
        if not installed:
            raise RuntimeError(f"The pinned packages did not install: {output}")

        with ThreadPoolExecutor(max_workers=BUILD_WORKERS) as executor:
            outcomes = list(
                executor.map(
                    lambda item: build_case(workspace, arguments.corpus, *item),
                    [
                        (case, strategy.value)
                        for case in cases
                        for strategy in ReconstructionStrategy
                    ],
                )
            )
        comparisons = [comparison for _result, comparison in outcomes if comparison is not None]
        controls = damaged_controls(
            workspace, [item for item in comparisons if item["strategy"] == "faithful"]
        )
        cases_path = workspace / "comparisons.json"
        output_path = workspace / "comparison-results.json"
        cases_path.write_text(json.dumps([*comparisons, *controls]), encoding="utf-8")
        compared, output = run(
            [
                "node",
                str(WEB_ROOT / "benchmarks" / "reconstruction-compare.mjs"),
                str(cases_path),
                str(output_path),
            ],
            WEB_ROOT,
        )
        if not compared:
            raise RuntimeError(f"The browser comparison stopped: {output}")
        comparison_report = json.loads(output_path.read_text(encoding="utf-8"))
    finally:
        if arguments.keep is None:
            shutil.rmtree(workspace, ignore_errors=True)

    behavior = {(item["case_id"], item["strategy"]): item for item in comparison_report["results"]}
    damaged = [item for item in comparison_report["results"] if item["strategy"] == "damaged"]
    controls_detected = all(item["differences"] > 0 for item in damaged)
    results = []
    for result, _comparison in outcomes:
        measured = behavior.get((result["case_id"], result["strategy"]))
        result["behavior"] = measured
        result["passed"] = (
            result["built"]
            and result["rendering_as_expected"]
            and (measured is None or measured["differences"] == 0)
        )
        results.append(result)
    report = {
        "corpus_version": corpus["corpus_version"],
        "corpus_sha256": hashlib.sha256(corpus_bytes).hexdigest(),
        "split": arguments.split,
        "generator_version": GENERATOR_VERSION,
        "browser": comparison_report["browser"],
        "platform": sys.platform,
        "processors": os.cpu_count(),
        "damaged_controls": {
            item["case_id"]: {"checks": item["checks"], "differences": item["differences"]}
            for item in damaged
        },
        "results": results,
    }
    arguments.results.parent.mkdir(parents=True, exist_ok=True)
    arguments.results.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for result in results:
        measured = result["behavior"]
        summary = (
            f"{measured['steps']} steps, {measured['checks']} checks, "
            f"{measured['differences']} differences"
            if measured
            else "not compared"
        )
        print(
            f"{'PASS' if result['passed'] else 'FAIL'} {result['case_id']} "
            f"{result['strategy']}: built={result['built']}, {summary}"
        )
        if not result["passed"]:
            print(result["build_output"] or json.dumps((measured or {}).get("examples"), indent=1))
    for item in damaged:
        print(f"CONTROL {item['case_id']}: {item['differences']} differences in the damaged copy")
    if not controls_detected:
        print("FAIL: the comparison did not notice a damaged copy, so its results mean nothing.")
    return 0 if controls_detected and all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
