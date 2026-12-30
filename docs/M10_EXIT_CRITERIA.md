# M10 Exit Criteria — Security, Reliability and Scale

## Definition

M10 keeps one user, one hostile file, or one failed dependency from taking the service away from everyone else, and makes security-sensitive actions traceable. [`ROADMAP.md`](ROADMAP.md#15-m10--security-reliability-and-scale) is the authority for this definition. The requirements come from its list of limitations, from the M10 gaps in the [acceptance matrix](M0_M12_ACCEPTANCE_MATRIX.md), and from [`SECURITY.md`](SECURITY.md) §5.5, §10, and §11. Work before this file is described in [`M10_SECURITY_RELIABILITY_SCALE.md`](M10_SECURITY_RELIABILITY_SCALE.md).

### Scope boundary

| In M10 | Outside M10 |
|---|---|
| Refusing work that a volume has no room for, and reporting free space | A hard size for each volume, and running Prometheus and alert delivery (M11) |
| Rate limits and transfer limits in the application | Protection against traffic that saturates the network or the proxy (M11, ingress) |
| A repeatable load and failure test that finds regressions and lost work | Capacity figures for production hardware and real data (M11) |
| Automated security regression tests | A penetration test and a container-escape review, which need an independent assessor |

## Verdict rule

- **PASS** means that the requirement is implemented and every listed test passes in CI on the commit under review. A skipped, missing, or failing test removes the PASS.
- **PARTIAL** means that a named part has no evidence.
- **NOT VERIFIED** means that nobody has carried out the check.
- M10 stays **PARTIAL** until the change is reviewed independently and merged, CI passes on the merge commit, and the owner accepts the milestone, including how to treat criteria 11 and 13.

## Criteria

Services are in `backend/app/services/`, core modules in `backend/app/core/`, and tests in `tests/`.

| # | Requirement | Verdict | Implementation | Tests |
|---|---|---|---|---|
| 1 | **Request bodies.** Every body is bounded before it is parsed. A body that stalls or trickles is refused with `408`, so it cannot hold an upload slot. | PASS | `request_body_limit.py` | All of `unit/test_request_body_limit.py`; phase *slow uploads* of the load test |
| 2 | **Rate limits.** Each signed-in user, and each source address without a valid token, has a limit for reads, writes, and uploads that all API processes share. A refused request gets `429` with `Retry-After` and is not executed. Limits still apply while Redis is down. | PASS | `rate_limit.py`, `redis.py` | All of `unit/test_rate_limit.py` and `integration/test_rate_limit_integration.py`; phases *request flood* and *Redis outage* |
| 3 | **Concurrent transfers.** The process limits simultaneous uploads and downloads, and one user cannot hold all of them. Authentication, the role, and free space are checked before an upload's body is read. | PASS | `transfer_admission.py`, `upload_admission.py` | All of `unit/test_upload_admission.py` |
| 4 | **Disk and temporary storage.** A write that would use the reserve of the storage, staging, or temporary volume is refused before it starts. A volume that fills during a write leaves no partial object. Uploads get `507`. A registration waits without using up attempts, and processing is retried. Reads and deletions still work. | PASS | `disk_capacity.py`, `backend/app/storage/local.py`, `backend/app/staging/local.py`, `file_registration_worker.py`, `processing_operation_executor.py` | All of `unit/test_disk_capacity.py`; `unit/test_full_volume.py` on a file system that is really full; `test_file_waits_for_storage_space_without_using_up_its_attempts` in `integration/test_file_registration_worker_integration.py`; `test_worker_retries_after_a_full_disk_and_completes` in `integration/test_processing_operation_worker_failure_integration.py` |
| 5 | **Logical quotas.** Project, total, and staging quotas are reserved in PostgreSQL, also by concurrent writers. | PASS | `project_storage_quota.py`, `staging_quota.py`, `storage_write_intents.py` | `test_concurrent_admissions_cannot_exceed_project_storage_quota`, `test_concurrent_admissions_cannot_exceed_global_storage_quota`, and `test_concurrent_staging_reservations_cannot_exceed_global_staging_quota` in `integration/test_file_registration_admission_integration.py`; all of `integration/test_registration_quota_lifecycle_integration.py` |
| 6 | **Parser containment.** Parsers and transformations run in child processes with limits on time, memory, CPU, output, files, and network. | PASS | `parser_sandbox.py`, `parser_process.py`, `transformation_process.py` | `unit/test_parser_sandbox.py` and `unit/test_transformation_process.py`, on Linux |
| 7 | **Authorization.** Every tenant route checks membership and role. A resource of another workspace looks the same as a missing one. | PASS | `authorization.py`, `auth.py` | `integration/test_auth_authorization_integration.py` |
| 8 | **Audit trail.** Membership changes, file and project deletions, AI analyses, new users, new workspaces, and new platform operators are recorded with who, what, and when, in the transaction that makes the change. If the event cannot be written, the change does not happen. The database refuses changes to the trail, and only platform operators read it. | PASS | `security_audit.py`, `backend/app/api/security_audit.py`, migration `e8b47d2c6a19` | All of `integration/test_security_audit_integration.py` |
| 9 | **Security events.** Failed authentication, denied access (also when it is shown as `404`), and throttling are logged with the request, the source address, and the user if known. Tokens, passwords, and email addresses are never logged. | PASS | `security_events.py`, `exceptions.py`, `authorization.py` | `unit/test_security_events.py`, `unit/test_application_logging.py` |
| 10 | **Failure recovery.** Accepted work survives a killed worker, a lost commit acknowledgement, and an outage of Redis. No file is lost or processed twice. | PASS | M7 leases and fencing, unchanged | [`M7_EXIT_CRITERIA.md`](M7_EXIT_CRITERIA.md) criteria 1 to 3; phases *Redis outage*, *killed worker*, and *durable state* |
| 11 | **Load evidence.** A repeatable test measures latency and throughput and proves that load, abuse, and failure lose no work. | PARTIAL | `scripts/load_test.py`, CI job `Load and reliability` | All phases pass. The files are small, synthetic text files, and the machine is a developer computer or a CI runner. Large files, other formats, long runs, and production hardware are not measured. |
| 12 | **Security regressions.** CI runs the tests for malformed files, path traversal, archive expansion, injection, tenant isolation, and resource exhaustion, and scans the Python and npm dependencies. GitHub scans the repository for secrets and blocks pushes that contain one. | PASS | `.github/workflows/ci.yml`; repository setting *Secret scanning* with *Push protection* | The `backend`, `frontend`, and dependency jobs. The GitHub API reported both settings as enabled and no open alert on 2026-12-30. The setting is not part of the repository's files, so a review must check it again. |
| 13 | **Independent assessment.** A penetration test of a deployment, and a review of whether a parser can escape its container. | NOT VERIFIED | None | Nobody has carried these out. The automated tests above do not replace them. |

## Design decisions

- **Redis counts, but PostgreSQL decides.** Rate limits may be lost without harm, so Redis holds them. If Redis fails, each API process counts on its own and asks Redis again after 5 seconds. The limit is then per process. Login attempts still fail closed, as before.
- **The rate limit reads only the token's signature.** It needs no database query, so a flood stops before it reaches PostgreSQL. Whether the account is active is decided later by the route.
- **A full disk is not the file's fault.** A registration is therefore deferred and keeps its attempts. A processing operation uses its normal retries, because its failure also covers temporary space for one large input.
- **Audit events share the transaction of the change.** A separate log could miss a change or record one that was rolled back.

## Known limits

- The free-space check is not a quota. Concurrent writes can each pass it and together use the reserve. The write that then fails is cleaned up. Only a volume with a fixed size is a hard limit.
- The check covers the storage, staging, and temporary volume of the API. The temporary volume of the workers is not reported in the metrics, and neither is the disk of PostgreSQL. A full database disk stops the service.
- A fixed window of 60 seconds lets a client send up to twice its limit around the boundary between two windows.
- Transfer slots count per API process. A download has no minimum speed, so several users who read very slowly can together hold all download slots.
- Clients that share an address without signing in share one limit. An IPv6 network of 64 bits counts as one source.
- Downloads of reconstruction packages do not use the download slots. The rate limit covers them.
- A processing operation that finds no space on every attempt ends in `needs_attention`.
- Upload admission uses `solve_dependencies` of FastAPI, which is not a documented interface. The tests of criterion 3 fail if an update changes it.
- Administration scripts are recorded as such. They cannot know which person ran them.
- The audit trail has no retention limit. Its triggers stop the application and mistakes, not a database superuser. Security events are in the application log, so their retention depends on the deployment.
- Audit events exist only from migration `e8b47d2c6a19` on.

## Load test

```powershell
uv run python -m scripts.load_test --report load-report.json
```

The command needs Docker. It starts its own PostgreSQL and Redis, one API process, and one worker of each type, and removes them afterwards. The rate limits are the defaults. Four time limits are shorter, so that the failure phases end sooner; the report lists them.

| Phase | What happens | What must hold |
|---|---|---|
| Steady load | 8 users each upload, register, extract, and download 3 files of 2 KB to 1.5 MB at the same time | Every download has the original SHA-256, every extraction is complete, no server error, status requests below 2 s at p95 |
| Request flood | One user sends requests over 32 connections for 10 s while another works | The flood gets `429`; the other user is never refused and stays below 1 s at p95 |
| Slow uploads | One user holds 6 uploads open and sends one byte a second | Each ends with `408`; another user's upload succeeds at once |
| Redis outage | Redis accepts connections but never answers | A file is processed completely, and the flood phase passes again |
| Killed worker | The processing worker is killed during an extraction and started again | Every extraction completes |
| Durable state | The database is checked at the end | Every accepted file is registered once, and every operation is completed once |

The thresholds catch regressions. They are not service levels.

## Evidence

A commit cannot contain the result of its own CI run. The pull request that adds this file names its head commit, the CI run, the test totals, and the measured load figures.
