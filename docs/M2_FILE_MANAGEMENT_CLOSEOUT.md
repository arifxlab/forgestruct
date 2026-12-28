# M2 File Management Stabilization Closeout

> Historical record of the December 15 stabilization. [`M2_EXIT_CRITERIA.md`](M2_EXIT_CRITERIA.md) describes the current scope and evidence.

**Status:** In progress — not accepted as complete<br>
**Updated:** 2026-12-15<br>
**Baseline:** `ec90834c5a31a5df2f6b299760f2150be6667701`

## Root cause and scope

The earlier implementation already provided upload staging, durable registration, asset metadata/listing, tombstones, storage-write intents, purge operations, and a conservative local orphan-inventory command. The M0–M8 audit was correct that the authenticated file-management contract was incomplete: clients could retrieve metadata and derived processing results, but there was no endpoint for retrieving the original bytes. The audit also overstated the absence of safe orphan cleanup; `scripts/storage_write_intent_inventory.py` already implements an operator-run, dry-run-first inventory and cleanup path.

This stabilization adds only the missing original-content retrieval path and regression coverage. It reuses the existing storage abstraction, authorization dependency, temporary-file pattern, and integrity metadata; it adds no storage backend, lifecycle state machine, or migration.

## Changes

- Added `GET /files/{file_asset_id}/content`, guarded by the existing authenticated file-reader dependency.
- The endpoint serves only `AVAILABLE` assets, resolves their recorded backend/key, inspects actual size/SHA-256 under the storage object's existing gate before allocating a temporary copy, enforces the upload-size limit, and verifies the copied bytes again before serving.
- Responses use `application/octet-stream`, `Cache-Control: private, no-store`, and `X-Content-Type-Options: nosniff`; deleted, tombstoned, cross-workspace, and missing assets do not expose bytes.
- The temporary copy is removed after response delivery. The persistent source is read-only and no extraction/transformation/AI path is changed.
- Added integrity-helper and API lifecycle/auth tests for matching bytes, tampering/size limits, unauthenticated access, cross-workspace access, and denial after deletion.

## Acceptance evidence

| Lifecycle criterion | Result | Evidence / qualification |
|---|---|---|
| Upload validation, size limits, and durable staging | Implemented; automated coverage passed | Full backend suite passed. A fresh, controlled Edge upload replay was not completed. |
| Metadata, project association, and ownership | Implemented; automated coverage passed | Registration and authorization integration coverage passed. |
| Listing and metadata retrieval | Implemented; automated coverage passed | Existing project-file and asset APIs remain unchanged. |
| Original-content retrieval | Fixed; automated and partial browser evidence | Lifecycle test checks bytes and security headers; Edge returned the 27-byte fixture with matching SHA-256. |
| Deleted/tombstoned retrieval revocation | Automated coverage passed | The lifecycle test expects `404` after deletion; a complete Edge deletion workflow was not run. |
| Durable storage-write intents and purge scheduling | Implemented; full suite passed | Existing fenced operations, retry states, and intent publication/purge mechanisms are retained. |
| Orphan inventory and safe cleanup | Implemented as an operator procedure | `--cleanup-orphans` is dry-run by default; `--apply-cleanup` is explicit, age-gated, rechecks references under filesystem gates, and retries pending purges. It is not a scheduled service. |
| Failed writes/purges, retries, and consistency | Automated coverage passed | Existing integration and lifecycle tests passed; no live storage-failure or crash injection was performed during this stabilization. |
| Tenant isolation and original immutability | Automated coverage passed | Cross-workspace content requests are hidden; extraction/transformation tests retain source checksums and bytes. |
| Concurrent lifecycle operations and worker interruption | Partially verified | Durable locks, leases, and fencing are covered by automated tests; no deliberate browser-driven worker kill/restart was performed. |

## Verification

- Backend suite: 1,000 passed, 15 Windows symbolic-link skips, 0 failed on disposable PostgreSQL 17/Redis.
- `tests/unit/test_file_content.py`, `tests/integration/test_pdf_lifecycle_api_integration.py`, and `tests/integration/test_auth_authorization_integration.py` are included in that suite.
- Edge original-content retrieval returned HTTP 200 for a 27-byte fixture; the browser-calculated digest matched the source, with the expected content type and security headers.
- Full Edge upload-to-delete lifecycle, large-file boundaries, and a live worker interruption/recovery remain unverified; these are not reported as passed.

## Remaining work and milestone decision

The roadmap continues to list scheduled staging/abandoned-upload cleanup, periodic automated reconciliation, deployment-managed process supervision, and additional storage backends as remaining work. The cleanup command is intentionally operator-run and local-backend-only. These do not justify introducing a duplicate lifecycle mechanism or a new storage architecture in this stabilization.

M2 remains **In Progress** until the controlled Edge lifecycle and worker-recovery acceptance are completed and the remaining M2 operational requirements are dispositioned. The implementation and automated file-content regression are complete; the milestone is not closed by this document.