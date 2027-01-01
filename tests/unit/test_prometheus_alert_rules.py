"""The alert rules may only use metrics that the API really exports.

promtool tests the rules themselves, but it accepts any metric name: a renamed metric would leave
an alert that can never fire.
"""

import re
from pathlib import Path

from backend.app.api import health
from backend.app.models.enums import WorkerType

PROMETHEUS = Path(__file__).resolve().parents[2] / "infrastructure" / "prometheus"
RULES = (PROMETHEUS / "rules" / "forgestruct-operations.rules.yml").read_text(encoding="utf-8")
RULE_TESTS = (PROMETHEUS / "tests" / "forgestruct-operations.test.yml").read_text(encoding="utf-8")
METRIC = r"forgestruct_[a-z0-9_]+"


def exported_metrics() -> dict[str, set[str]]:
    """Return the label names of every exported metric, with every optional age present."""

    queue = {field: 1 for _name, _help, field in health._BACKLOG_GAUGES}
    rolling = {
        "by_status": {"pending": 1},
        "retry_count": 0,
        "last_attempt_duration": {"average_seconds": 1.0, "sample_count": 1},
    }
    worker = {"active_worker_count": 1, "stale_worker_count": 0, "state_counts": {"ready": 1}}
    text = health._prometheus_metrics_text(
        {
            "window_days": 30,
            "registration_operations": rolling,
            "processing_operations": rolling,
            "operation_backlog": {
                kind.value: {"active_by_status": {"pending": 1}, **queue} for kind in WorkerType
            },
            "registration_staging_cleanup": {
                "pending_count": 0,
                "oldest_pending_age_seconds": None,
            },
            "discarded_registration_objects": 0,
            "volumes": {"storage": {"total_bytes": 1000, "free_bytes": 400, "reserve_bytes": 100}},
            "transfers": {"download": {"active": 0, "limit": 12}},
            "storage_reconciliation": {"last_run_age_seconds": None, "open_findings": {}},
            "worker_processes": {"by_type": {kind.value: worker for kind in WorkerType}},
        }
    )
    return {
        match[1]: set(re.findall(r'(\w+)="', match[2] or ""))
        for match in re.finditer(rf"^({METRIC})(\{{.*\}})? ", text, re.MULTILINE)
    }


def test_rules_and_their_tests_use_only_exported_metrics_and_labels() -> None:
    exported = exported_metrics()
    expressions = "\n".join(re.findall(r"^ +expr: (.+)$", RULES, re.MULTILINE))
    used = set(re.findall(METRIC, expressions))
    assert used and used <= set(exported)

    for name, labels in re.findall(rf"series: '({METRIC})\{{(.*)\}}'", RULE_TESTS):
        assert set(re.findall(r'(\w+)="', labels)) == exported[name]


def test_every_alert_is_tested_for_firing_and_for_recovery() -> None:
    alerts = re.findall(r"- alert: (\w+)", RULES)
    assert len(alerts) == len(set(alerts)) == RULES.count("expr: ")
    for alert in alerts:
        outcomes = re.findall(rf"alertname: {alert}\n +exp_alerts:(.*)", RULE_TESTS)
        assert "" in outcomes, f"{alert} is never expected to fire"
        assert outcomes[-1].strip() == "[]" or alert == "ForgeStructOperationsExhausted"
        assert " []" in outcomes
