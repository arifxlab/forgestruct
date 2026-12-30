# M7 Exit Criteria — Asynchronous Processing Infrastructure

## Definition

M7 runs long work outside the request, in PostgreSQL-backed queues that survive a crash, a paused worker, and a restart. It also gives operators the measurements, the alert definitions, and the audit trail they need to run those queues. [`ROADMAP.md`](ROADMAP.md#12-m7--asynchronous-processing-infrastructure) is the authority for this definition.

### Scope boundary

| In M7 | In M11 |
|---|---|
| Metrics and what they mean | Running Prometheus and restricting the endpoint at the ingress |
| Alert rules, thresholds, and their tests | Alert delivery, on-call routing, and long-term metric storage |
| The metrics endpoint stays limited to platform operators | A credential that can only scrape metrics, and its distribution |

General task priorities, a generic scheduler, and new concurrency frameworks are not part of the original scope. Claiming in creation order and the limits of each parser are unchanged.

## Verdict rule

- A criterion is **PASS** when every listed test passes in CI on the commit under review. A skipped, missing, or failing test makes it **FAIL**.
- M7 is **PASS** when all criteria pass, the change is reviewed independently and merged to `main`, CI passes on the merge commit, and the milestone is accepted.

## Criteria

Services are in `backend/app/services/`, and tests are in `tests/integration/`, unless a path is given. All integration tests use PostgreSQL.

| # | Requirement | Implementation | Tests |
|---|---|---|---|
| 1 | **Claims and leases.** One worker claims an operation at a time. Only the current owner can renew a lease. An expired lease can be claimed again; a valid one cannot, even if its worker's heartbeat is stale. | `processing_operation_claim.py`, `processing_operation_lease.py`, `file_registration_claim.py`, `file_registration_lease.py` | `test_concurrent_workers_claim_distinct_operations`, `test_expired_lease_is_reclaimed_with_new_generation` in `test_processing_operation_claim_integration.py`; `test_current_worker_can_renew_its_lease`, `test_stale_generation_cannot_renew_reclaimed_lease`, `test_expired_lease_cannot_be_renewed` in `test_processing_operation_lease_integration.py` and `test_file_registration_lease_integration.py`; `test_does_not_claim_processing_operation_with_unexpired_lease` in `test_file_registration_claim_integration.py`; `test_stale_heartbeat_alone_never_releases_an_operation` in `test_paused_worker_fencing_integration.py` |
| 2 | **Fencing.** Each takeover advances the lease generation. A worker that resumes after a takeover cannot complete or fail the operation, fail the stage or job, publish a second result, or delete or overwrite what the newer attempt stored. It may still remove unpublished objects of its own or an earlier attempt; see [Fencing boundaries](#fencing-boundaries). | `processing_operation_completion.py`, `processing_operation_failure.py`, `xlsx_csv_transformation_completion.py`, `reconstruction_workflow.py`, `reconstruction_generation_service.py`, `reconstruction_packaging_service.py` | `test_stale_success_cannot_complete_after_lease_reclaim`, `test_stale_failure_cannot_fail_after_lease_reclaim` in `test_processing_operation_worker_concurrency_integration.py`; `test_paused_generation_worker_cannot_delete_the_newer_attempts_objects`, `test_paused_packaging_worker_cannot_delete_the_newer_attempts_package`, `test_new_generation_attempt_still_removes_an_abandoned_attempts_objects`, `test_paused_transformation_worker_cannot_publish_after_the_newer_one_succeeded`, `test_takeover_between_the_ownership_check_and_the_delete_is_harmless`, `test_old_worker_failure_cannot_fail_the_job_that_a_newer_worker_claimed`, `test_takeover_between_the_two_failure_records_keeps_the_job_running` in `test_paused_worker_fencing_integration.py`; `test_verdict_from_a_worker_that_lost_its_lease_is_ignored` in `test_registration_quarantine_integration.py` |
| 3 | **Retries and exhaustion.** A transient failure schedules a delayed retry. After the last attempt the operation waits for a person and is not claimed again. A restarted worker continues interrupted work. | `processing_operation_failure.py`, `processing_operation_claim.py` | `test_retryable_failure_schedules_retry_and_preserves_attempt_count`, `test_claim_and_failure_share_the_processing_attempt_limit` in `test_processing_operation_failure_integration.py`; `test_expired_max_attempt_lease_needs_attention` in `test_processing_operation_claim_integration.py`; `test_worker_retries_transient_extraction_failure_to_configured_limit`, `test_worker_process_restart_reclaims_expired_lease` in `test_processing_operation_worker_failure_integration.py` |
| 4 | **Hung and stale workers.** Operators see how long the oldest attempt has run and which attempts are held by a worker without a heartbeat. These are diagnostics and never change ownership. | `operation_backlog_metrics.py`, `processing_worker_registry.py` | `test_old_active_attempts_and_expired_leases_are_visible`, `test_attempt_without_a_live_worker_is_reported_but_stays_leased` in `test_operation_backlog_metrics_integration.py`; `test_expired_worker_heartbeat_is_reported_stale` in `test_processing_worker_registry_integration.py` |
| 5 | **Audit trail.** Every manual retry and recovery stores who, when, why, and the state before and after, in the transaction that changes the operation. The reason is mandatory: the API, the service, and a database constraint each refuse a missing or blank one by the same list of characters, and the API and service refuse one over 500 characters. See [Blank reasons](#blank-reasons). Automatic recovery is recorded as the system's. The database rejects changes to the history, and it outlives the operation, file, project, and user. | `processing_operation_events.py`, `processing_operations_admin.py`, `processing_operation_claim.py`, migrations `b6e2c94d1f70` and `d3a81f5c2e47` | All of `test_processing_operation_events_integration.py` and `test_operator_reason_constraint_integration.py`; `test_modernization_stale_worker_rejected_after_newer_attempt_claimed` in `test_reconstruction_workflow_integration.py` |
| 6 | **Metrics.** The backlog, the oldest pending operation, the oldest due retry, the age of active attempts, expired leases, and exhausted attempts include every unfinished operation, however old. Labels are limited to fixed types and states and never contain an ID. The endpoints stay limited to platform operators. | `operation_backlog_metrics.py`, `backend/app/api/health.py` | All of `test_operation_backlog_metrics_integration.py`; `test_prometheus_metrics_renderer_emits_bounded_rolling_series` in `tests/unit/test_health.py`; `test_authentication_roles_and_cross_tenant_resource_isolation` in `test_auth_authorization_integration.py` |
| 7 | **Alert rules.** Version-controlled rules cover an unavailable worker type, an overdue backlog, stale active attempts, expired leases, exhausted operations, and missing metrics. Tests prove each threshold, hold time, firing, and recovery. | `infrastructure/prometheus/rules/forgestruct-operations.rules.yml` | `infrastructure/prometheus/tests/forgestruct-operations.test.yml`, run by `promtool test rules` in the `backend` CI job; `tests/unit/test_prometheus_alert_rules.py` |

## Fencing boundaries

A timeout stops a parser that runs in its own process. It cannot stop a thread, and nothing can stop a paused worker from resuming. What a stale worker may do is therefore limited as follows.

**Authority.** PostgreSQL alone decides who owns an operation: the operation is `processing`, and the lease generation, the lease owner, and an unexpired lease by the database clock all match. A newer worker owns the operation from the moment its claim commits, before it first touches the reconstruction stage. A stale heartbeat is a diagnostic. It never permits a requeue by itself; only an expired lease does.

**Forbidden to a stale worker.** Each of these is written in a transaction that first locks the rows and proves the current lease, so it is refused after a takeover or an expiry:

- completing, failing, or renewing the operation
- publishing a result, or moving a write intent to `writing` or `published`
- recording that a generation, validation, or packaging stage failed, or failing its job, which would also cancel the newer worker's operation

**Stored objects.** A database lock ends with its transaction, so it does not protect a storage deletion that happens afterwards. Before it deletes an older attempt's object, a worker proves that it still owns the stage, but a newer worker can take over between that proof and the deletion. This is harmless because of the storage keys, not because of a lock:

- Generation and packaging derive their keys from the attempt number, which only increases. An object that was obsolete when the proof passed can never belong to a newer attempt.
- A published object is never deleted by this cleanup.
- A transformation uses one storage key and accepts an existing object only if its content is identical.

**Permitted after a takeover.** A stale worker may finish deleting an obsolete, unpublished object of an earlier attempt when its proof had already passed, and may delete unpublished objects of its own attempt. It then marks the write intent of that same object `purged`. This record is deliberately not fenced, because the object is gone whoever deleted it. It touches no other row, and repeating it changes nothing. A stale worker may not start on any further object of another attempt. Whatever it leaves behind is removed by the next attempt.

## Blank reasons

A reason is blank when it is missing, empty, or made only of these characters:

- U+0009 to U+000D (tab, line feed, vertical tab, form feed, carriage return), U+0020 (space), and U+0085 (next line)
- U+001C to U+001F (the ASCII separators)
- U+00A0 (no-break space), U+1680, U+2000 to U+200A, U+202F, U+205F, and U+3000 (the other Unicode space separators)
- U+2028 and U+2029 (line and paragraph separator)

This is every character with the Unicode property White_Space, plus the four ASCII separators. The list is `REASON_WHITESPACE` in `backend/app/models/processing_operation_event.py`. The service trims a reason by this list, and the database constraint spells out the same characters. It uses no character class such as `[[:space:]]`, whose meaning depends on the locale of the database. The tests insert each character into databases with the locales `C` and `en_US.utf8`.

Invisible characters that Unicode does not define as white space, such as U+200B (zero-width space), count as text.

Migration `d3a81f5c2e47` installs this rule on a fresh database and on one that already ran `b6e2c94d1f70` in either of its earlier forms. It changes and removes no event. Every new event must follow the rule. If a database already holds operator events with a blank reason, they stay as they are, and PostgreSQL then marks the constraint as `NOT VALID`.

## Known limits

- An operation without attempts left has no reset. It stays in `needs_attention` and counts in `forgestruct_operations_exhausted`. The alert therefore fires for 24 hours after the latest one.
- Operators can retry and recover operations that belong to a file. Operations that belong to a project return `409`; workers reclaim their expired leases.
- The history covers retries, recoveries, lease reclaims, and operations found without attempts left. An ordinary failure, including one on the last attempt, is stored on the operation itself and not as an event.
- Registration decisions by people are in `registration_events`. Automatic lease reclaims of registrations are not recorded as events.
- Retries and recoveries from before migration `b6e2c94d1f70` were not recorded and cannot be reconstructed.
- The history has no retention limit. The triggers protect it from the application and from mistakes, not from someone who holds the application's database credentials: that role owns the table and can disable them. Its downgrade locks the table, waits for events that are being written, and refuses to run while any exist. Stop the API and the workers first, because this version cannot run without the table. The downgrade of `d3a81f5c2e47` alone keeps the events and the reason rule.
- The metrics are measured on request. Nothing in this repository collects them.

## Evidence

A commit cannot contain the result of its own CI run. The pull request that adds this file names its head commit, the CI run, and the test totals.
