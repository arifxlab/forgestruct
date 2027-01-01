"""How source pages become React modules, and which pages must stay inert source frames."""

from dataclasses import replace
from typing import Any

import pytest
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation import (
    GeneratedProjectBuild,
    build_generated_project,
)
from tests.unit.test_reconstruction_generation import _generation_inputs


def _build(source_files: dict[str, bytes], *, strategy: str = "faithful") -> GeneratedProjectBuild:
    lineage, report, plan = _generation_inputs()
    plan_lineage: Any = plan["lineage"]
    plan_lineage["strategy"] = strategy
    plan["pages"] = []
    lineage = replace(lineage, strategy=strategy, plan_sha256=canonical_artifact_sha256(plan))
    return build_generated_project(source_files, lineage, report, plan)


def _page(result: GeneratedProjectBuild, stem: str = "index") -> str:
    path = next(path for path in result.files if path.startswith(f"src/pages/{stem}-"))
    return result.files[path].decode("utf-8")


def _rendering(result: GeneratedProjectBuild, source_path: str = "index.html") -> dict[str, Any]:
    return next(page for page in result.manifest["pages"] if page["source_path"] == source_path)


def test_typed_attributes_use_the_types_that_react_declares() -> None:
    page = _page(
        _build(
            {
                "index.html": b'<table><tr><td colspan="2">a</td></tr></table>'
                b'<textarea rows="3" maxlength="20">hi</textarea>'
                b'<button disabled="disabled" tabindex="0">x</button>'
            }
        )
    )

    assert "colSpan={2}" in page
    assert "rows={3}" in page
    assert "maxLength={20}" in page
    assert "tabIndex={0}" in page
    assert "<button disabled" in page
    assert 'disabled={"disabled"}' not in page
    # The browser inserts the missing body, so selectors and scripts written against it still work.
    assert "<table><tbody><tr>" in page


def test_form_controls_stay_editable() -> None:
    page = _page(
        _build(
            {
                "index.html": b'<input value="A" checked><textarea>note</textarea>'
                b'<select><option value="1">1</option>'
                b'<option value="2" selected>2</option></select>'
            }
        )
    )

    assert 'defaultValue={"A"}' in page
    assert "defaultChecked" in page
    assert 'defaultValue={"note"}' in page
    assert '<select defaultValue={"2"}>' in page
    assert ' value={"A"}' not in page


def test_attributes_and_elements_without_a_react_type_are_set_natively() -> None:
    page = _page(
        _build(
            {
                "index.html": b'<center><font color="red">old</font></center>'
                b'<my-widget kind="a">x</my-widget><p contenteditable="true">e</p>'
            }
        )
    )

    assert 'createElement("font", { ref: sourceAttributes({"color":"red"}) }' in page
    assert 'createElement("my-widget", { ref: sourceAttributes({"kind":"a"}) }' in page
    assert 'ref={sourceAttributes({"contenteditable":"true"})}' in page


def test_svg_names_keep_the_case_that_svg_requires() -> None:
    page = _page(
        _build(
            {
                "index.html": b'<svg viewBox="0 0 10 10"><linearGradient id="g">'
                b'<stop offset="0" stop-color="red"/></linearGradient></svg>'
            }
        )
    )

    assert 'viewBox={"0 0 10 10"}' in page
    assert "<linearGradient" in page
    assert "viewbox" not in page and "lineargradient" not in page


def test_optional_end_tags_close_as_they_do_in_a_browser() -> None:
    page = _page(_build({"index.html": b"<ul><li>a<li>b</ul><p>one<p>two"}))

    assert '<ul><li>{"a"}</li><li>{"b"}</li></ul>' in page
    assert '<p>{"one"}</p><p>{"two"}</p>' in page


def test_scripted_page_is_rendered_by_react_and_runs_its_original_scripts_in_order() -> None:
    script = b"document.querySelector('#menu').addEventListener('click',()=>{});"
    result = _build(
        {
            "index.html": b'<button id="menu" onclick="hit()">Menu</button>'
            b"<script>let hits=0;function hit(){hits++}</script>"
            b'<script src="scripts/menu.js"></script>',
            "scripts/menu.js": script,
        }
    )
    page = _page(result)

    assert _rendering(result)["rendering"] == "react_markup"
    assert "SourcePageFrame" not in page
    assert '<button id={"menu"}' in page
    assert 'ref={sourceAttributes({"onclick":"hit()"})}' in page
    inline = page.index("/page-scripts/")
    external = page.index("/source/scripts/menu.js")
    assert inline < external
    inline_path = next(path for path in result.files if path.startswith("public/page-scripts/"))
    assert result.files[inline_path] == b"let hits=0;function hit(){hits++}"
    assert result.files["public/source/scripts/menu.js"] == script
    assert "SOURCE_SCRIPTS_RUN_UNMODIFIED_IN_RECONSTRUCTION" in result.manifest["limitations"]


def test_document_level_source_details_are_preserved() -> None:
    page = _page(
        _build(
            {
                "index.html": b'<!doctype html><html lang="fr" class="no-js"><head><title>T</title>'
                b'<meta name="description" content="Bonjour">'
                b"<style>.a{background:url(a.svg)}</style>"
                b'</head><body class="dark" onload="init()"><p class="a">x</p></body></html>',
                "a.svg": b"<svg/>",
            }
        )
    )

    assert '"lang":"fr"' in page
    assert '"class":"dark"' in page
    assert '"onload":"init()"' in page
    assert '"content":"Bonjour"' in page
    assert "url(/source/a.svg)" in page


