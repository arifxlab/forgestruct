# M2 Exit Criteria — File Management Foundation

## Scope

M2 covers how files enter ForgeStruct, how they are registered, stored, identified, scanned, recovered, retrieved, and deleted, and the web pages for this. Malware scanning with quarantine and multi-file and folder acquisition are mandatory parts of M2.

Outside M2: additional storage backends, automatic repair of missing files, rescanning after signature updates, resumable uploads, OCR and conversions, global rate limiting, and production supervision and alert delivery.

## Verdict rule

- A criterion is **PASS** when every listed test passes in CI on the commit under review. A skipped, missing, or failing test makes it **FAIL**.
- M2 is **PASS** when all criteria pass, the change is merged to `main`, and the milestone is accepted.

## Criteria

Integration tests are in `tests/integration/`, unit tests in `tests/unit/`, and services in `backend/app/services/`.

| # | Requirement | Implementation | Tests |
|---|---|---|---|
| 1 | **Quota lifecycle.** Quotas are enforced when a file is admitted. An accepted file completes after the quota is lowered, or while usage is over quota or unknown. New uploads stay blocked meanwhile. Reservations are not bypassed, counted twice, or released early. | `storage_write_intents.py`, `staging_quota.py`, `file_registration_admission.py` | `test_registration_quota_lifecycle_integration.py`; quota and concurrency tests in `test_file_registration_admission_integration.py` |
| 2 | **Integrity at publication.** Identity, size, and hash are still checked. Changed content is rejected. | `file_registration_worker.py`, `storage_write_intents.py` | `test_accepted_file_with_changed_content_is_still_rejected`, `test_file_registration_worker_integration.py` |
| 3 | **Recovery.** Stopped registrations are retried or discarded explicitly, by permitted users only, with a record of who, when, and why. | `registration_recovery.py`, `api/registration_recovery.py` | `test_registration_recovery_integration.py` |
| 4 | **Fencing and idempotency.** A worker from an earlier attempt cannot finish or judge a registration. A repeated request returns the same registration. | `file_registration_claim.py`, `file_registration_completion.py`, `registration_inspection.py` | `test_worker_from_before_the_recovery_cannot_finalize`, `test_verdict_from_a_worker_that_lost_its_lease_is_ignored`, `test_concurrent_decisions_have_one_winner`, `test_file_registration_lease_integration.py`, `test_file_registration_completion_integration.py` |
| 5 | **Crashes and unknown commit outcomes.** Content is neither lost nor registered twice, and interrupted cleanup is finished. | `registration_staging_recovery.py`, `file_registration_admission.py` | `test_file_registration_commit_outcome_integration.py` |
| 6 | **Staging cleanup.** Interrupted uploads and discarded content are deleted. Slow or owned content is not: a running upload renews its activity, and a finished write is recorded before its gate is released. Failed deletions are visible and retried. | `registration_storage_cleanup.py`, `storage_write_intents.py`, `staging/local.py` | `test_cleanup_waiting_for_a_slow_upload_cannot_delete_it_afterwards`, `test_live_upload_keeps_renewing_its_activity`, `test_upload_interrupted_by_a_crash_is_removed_after_its_age`, `test_failed_deletion_after_discard_is_retried_later`, `test_discard_also_deletes_a_leftover_incoming_link` |
| 7 | **Reconciliation.** Orphans are recorded first and deleted only when old and still unowned. Missing files are reported until they are back. | `storage_findings.py`, `scripts/storage_write_intent_inventory.py` | `test_storage_consistency_integration.py`, `test_storage_orphan_cleanup_integration.py`; the browser CI job deletes a planted orphan |
| 8 | **Format identification.** The format, media type, category, and a mismatch with the extension come from the content. | `file_classification.py` | `test_file_classification.py`, `test_file_format_detection.py` |
| 9 | **Malware scanning.** Nothing is published without an exact clean verdict on the registered bytes. An outage only delays a file, and an incomplete scan is not clean. | `backend/app/scanning/`, `file_registration_worker.py`, `infrastructure/clamav/clamd.conf` | `test_malware_scanner.py`, `test_registration_quarantine_integration.py`; the browser CI job runs `scripts/verify_malware_scanner.py` against real ClamAV |
| 10 | **Quarantine.** Infected files are never downloadable or processed. Only a clean scan releases them. **By hand**, only workspace owners and admins and platform operators can scan again or discard. **Automatically**, the registration worker deletes a quarantined upload once `QUARANTINE_RETENTION_DAYS` (30 by default) have passed since its scan, and records this without a user. Older files can be inspected; if infected, they stay blocked until someone deletes them. | `registration_inspection.py`, `registration_recovery.py`, `registration_storage_cleanup.py`, `file_inspection_backfill.py`, database constraints | `test_only_managers_decide_about_quarantined_content` (by hand), `test_quarantine_expires_after_its_retention` (automatic), and the rest of `test_registration_quarantine_integration.py`; EICAR upload in the browser journey |
| 11 | **Multi-file and folder acquisition.** Relative paths are kept, unsafe ones rejected, batch limits hold under concurrency, and every file has its own outcome. | `ingestion_batches.py`, `api/ingestion_batches.py` | `test_ingestion_batches_integration.py`; folder upload in the browser journey |
| 12 | **Web pages** for upload, batches, inventory, original download, recovery, quarantine, and storage findings. | `apps/web/src/features/files/`, `apps/web/src/features/operations/storage-panels.tsx` | `registration-workflows.test.tsx`, `project-files-page.test.tsx`, `e2e/authenticated-workflow.spec.ts` |
| 13 | **Authorization, limits, and original files.** Other workspaces get `404`, viewers cannot write, oversized uploads are refused, and originals stay unchanged. | API dependencies, `api/file_registration.py` | `test_auth_authorization_integration.py`, `test_file_content.py`, `test_file_registration_api.py`, `test_only_project_writers_and_operators_can_act`, `test_findings_are_for_platform_operators_only` |
| 14 | **Deletion.** Deleting a file or project removes its content, decisions, batches, and quarantined files. | `file_deletion.py`, `file_purge.py` | `test_file_deletion_integration.py`, `test_legacy_staging_migration_integration.py` |
| 15 | **Migration.** One Alembic head. Existing data upgrades, and a downgrade refuses to drop quarantine decisions. | `alembic/versions/a7d3f05b91ce_complete_file_management.py` | `test_legacy_staging_migration_integration.py`, `test_m11_m12_migration_regression.py`, `alembic check` |
| 16 | **Documentation** of security, recovery, scanning, reconciliation, and failure handling. | [`SECURITY.md`](SECURITY.md), [`OPERATIONS.md`](OPERATIONS.md) | Review |

