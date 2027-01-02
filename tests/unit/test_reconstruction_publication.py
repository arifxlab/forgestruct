"""What a generated project publishes, what it refuses, and the limits that it must keep."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.models.enums import ReconstructionStrategy
from backend.app.services.reconstruction_generation import (
    GENERATED_DEV_DEPENDENCIES,
    GeneratedProjectBuild,
    ReconstructionSourceRejectedError,
)
from backend.app.services.reconstruction_generation_service import (
    _require_publishable,
    validation_limits,
)
from backend.app.validation.archive import ValidationArchiveError, build_validation_archive
from backend.app.validation.contracts import ValidationProfile
from scripts.generated_preview_check import (
    CASES_PATH,
    REPOSITORY_ROOT,
    case_sources,
    png,
    read_as_upload,
)
from scripts.reconstruction_behavior_benchmark import generate_project

CASES: dict[str, dict[str, Any]] = {
    case["case_id"]: case for case in json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
}
ROOT_PAGE = b'<!doctype html><body><div id="root"></div><script type="module" src="%s"></script>'


def generate(files: dict[str, bytes]) -> GeneratedProjectBuild:
    return generate_project("case", files, ReconstructionStrategy.FAITHFUL)


def published(build: GeneratedProjectBuild) -> set[str]:
    return {name.removeprefix("public/") for name in build.files if name.startswith("public/")}


def unpublished(build: GeneratedProjectBuild) -> dict[str, str]:
    return {item["path"]: item["reason"] for item in build.manifest["unpublished_source_entries"]}


@pytest.mark.parametrize("case_id", CASES)
def test_no_published_file_takes_the_place_of_generated_output(case_id: str) -> None:
    case = CASES[case_id]
    build = generate(read_as_upload(case_id, case_sources(case)))

    assert build.unusable is None
    names = {name.casefold() for name in published(build)}
    generated = {name.casefold() for name in build.files if not name.startswith("public/")}
    assert not names & generated, "A public file has the address of a generated module."
    routes = {page["route"].strip("/").casefold() for page in build.manifest["pages"]}
    addresses = {
        f"{route}{ending}" if route else "index.html"
        for route in routes
        for ending in ("", ".html", ".htm", "/index.html")
    }
    assert not names & addresses, "A public file has the address of a generated page."
    for unwanted in case.get("absent_from_package", ()):
        assert not [name for name, content in build.files.items() if unwanted.encode() in content]


def test_the_build_writes_the_application_to_the_original_address_of_each_page() -> None:
    """A static web server has only files to answer with, and no fallback to index.html."""

    def page_files(files: dict[str, bytes]) -> list[str]:
        config = generate(files).files["vite.config.ts"].decode()
        line = next(line for line in config.splitlines() if line.startswith("const pageFiles"))
        return list(json.loads(line.removeprefix("const pageFiles: string[] = ").rstrip(";")))

    site = {"index.html": b"<h1>Home</h1>", "lamp.html": b"<h1>Lamp</h1>"}
    assert page_files(site) == ["lamp.html"]
    assert page_files({**site, "guide/index.html": b"<h1>Guide</h1>"}) == [
        "guide/index.html",
        "lamp.html",
    ]
    assert page_files({"\u00fcber.html": b"<h1>About</h1>"}) == ["\u00fcber.html"]
    assert page_files(case_sources(CASES["react-entry-next-to-other-pages"])) == []


def test_a_react_entry_with_the_generated_name_is_the_entry_that_runs() -> None:
    sources = case_sources(CASES["react-entry-with-the-generated-name"])
    build = generate(sources)

    assert build.files["src/main.tsx"] == sources["src/main.tsx"]
    assert published(build) == {"images/badge.png"}
    assert [page["rendering"] for page in build.manifest["pages"]] == ["react_source"]


@pytest.mark.parametrize(
    ("files", "error_code", "named"),
    [
        (
            {
                "index.html": ROOT_PAGE % b"/src/main.tsx",
                "src/main.tsx": b'import { BrowserRouter } from "some-router";\nBrowserRouter;\n',
            },
            "SOURCE_APPLICATION_NOT_SUPPORTED",
            "some-router",
        ),
        (
            {"index.html": ROOT_PAGE % b"/src/missing.tsx"},
            "SOURCE_PAGE_BLANK",
            "index.html",
        ),
        ({"index.html": b"<!doctype html><title>Empty</title>"}, "SOURCE_PAGE_BLANK", "index.html"),
    ],
)
def test_a_project_that_would_open_blank_is_refused(
    files: dict[str, bytes], error_code: str, named: str
) -> None:
    build = generate(files)

    with pytest.raises(ReconstructionSourceRejectedError, match=named) as refusal:
        _require_publishable(build, get_settings())
    assert refusal.value.error_code == error_code


@pytest.mark.parametrize(
    "files",
    [
        {"README.md": b"# Only a description"},
        {"main.py": b"print('no page')"},
        {"assets/logo.png": png(4)},
        {"node_modules/x/index.html": b"<h1>Not part of the project</h1>"},
    ],
)
def test_a_source_without_a_page_is_refused(files: dict[str, bytes]) -> None:
    with pytest.raises(ReconstructionSourceRejectedError) as refusal:
        generate(files)
    assert refusal.value.error_code == "NO_RECONSTRUCTABLE_PAGE"


def test_server_files_are_listed_and_browser_files_are_published_once() -> None:
    sources = {
        "index.html": b'<h1>Shop</h1><img src="img/a.png"><script src="js/a.js"></script>',
        "about.html": b"<h1>About</h1>",
        "img/a.png": png(3),
        "img/found-at-run-time.png": png(4),
        "js/a.js": b"document.title = 'Ready';",
        "robots.txt": b"User-agent: *\n",
        "checkout.php": b"<?php ?>",
        "api/views.py": b"import flask",
        "server.js": b"const http = require('http');",
        "WEB-INF/web.xml": b"<web-app/>",
        "db/dump.sql": b"select 1",
        ".htaccess": b"Deny from all",
        "Dockerfile": b"FROM scratch",
        "package.json": b"{}",
        "src/app.ts": b"export {};",
        "notes.docx": b"private",
    }
    build = generate(sources)

    assert published(build) == {"img/a.png", "img/found-at-run-time.png", "js/a.js", "robots.txt"}
    reasons = unpublished(build)
    server = {"checkout.php", "api/views.py", "server.js", "WEB-INF/web.xml", "db/dump.sql"}
    assert {path for path, reason in reasons.items() if "SERVER_SIDE" in reason} == {
        *server,
        ".htaccess",
    }
    assert {"Dockerfile", "package.json", "src/app.ts", "notes.docx"} <= reasons.keys()
    assert "SERVER_SIDE_SOURCE_NOT_PUBLISHED" in build.manifest["limitations"]


def test_a_secret_is_replaced_and_the_rest_of_its_script_is_kept() -> None:
    script = (
        b'const items = ["lamp"];\nconst user = { password: "h7Kq2mZx9LpR4tWv" };\nshow(items);\n'
    )
    build = generate(
        {"index.html": b'<h1>Shop</h1><script src="js/data.js"></script>', "js/data.js": script}
    )

    assert build.files["public/js/data.js"] == script.replace(b"h7Kq2mZx9LpR4tWv", b"[redacted]")
    (entry,) = build.manifest["redacted_source_entries"]
    assert (entry["path"], entry["redactions"]) == ("js/data.js", 1)
    assert "SENSITIVE_SOURCE_VALUES_REDACTED" in build.manifest["limitations"]


def test_reading_a_password_field_is_not_a_secret() -> None:
    script = (
        b"const password = passwordField1.value.trim();\nconst apiKey = makeTemporaryKey1(7);\n"
    )
    build = generate(
        {"index.html": b'<h1>Login</h1><script src="login.js"></script>', "login.js": script}
    )

    assert build.files["public/login.js"] == script
    assert "SENSITIVE_SOURCE_VALUES_REDACTED" not in build.manifest["limitations"]


def test_the_references_to_unicode_names_match_the_published_files() -> None:
    sources = read_as_upload("unicode-names", case_sources(CASES["unicode-names"]))
    build = generate(sources)

    assert {"bilder/grüße.png", "bilder/日本.png", "bilder/résumé.png", "bilder/😀 smile.png"} <= (
        published(build)
    )
    assert {page["route"] for page in build.manifest["pages"]} == {"/", "/über"}


def sized_project(sizes: list[int]) -> GeneratedProjectBuild:
    """A build with files of these sizes, so that a boundary test does not need their content."""

    files = {f"public/{index}.bin": {"size_bytes": size} for index, size in enumerate(sizes)}
    return SimpleNamespace(unusable=None, manifest={"files": files})  # type: ignore[return-value]


MEBIBYTE = 1_048_576


@pytest.mark.parametrize(
    ("accepted", "refused", "limit"),
    [
        ([1] * 256, [1] * 257, "FILE_COUNT"),
        ([4 * MEBIBYTE], [4 * MEBIBYTE + 1], "FILE_SIZE"),
        ([4 * MEBIBYTE] * 4, [4 * MEBIBYTE] * 4 + [1], "TOTAL_SIZE"),
    ],
)
def test_each_limit_is_exact_and_named(accepted: list[int], refused: list[int], limit: str) -> None:
    settings = get_settings()
    _require_publishable(sized_project(accepted), settings)

    with pytest.raises(ReconstructionSourceRejectedError) as refusal:
        _require_publishable(sized_project(refused), settings)
    assert refusal.value.error_code == f"GENERATED_PROJECT_{limit}_LIMIT_EXCEEDED"
    assert "limit" in str(refusal.value)
    assert any(character.isdigit() for character in str(refusal.value))


@pytest.mark.parametrize("images", [130, 200])
def test_a_collection_within_the_limits_is_not_doubled(images: int) -> None:
    sources = {f"img/{index}.png": png(index + 1) for index in range(images)}
    sources["index.html"] = b"<h1>Gallery</h1>"
    build = generate(sources)

    assert len(published(build)) == images
    _require_publishable(build, get_settings())


def test_the_validation_transfer_has_the_same_limits(tmp_path: Any) -> None:
    limits = validation_limits(get_settings())
    files = tuple((f"src/{index}.ts", b"") for index in range(limits.max_files + 1))

    with pytest.raises(ValidationArchiveError, match="257 files, and the file count limit is 256"):
        build_validation_archive(
            tmp_path / "input.tar",
            execution_id=uuid4(),
            files=files,
            profile=ValidationProfile.GENERATED_PROJECT_BUILD,
            source_manifest_sha256="a" * 64,
            limits=limits,
        )


def test_the_isolated_toolchain_is_the_one_that_projects_pin() -> None:
    image = (REPOSITORY_ROOT / "infrastructure/docker/Dockerfile.validation-executor").read_text()
    runner = (REPOSITORY_ROOT / "backend/app/validation/runner.js").read_text("utf-8")
    for package, version in GENERATED_DEV_DEPENDENCIES.items():
        assert f"{package}@{version}" in image
        assert f'"{version}"' in runner