@pytest.mark.parametrize(
    ("markup", "extra", "reason"),
    [
        (b"<main>a</main><script>document.write('x')</script>", {}, "DOCUMENT_WRITE"),
        (
            b'<main>a</main><script src="w.js"></script>',
            {"w.js": b"document.writeln('x')"},
            "DOCUMENT_WRITE",
        ),
        (b"<base href='/x/'><main>a</main>", {}, "DOCUMENT_BASE"),
        (b"<b><i>mis</b>nested</i>", {}, "MISNESTED_MARKUP"),
        (
            b"<main>a</main><script type='module'>import './x.js'</script>",
            {"x.js": b""},
            "INLINE_MODULE_IMPORT",
        ),
        (b"\xff\xfe", {}, "UNDECODABLE_MARKUP"),
    ],
)
def test_unsupported_pages_stay_in_an_inert_frame_with_a_reason(
    markup: bytes, extra: dict[str, bytes], reason: str
) -> None:
    result = _build({"index.html": markup, **extra})

    assert _rendering(result)["rendering"] == "source_document_frame"
    assert _rendering(result)["reason"] == reason
    frame = result.files["src/components/SourcePageFrame.tsx"]
    assert b'sandbox=""' in frame and b"allow-scripts" not in frame
    assert (
        "DYNAMIC_SOURCE_PAGES_PRESERVED_IN_SOURCE_DOCUMENT_FRAMES" in result.manifest["limitations"]
    )


def test_a_home_page_alone_is_not_reported_as_a_path_collision() -> None:
    result = _build({"index.html": b"<!doctype html><main>ok</main>"})

    assert "SOURCE_ROOT_PATH_COLLISION" not in result.manifest["limitations"]


REACT_SOURCE = {
    "index.html": b'<!doctype html><html lang="de"><head><title>Counter</title></head><body>'
    b'<div id="root"></div><script type="module" src="/src/main.tsx"></script></body></html>',
    "package.json": b'{"scripts":{"postinstall":"unsafe"},"dependencies":{"react":"18"}}',
    "src/main.tsx": b"import { createRoot } from 'react-dom/client';\nimport App from './App';\n"
    b"createRoot(document.getElementById('root')!).render(<App/>);",
    "src/App.tsx": b"import { useState } from 'react';\nimport './app.css';\n"
    b"export default function App(){const [n,s]=useState(0);"
    b"return <button onClick={()=>s(n+1)}>{n}</button>}",
    "src/app.css": b"button{color:red}",
}


def test_react_source_project_keeps_its_own_modules_under_a_trusted_configuration() -> None:
    result = _build(REACT_SOURCE)

    for path in ("src/main.tsx", "src/App.tsx", "src/app.css"):
        assert result.files[path] == REACT_SOURCE[path]
    index = result.files["index.html"].decode()
    assert '<html lang="de">' in index
    assert "<title>Counter</title>" in index
    assert 'src="/src/main.tsx"' in index
    assert b"unsafe" not in result.files["package.json"]
    assert _rendering(result)["rendering"] == "react_source"
    assert not any(path.startswith("src/pages/") for path in result.files)


def test_react_source_project_with_other_packages_says_that_it_cannot_be_rebuilt() -> None:
    result = _build({**REACT_SOURCE, "src/App.tsx": b"import axios from 'axios';export default 1"})

    assert "src/App.tsx" in result.files
    assert b"axios" not in result.files["src/App.tsx"]
    assert "SOURCE_APPLICATION_USES_UNSUPPORTED_MODULES" in result.manifest["limitations"]
    assert _rendering(result)["rendering"] == "source_document_frame"


SHARED_SITE = {
    "index.html": b"<!doctype html><header><b>Site</b></header><main>Home</main>",
    "about.html": b"<!doctype html><header><b>Site</b></header><main>About</main>",
}


def test_modernization_shares_repeated_regions_and_records_each_change() -> None:
    result = _build(SHARED_SITE, strategy="modernization")

    shared = [path for path in result.files if path.startswith("src/components/HeaderRegion")]
    assert len(shared) == 1
    assert b"Site" in result.files[shared[0]]
    for stem in ("index", "about"):
        assert "<HeaderRegion" in _page(result, stem)
        assert "Site" not in _page(result, stem)
    assert b"lazy(" in result.files["src/App.tsx"]
    changes = result.manifest["modernization_changes"]
    assert {change["change"] for change in changes} == {
        "shared_region_component",
        "lazy_page_loading",
    }
    assert all(change["rationale"] and change["source_paths"] for change in changes)


def test_faithful_output_has_no_modernization_changes() -> None:
    result = _build(SHARED_SITE)

    assert "modernization_changes" not in result.manifest
    assert b"lazy(" not in result.files["src/App.tsx"]
    assert "Site" in _page(result)


@pytest.mark.parametrize("source", [{"index.html": b"<main>Hallo</main>"}, REACT_SOURCE])
def test_a_language_is_declared_only_when_the_source_declares_one(source: dict[str, bytes]) -> None:
    files = {**source, "index.html": source["index.html"].replace(b' lang="de"', b"")}

    assert b"<html>" in _build(files).files["index.html"]
