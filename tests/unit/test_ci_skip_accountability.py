from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from scripts.check_backend_junit_skips import (
    EXPECTED_INFRASTRUCTURE_TEST_IDS,
    check_junit_report,
    main,
    render_summary,
)

_COMPOSE_REASON = (
    "Set FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER for the Compose broker smoke test."
)
_RUNTIME_REASON = "Docker or the pinned validation image is unavailable: ImageNotFound"


def _write_junit_report(tmp_path: Path, outcomes: dict[str, tuple[str, str | None]]) -> Path:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite")
    for test_id, (status, reason) in outcomes.items():
        classname, name = test_id.split("::", maxsplit=1)
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if status == "skipped":
            ET.SubElement(case, "skipped", message=reason or "")
        elif status == "failure":
            ET.SubElement(case, "failure", message=reason or "test failed")

    path = tmp_path / "junit.xml"
    path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    return path


def _expected_skips() -> dict[str, tuple[str, str]]:
    return {
        test_id: (
            "skipped",
            _COMPOSE_REASON if "compose_broker" in test_id else _RUNTIME_REASON,
        )
        for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS
    }


def test_accepts_the_seven_expected_infrastructure_skips(tmp_path: Path) -> None:
    result = check_junit_report(_write_junit_report(tmp_path, _expected_skips()))

    assert result.errors == ()
    assert result.skipped == 7
    assert len(result.approved_skip_categories) == 7
    summary = render_summary(result)
    assert "Infrastructure-dependent tests skipped: **7 of 7**" in summary
    assert "Skipped outcomes counted as passes: **0**" in summary
    assert "Dedicated-environment acceptance: **PENDING**" in summary


def test_rejects_an_unapproved_skipped_test(tmp_path: Path) -> None:
    outcomes = _expected_skips()
    outcomes["tests.unit.test_example::test_unexpected_skip"] = ("skipped", "not available")

    result = check_junit_report(_write_junit_report(tmp_path, outcomes))

    assert any("Unapproved skipped test" in error for error in result.errors)


def test_rejects_an_unexpected_reason_for_an_approved_test(tmp_path: Path) -> None:
    outcomes = _expected_skips()
    compose_test = next(test_id for test_id in outcomes if "compose_broker" in test_id)
    outcomes[compose_test] = ("skipped", "unexpected environment problem")

    result = check_junit_report(_write_junit_report(tmp_path, outcomes))

    assert any("Unexpected skip reason" in error for error in result.errors)
    assert result.skipped == 7
    assert len(result.approved_skip_categories) == 6


def test_rejects_a_missing_expected_test_outcome(tmp_path: Path) -> None:
    outcomes = _expected_skips()
    missing_test = next(iter(outcomes))
    del outcomes[missing_test]

    result = check_junit_report(_write_junit_report(tmp_path, outcomes))

    assert any(f"Missing expected test outcome: {missing_test}" in error for error in result.errors)


def test_failed_test_is_not_counted_as_a_skip(tmp_path: Path) -> None:
    outcomes = _expected_skips()
    failed_test = next(iter(outcomes))
    outcomes[failed_test] = ("failure", "assertion failed")

    result = check_junit_report(_write_junit_report(tmp_path, outcomes))

    assert result.skipped == 6
    assert result.failed == 1
    assert result.passed == 0
    assert "Infrastructure-dependent tests skipped: **6 of 7**" in render_summary(result)


def test_dedicated_acceptance_requires_and_accepts_all_seven_passes(tmp_path: Path) -> None:
    outcomes = {test_id: ("passed", None) for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS}

    result = check_junit_report(
        _write_junit_report(tmp_path, outcomes),
        require_all_passed=True,
    )

    assert result.errors == ()
    assert result.passed == 7
    assert result.skipped == 0
    assert result.failed == 0
    summary = render_summary(result, require_all_passed=True)
    assert "## Dedicated validation acceptance" in summary
    assert "Passed outcomes: **7 of 7** (dedicated-environment acceptance criteria met)" in summary
    assert "Dedicated-environment acceptance: **PASS (7 passed, 0 skipped, 0 failed)**" in summary


def test_dedicated_acceptance_rejects_an_approved_infrastructure_skip(tmp_path: Path) -> None:
    outcomes = {test_id: ("passed", None) for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS}
    compose_test = next(test_id for test_id in outcomes if "compose_broker" in test_id)
    outcomes[compose_test] = ("skipped", _COMPOSE_REASON)

    result = check_junit_report(
        _write_junit_report(tmp_path, outcomes),
        require_all_passed=True,
    )

    assert result.skipped == 1
    assert result.passed == 6
    assert result.failed == 0
    assert any("requires 7 passed, 0 skipped, and 0 failed" in error for error in result.errors)
    summary = render_summary(result, require_all_passed=True)
    assert "Infrastructure-dependent tests skipped: **1 of 7**" in summary
    assert "Skipped outcomes counted as passes: **0**" in summary
    assert "Dedicated-environment acceptance: **NOT ACCEPTED**" in summary


def test_dedicated_acceptance_rejects_a_failed_test(tmp_path: Path) -> None:
    outcomes = {test_id: ("passed", None) for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS}
    failed_test = next(iter(outcomes))
    outcomes[failed_test] = ("failure", "assertion failed")

    result = check_junit_report(
        _write_junit_report(tmp_path, outcomes),
        require_all_passed=True,
    )

    assert result.skipped == 0
    assert result.passed == 6
    assert result.failed == 1
    assert any("requires 7 passed, 0 skipped, and 0 failed" in error for error in result.errors)


def test_dedicated_acceptance_cli_reports_seven_passes(tmp_path: Path, monkeypatch, capsys) -> None:
    outcomes = {test_id: ("passed", None) for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS}
    report = _write_junit_report(tmp_path, outcomes)
    summary_path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))

    assert main(["--require-all-passed", str(report)]) == 0

    output = capsys.readouterr().out
    assert "Dedicated-environment acceptance: **PASS (7 passed, 0 skipped, 0 failed)**" in output
    assert summary_path.read_text(encoding="utf-8") == output


def test_dedicated_acceptance_cli_fails_on_an_approved_skip(tmp_path: Path, monkeypatch) -> None:
    outcomes = {test_id: ("passed", None) for test_id in EXPECTED_INFRASTRUCTURE_TEST_IDS}
    compose_test = next(test_id for test_id in outcomes if "compose_broker" in test_id)
    outcomes[compose_test] = ("skipped", _COMPOSE_REASON)
    report = _write_junit_report(tmp_path, outcomes)
    summary_path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))

    assert main(["--require-all-passed", str(report)]) == 1

    summary = summary_path.read_text(encoding="utf-8")
    assert "Infrastructure-dependent tests skipped: **1 of 7**" in summary
    assert "Dedicated-environment acceptance: **NOT ACCEPTED**" in summary