## Known limits

- ClamAV recognizes known malware only. It cannot examine encrypted archives and documents and can report them as clean.
- Transformation results are not scanned themselves, and files are not scanned again when signatures change.
- Missing files are reported, not repaired.
- Backups can contain quarantined files until their retention ends.
- Browsers leave empty folders out of a folder upload.

## Evidence

A commit cannot contain the result of its own CI run, so the results are kept with the pull request and always belong to its last commit:

- [Checks of pull request 69](https://github.com/arifxlab/forgestruct/pull/69/checks) shows every CI job on the last commit.
- The "CI evidence" section of [its description](https://github.com/arifxlab/forgestruct/pull/69) names that commit, the CI run, and the test totals.

| Evidence | CI job |
|---|---|
| Ruff, formatting, mypy, one Alembic head, `alembic check`, and all unit and integration tests (criteria 1–11 and 13–15) | `backend` |
| Frontend unit tests, types, and build (12) | `frontend` on Node 22 and 24 |
| Browser journey, real ClamAV detection, and storage reconciliation (7, 9–12) | `Authenticated browser E2E` |
| Backup and restore | `Coordinated database and file-storage restore drill` |
| Validation broker | `Dedicated Docker/broker acceptance` |
| Dependency security | `Python dependency security` |
| Setup from a clean checkout | `Clean checkout setup` on Linux and Windows |
