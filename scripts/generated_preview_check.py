"""Open generated projects in a browser, served by their own production preview.

    uv run python -m scripts.generated_preview_check <results.json>

Each case is a source project in a shape that once gave a broken site although every build passed.
The script reads it as an uploaded ZIP file, generates the project with the production code, audits
and installs the pinned packages, and runs the project's own `npm run build` and `npm run preview`.
The checks are the addresses that a person would open and what that person must see there. The cases
belong to this repository, so their code runs on this machine: never add an uploaded project.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import struct
import sys
import tempfile
import zlib
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from backend.app.core.config import Settings
from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.project_inventory import build_project_inventory
from backend.app.services.reconstruction_generation import GENERATOR_VERSION
from scripts.reconstruction_behavior_benchmark import (
    BUILD_WORKERS,
    WEB_ROOT,
    generate_project,
    run,
    write_files,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = REPOSITORY_ROOT / "tests/fixtures/reconstruction/generated-preview/cases.json"


class _UnflaggedName(ZipInfo):
    """Writes a UTF-8 name without the flag that announces it, as the macOS archiver does."""

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:  # noqa: N802
        return self.filename.encode("utf-8"), self.flag_bits & ~0x800


def png(width: int, padding_bytes: int = 0) -> bytes:
    """Return a valid image that is `width` pixels wide and holds incompressible padding."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    padding = b"".join(
        hashlib.sha256(f"{width}:{index}".encode()).digest() for index in range(padding_bytes // 32)
    )
    return b"".join(
        (
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, 1, 8, 2, 0, 0, 0)),
            chunk(b"IDAT", zlib.compress(b"\x00" + b"\x20\x60\xa0" * width)),
            chunk(b"prVt", padding) if padding else b"",
            chunk(b"IEND", b""),
        )
    )


def case_sources(case: Mapping[str, Any]) -> dict[str, bytes]:
    files = {path: content.encode() for path, content in case["files"].items()}
    for image in case.get("images", ()):
        for index in range(image.get("count", 1)):
            path = image["path"].format(index=index)
            files[path] = png(image["width"], image.get("padding_bytes", 0))
    return files


def read_as_upload(case_id: str, files: Mapping[str, bytes]) -> dict[str, bytes]:
    """Pack the files as some archivers do, and read them back with the production inventory."""

    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            member = _UnflaggedName(path, date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, content)
    packed = buffer.getvalue()
    with tempfile.TemporaryDirectory() as directory:
        upload = Path(directory) / "upload.zip"
        upload.write_bytes(packed)
        inventory = build_project_inventory(
            upload,
            original_filename=f"{case_id}.zip",
            expected_size_bytes=len(packed),
            expected_sha256=hashlib.sha256(packed).hexdigest(),
            settings=Settings.model_construct(),
            allow_static_assets=True,
            allow_htm=True,
            capture_all_contents=True,
            max_total_content_bytes=sum(map(len, files.values())),
        )
    return {item.path: item.content for item in inventory.contents}


def audit(workspace: Path) -> dict[str, Any]:
    """Ask the registry for known vulnerabilities in the packages that every project pins."""

    _clean, output = run(["npm", "audit", "--json"], workspace, output_limit=None)
    try:
        counts = json.loads(output[output.index("{") :])["metadata"]["vulnerabilities"]
    except (KeyError, ValueError) as error:
        raise RuntimeError(f"The dependency audit gave no result: {output[-2000:]}") from error
    return dict(counts)


