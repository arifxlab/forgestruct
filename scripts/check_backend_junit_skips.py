from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

_COMPOSE_TEST = (
    "tests.integration.test_validation_compose_broker_integration::"
    "test_live_compose_broker_accepts_authenticated_fixed_profile"
)
_RUNTIME_TESTS = (
    "tests.integration.test_validation_runtime_integration::"
    "test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles",
    "tests.integration.test_validation_runtime_integration::"
    "test_real_docker_runtime_validates_generated_react_project_profiles",
    "tests.integration.test_validation_runtime_integration::"
    "test_real_docker_runtime_accepts_reconstructions_and_a_framed_repair",
    "tests.integration.test_validation_runtime_integration::"
    "test_real_docker_runtime_isolates_concurrent_workspaces",
    "tests.integration.test_validation_runtime_integration::"
    "test_real_runtime_through_authenticated_broker_api",
    "tests.integration.test_validation_runtime_integration::"
    "test_standalone_html_upload_reconstruct_validate_and_download_package",
)
_BACKUP_SET_RESTORE_TEST = (
    "tests.integration.test_database_backup_restore_integration::"
    "test_database_and_file_volumes_restore_as_one_backup_set"
)
_BACKUP_SET_RESTORE_SKIP_REASON = (
    "Set FORGESTRUCT_BACKUP_SET_RESTORE_TEST=1 for the dedicated Compose restore drill."
)
EXPECTED_INFRASTRUCTURE_TEST_IDS = frozenset((_COMPOSE_TEST, *_RUNTIME_TESTS))

_COMPOSE_ENV_REASON = (
    "Set FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER for the Compose broker smoke test."
)
_COMPOSE_UNAVAILABLE_PREFIX = "Configured Compose broker is unavailable: "
_RUNTIME_UNAVAILABLE_PREFIX = "Docker or the pinned validation image is unavailable: "


@dataclass(frozen=True)
class AccountabilityResult:
    skipped: int = 0
    passed: int = 0
    failed: int = 0
    approved_skip_categories: tuple[tuple[str, str], ...] = ()
    additional_approved_skip_categories: tuple[tuple[str, str], ...] = ()
    errors: tuple[str, ...] = ()


def _approved_reason_category(test_id: str, reason: str) -> str | None:
    if test_id == _BACKUP_SET_RESTORE_TEST:
        if reason == _BACKUP_SET_RESTORE_SKIP_REASON:
            return "dedicated-backup-restore-job-required"
        return None

    if test_id == _COMPOSE_TEST:
        if reason == _COMPOSE_ENV_REASON:
            return "broker-test-container-not-configured"
        if reason.startswith(_COMPOSE_UNAVAILABLE_PREFIX):
            exception_type = reason.removeprefix(_COMPOSE_UNAVAILABLE_PREFIX)
            if exception_type in {"DockerException", "NotFound"}:
                return "configured-broker-unavailable"
        return None

    if test_id in _RUNTIME_TESTS and reason.startswith(_RUNTIME_UNAVAILABLE_PREFIX):
        exception_type = reason.removeprefix(_RUNTIME_UNAVAILABLE_PREFIX)
        if exception_type in {"DockerException", "ImageNotFound"}:
            return "docker-or-pinned-image-unavailable"
    return None


