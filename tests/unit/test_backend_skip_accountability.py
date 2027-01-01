from pathlib import Path
from xml.etree import ElementTree as ET

from scripts.check_backend_junit_skips import (
    _BACKUP_SET_RESTORE_SKIP_REASON,
    _BACKUP_SET_RESTORE_TEST,
    EXPECTED_INFRASTRUCTURE_TEST_IDS,
    check_junit_report,
)


def _write_junit_report(path: Path, backup_skip_reason: str) -> None:
    root = ET.Element("testsuites")
    suite = ET.SubElement(root, "testsuite")
    for test_id in sorted(EXPECTED_INFRASTRUCTURE_TEST_IDS):
        class_name, test_name = test_id.split("::", maxsplit=1)
        ET.SubElement(suite, "testcase", classname=class_name, name=test_name)
    class_name, test_name = _BACKUP_SET_RESTORE_TEST.split("::", maxsplit=1)
    case = ET.SubElement(suite, "testcase", classname=class_name, name=test_name)
    ET.SubElement(case, "skipped", message=backup_skip_reason)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def test_backup_restore_skip_is_approved_without_changing_seven_test_gate(tmp_path) -> None:
    report = tmp_path / "junit.xml"
    _write_junit_report(report, _BACKUP_SET_RESTORE_SKIP_REASON)

    result = check_junit_report(report, require_all_passed=True)

    assert result.errors == ()
    assert result.passed == 7
    assert result.skipped == 0
    assert result.additional_approved_skip_categories == (
        (
            _BACKUP_SET_RESTORE_TEST,
            "dedicated-backup-restore-job-required",
        ),
    )


def test_backup_restore_skip_requires_the_exact_dedicated_job_reason(tmp_path) -> None:
    report = tmp_path / "junit.xml"
    _write_junit_report(report, "Docker is unavailable.")

    result = check_junit_report(report)

    assert any(
        error == f"Unapproved skipped test: {_BACKUP_SET_RESTORE_TEST}" for error in result.errors
    )