def build_case(workspace: Path, case: Mapping[str, Any]) -> dict[str, Any]:
    sources = read_as_upload(case["case_id"], case_sources(case))
    generated = generate_project(case["case_id"], sources, ReconstructionStrategy.FAITHFUL)
    project = workspace / case["case_id"]
    with ZipFile(BytesIO(generated.archive_bytes)) as archive:
        names = archive.namelist()
        write_files(project, {name: archive.read(name) for name in names})
    problems = [str(generated.unusable)] if generated.unusable else []
    for unwanted in case.get("absent_from_package", ()):
        found = [
            name for name, content in generated.files.items() if unwanted.encode() in content
        ] + [name for name in names if name.startswith("public/") and name.endswith(unwanted)]
        problems.extend(f"{unwanted!r} is in {name}" for name in found)
    contents = [
        hashlib.sha256(content).hexdigest()
        for name, content in generated.files.items()
        if name.startswith("public/") and content
    ]
    if len(contents) != len(set(contents)) and not case.get("images"):
        problems.append("A file is published more than once.")
    built, output = run(["npm", "run", "build"], project)
    if not built:
        problems.append(output)
    elif all(page["rendering"] != "react_source" for page in generated.manifest["pages"]):
        # A web server without a fallback rule has only the files to answer with.
        application = (project / "dist/index.html").read_bytes()
        for page in generated.manifest["pages"]:
            file = project / "dist" / page["source_path"]
            if not file.is_file() or file.read_bytes() != application:
                problems.append(f"/{page['source_path']}: a static web server cannot answer this")
    return {
        "case_id": case["case_id"],
        "project": str(project),
        "source_files": len(sources),
        "generated_files": len(generated.files),
        "generated_bytes": sum(map(len, generated.files.values())),
        "renderings": {
            page["source_path"]: page["rendering"] for page in generated.manifest["pages"]
        },
        "built": built,
        "problems": problems,
        "visits": case["visits"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("results", type=Path)
    parser.add_argument("--keep", type=Path, help="Keep the generated projects in this directory.")
    parser.add_argument("--screenshots", type=Path, help="Save a picture of every visited page.")
    arguments = parser.parse_args()
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]

    # The path must not contain a link, because Vite compares resolved paths.
    workspace = Path(arguments.keep or tempfile.mkdtemp(prefix="forgestruct-preview-")).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        # Every generated project pins the same packages, so they can share one installation.
        sample = generate_project(
            "sample", {"index.html": b"<p>Sample</p>"}, ReconstructionStrategy.FAITHFUL
        )
        (workspace / "package.json").write_bytes(sample.files["package.json"])
        installed, output = run(["npm", "install", "--no-audit", "--no-fund"], workspace)
        if not installed:
            raise RuntimeError(f"The pinned packages did not install: {output}")
        vulnerabilities = audit(workspace)
        with ThreadPoolExecutor(max_workers=BUILD_WORKERS) as executor:
            results = list(executor.map(lambda case: build_case(workspace, case), cases))
        request = workspace / "visits.json"
        answer = workspace / "visit-results.json"
        request.write_text(json.dumps([item for item in results if item["built"]]), "utf-8")
        command = ["node", str(WEB_ROOT / "benchmarks/generated-preview-check.mjs")]
        command += [str(request), str(answer)]
        if arguments.screenshots:
            arguments.screenshots.mkdir(parents=True, exist_ok=True)
            command.append(str(arguments.screenshots.resolve()))
        visited, output = run(command, WEB_ROOT)
        if not visited:
            raise RuntimeError(f"The browser check stopped: {output}")
        browser = json.loads(answer.read_text(encoding="utf-8"))
    finally:
        if arguments.keep is None:
            shutil.rmtree(workspace, ignore_errors=True)

    for result in results:
        measured = browser["results"].get(result["case_id"], {"checks": 0, "problems": []})
        result["checks"] = measured["checks"]
        result["problems"] += measured["problems"]
        if result["checks"] == 0:
            result["problems"].append("Nothing was checked in the browser.")
        del result["project"], result["visits"]
        print(
            f"{'FAIL' if result['problems'] else 'PASS'} {result['case_id']}: "
            f"{result['checks']} browser checks, {result['generated_files']} files"
        )
        for problem in result["problems"]:
            print(f"  {problem}")
    print(f"Known vulnerabilities in the generated dependencies: {vulnerabilities['total']}")
    report = {
        "generator_version": GENERATOR_VERSION,
        "browser": browser["version"],
        "dependencies": json.loads(sample.files["package.json"])["devDependencies"],
        "vulnerabilities": vulnerabilities,
        "results": results,
    }
    arguments.results.parent.mkdir(parents=True, exist_ok=True)
    arguments.results.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    failed = vulnerabilities["total"] > 0 or any(result["problems"] for result in results)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