def check_junit_report(path: Path, *, require_all_passed: bool = False) -> AccountabilityResult:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as error:
        return AccountabilityResult(errors=(f"Unable to read JUnit report: {error}",))

    cases_by_id: dict[str, list[ET.Element]] = defaultdict(list)
    errors: list[str] = []
    additional_approved_skips: list[tuple[str, str]] = []
    for case in root.iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        cases_by_id[test_id].append(case)
        skipped = case.find("skipped")
        if skipped is not None and test_id not in EXPECTED_INFRASTRUCTURE_TEST_IDS:
            reason = skipped.get("message", "").strip() or "".join(skipped.itertext()).strip()
            category = _approved_reason_category(test_id, reason)
            if category is None:
                errors.append(f"Unapproved skipped test: {test_id}")
            else:
                additional_approved_skips.append((test_id, category))

    skipped_count = 0
    passed_count = 0
    failed_count = 0
    approved_categories: list[tuple[str, str]] = []

    for test_id in sorted(EXPECTED_INFRASTRUCTURE_TEST_IDS):
        cases = cases_by_id.get(test_id, [])
        if not cases:
            errors.append(f"Missing expected test outcome: {test_id}")
            continue
        if len(cases) != 1:
            errors.append(f"Expected one test outcome for {test_id}, found {len(cases)}")
            continue

        case = cases[0]
        outcomes = [child for child in case if child.tag in {"skipped", "failure", "error"}]
        if len(outcomes) > 1:
            errors.append(f"Ambiguous JUnit outcome for {test_id}")
            continue
        if not outcomes:
            passed_count += 1
            continue

        outcome = outcomes[0]
        if outcome.tag in {"failure", "error"}:
            failed_count += 1
            continue

        skipped_count += 1
        reason = outcome.get("message", "").strip() or "".join(outcome.itertext()).strip()
        category = _approved_reason_category(test_id, reason)
        if category is None:
            errors.append(f"Unexpected skip reason for {test_id}: {reason or '(empty reason)'}")
        else:
            approved_categories.append((test_id, category))

    if require_all_passed and (
        passed_count != len(EXPECTED_INFRASTRUCTURE_TEST_IDS)
        or skipped_count != 0
        or failed_count != 0
    ):
        errors.append(
            "Dedicated-environment acceptance requires 7 passed, 0 skipped, and 0 failed; "
            f"observed {passed_count} passed, {skipped_count} skipped, and {failed_count} failed."
        )

    return AccountabilityResult(
        skipped=skipped_count,
        passed=passed_count,
        failed=failed_count,
        approved_skip_categories=tuple(approved_categories),
        additional_approved_skip_categories=tuple(additional_approved_skips),
        errors=tuple(errors),
    )


def render_summary(result: AccountabilityResult, *, require_all_passed: bool = False) -> str:
    status = "FAIL" if result.errors else "PASS"
    if not require_all_passed:
        acceptance_status = "PENDING"
        passed_note = "not dedicated-environment acceptance"
    elif result.errors:
        acceptance_status = "NOT ACCEPTED"
        passed_note = "must equal seven for dedicated-environment acceptance"
    else:
        acceptance_status = "PASS (7 passed, 0 skipped, 0 failed)"
        passed_note = "dedicated-environment acceptance criteria met"
    heading = (
        "## Dedicated validation acceptance"
        if require_all_passed
        else "## Backend skip accountability"
    )
    lines = [
        heading,
        "",
        "- Docker/broker infrastructure-dependent tests: **7**",
        f"- Infrastructure-dependent tests skipped: **{result.skipped} of 7**",
        f"- Approved skip reasons: **{len(result.approved_skip_categories)} of 7**",
        f"- Passed outcomes: **{result.passed} of 7** ({passed_note})",
        f"- Failed outcomes: **{result.failed} of 7**",
        "- Skipped outcomes counted as passes: **0**",
        f"- Dedicated-environment acceptance: **{acceptance_status}**",
        f"- Skip accountability check: **{status}**",
    ]
    if result.approved_skip_categories:
        lines.extend(("", "### Approved infrastructure skips"))
        lines.extend(
            f"- `{test_id}`: `{category}`" for test_id, category in result.approved_skip_categories
        )
    if result.additional_approved_skip_categories:
        lines.extend(("", "### Other approved environment-gated skips"))
        lines.extend(
            f"- `{test_id}`: `{category}`"
            for test_id, category in result.additional_approved_skip_categories
        )
    if result.errors:
        lines.extend(("", "### Accountability errors"))
        lines.extend(f"- {error.replace('`', '\\`')}" for error in result.errors)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate backend pytest JUnit skip outcomes.")
    parser.add_argument("junit_report", type=Path)
    parser.add_argument(
        "--require-all-passed",
        action="store_true",
        help="Fail unless all seven infrastructure-dependent tests ran and passed.",
    )
    args = parser.parse_args(argv)

    result = check_junit_report(args.junit_report, require_all_passed=args.require_all_passed)
    summary = render_summary(result, require_all_passed=args.require_all_passed)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with Path(summary_path).open("a", encoding="utf-8", newline="\n") as output:
                output.write(summary)
        except OSError as error:
            print(f"Unable to write GitHub Actions summary: {error}", file=sys.stderr)
            return 1

    sys.stdout.write(summary)
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
