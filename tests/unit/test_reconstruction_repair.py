from __future__ import annotations

import pytest
from backend.app.ai.contracts import AIRepairEdit, AIRepairProposal
from backend.app.services.reconstruction_repair import (
    AIRepairRejected,
    apply_repair_proposal,
    pages_to_frame,
)

PAGE = """import { useState } from "react";

export default function Page() {
  const [count, setCount] = useState<string>(0);
  return <button onClick={() => setCount(count + 1)}>{count}</button>;
}
"""
FILES = {"src/pages/home.tsx": PAGE}


def _proposal(find: str, replace: str, path: str = "src/pages/home.tsx") -> AIRepairProposal:
    return AIRepairProposal(
        edits=[AIRepairEdit(path=path, find=find, replace=replace)], explanation="Fix the type."
    )


def test_a_small_edit_of_a_file_with_findings_is_applied() -> None:
    changed = apply_repair_proposal(FILES, _proposal("useState<string>", "useState<number>"))

    assert changed == {
        "src/pages/home.tsx": PAGE.replace("useState<string>", "useState<number>").encode()
    }


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (("useState", "useMemo"), "ai_repair_edit_ambiguous"),
        (("not in the file", "x"), "ai_repair_edit_ambiguous"),
        (("useState<string>", "useState<string>"), "ai_repair_no_change"),
        (("  const [count", "  // @ts-ignore\n  const [count"), "ai_repair_unsafe_content"),
        (("useState<string>(0)", "useState(0 as any)"), "ai_repair_unsafe_content"),
        (("setCount(count + 1)", 'fetch("/x")'), "ai_repair_unsafe_content"),
        (("setCount(count + 1)", "eval(count)"), "ai_repair_unsafe_content"),
        (("setCount(count + 1)", 'open("https://example.com")'), "ai_repair_unsafe_content"),
        (("<button ", "<button dangerouslySetInnerHTML={{}} "), "ai_repair_unsafe_content"),
        (('from "react";', 'from "react";\nimport x from "left-pad";'), "ai_repair_new_import"),
        (("useState<string>", "useState<[REDACTED]>"), "ai_repair_unsafe_content"),
        ((PAGE[40:], "}"), "ai_repair_removes_too_much"),
    ],
)
def test_an_unsafe_or_unclear_edit_is_rejected(edit: tuple[str, str], code: str) -> None:
    with pytest.raises(AIRepairRejected) as error:
        apply_repair_proposal(FILES, _proposal(*edit))

    assert error.value.reason_code == code


@pytest.mark.parametrize("path", ["package.json", "src/pages/other.tsx", "../src/pages/home.tsx"])
def test_only_the_files_that_were_sent_can_change(path: str) -> None:
    with pytest.raises(AIRepairRejected) as error:
        apply_repair_proposal(FILES, _proposal("string", "number", path))

    assert error.value.reason_code == "ai_repair_path_not_allowed"


def test_findings_select_only_the_pages_that_failed() -> None:
    manifest = {
        "pages": [
            {
                "source_path": "index.html",
                "output_path": "src/pages/a.tsx",
                "rendering": "react_markup",
            },
            {
                "source_path": "b.html",
                "output_path": "src/pages/b.tsx",
                "rendering": "react_markup",
            },
            {
                "source_path": "c.html",
                "output_path": "src/pages/c.tsx",
                "rendering": "source_document_frame",
                "reason": "REPAIRED_AFTER_FAILED_VALIDATION",
            },
        ],
        "modernization_changes": [
            {
                "change": "shared_region_component",
                "output_path": "src/components/HeaderRegion.tsx",
                "source_paths": ["index.html", "b.html"],
            }
        ],
    }

    assert pages_to_frame(manifest, ["src/pages/b.tsx:1:2: wrong type"]) == {"b.html", "c.html"}
    assert pages_to_frame(manifest, ["src/components/HeaderRegion.tsx:1:1: wrong"]) == {
        "index.html",
        "b.html",
        "c.html",
    }
    assert pages_to_frame(manifest, ["vite.config.ts:1:1: wrong"]) is None
    assert pages_to_frame(manifest, ["src/pages/c.tsx:1:1: wrong"]) is None


def test_a_failed_source_application_is_framed_as_a_whole() -> None:
    manifest = {
        "pages": [
            {
                "source_path": "index.html",
                "output_path": "src/main.tsx",
                "rendering": "react_source",
            }
        ]
    }

    assert pages_to_frame(manifest, ["src/App.tsx:3:1: wrong type"]) == {"index.html"}
