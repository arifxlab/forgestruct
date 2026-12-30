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
- The verdicts below are those of the implementer. The first independent review, of commit `ddb8e13`, rated criteria 2, 3, 4, and 8 as PARTIAL. They were corrected afterwards and need a new independent review.
- M10 stays **PARTIAL** until the change is reviewed independently and merged, CI passes on the merge commit, and the owner accepts the milestone, including how to treat criteria 11, 12, and 13.

## Criteria

Services are in `backend/app/services/`, core modules in `backend/app/core/`, and tests in `tests/`.

| # | Requirement | Verdict | Implementation | Tests |
|---|---|---|---|---|
| 1 | **Request bodies.** Every body is bounded before it is parsed. A body that stalls or trickles is refused with `408`, so it cannot hold an upload slot. | PASS | `request_body_limit.py` | All of `unit/test_request_body_limit.py`; phase *slow uploads* of the load test |
| 2 | **Rate limits.** Each signed-in user, and each source address without a valid token, has a limit for reads, writes, and uploads that all API processes share through Redis. A refused request gets `429` with `Retry-After` and is not executed. While Redis is down, each process enforces its share of the limit, never drops an active count, and refuses new identities when its memory for counts is full. [Rate limits without Redis](#rate-limits-without-redis) states the exact guarantee. | PASS | `rate_limit.py`, `redis.py`, setting `API_RATE_LIMIT_PROCESS_COUNT` | All of `unit/test_rate_limit.py` and `integration/test_rate_limit_integration.py`, which cuts several instances off a real Redis and reconnects them; phases *request flood* and *Redis outage* |
| 3 | **Concurrent transfers.** Each API process limits simultaneous uploads and downloads, and one user cannot hold all of them. The download limit covers original files, transformation results, reconstruction archives, and output packages. A slot is released after an error, a cancellation, or a disconnect. Authentication, the role, and free space are checked before an upload's body is read. Archives are streamed from disk, and the proxy does not store responses. | PASS | `transfer_admission.py`, `upload_admission.py`, `request_paths.py`, `temporary_download.py`, `backend/app/api/reconstruction.py`, `infrastructure/docker/nginx.conf` | All of `unit/test_upload_admission.py`, `unit/test_download_admission.py`, and `integration/test_download_admission_integration.py`; `scripts/verify_proxy_downloads.py` with slow clients through the real Nginx, in the CI job `Authenticated browser E2E` |
| 4 | **Disk and temporary storage.** A write that would use the reserve of the storage, staging, or temporary volume is refused before it starts. A volume that fills during a write leaves no partial object. Uploads get `507`. A registration waits without using up attempts, and processing is retried. An operator can retry file processing that ran out of attempts, but only once the storage volume and every live processing worker report free space. While storage is full, reads and deletions still work. | PASS | `disk_capacity.py`, `backend/app/storage/local.py`, `backend/app/staging/local.py`, `file_registration_worker.py`, `processing_operation_executor.py`, `processing_operations_admin.py`, migration `f3a9c15d7e20` | All of `unit/test_disk_capacity.py`; `unit/test_full_volume.py` on a file system that is really full; all of `integration/test_exhausted_storage_recovery_integration.py`; `test_file_waits_for_storage_space_without_using_up_its_attempts` in `integration/test_file_registration_worker_integration.py`; `test_worker_retries_after_a_full_disk_and_completes` in `integration/test_processing_operation_worker_failure_integration.py` |
| 5 | **Logical quotas.** Project, total, and staging quotas are reserved in PostgreSQL, also by concurrent writers. | PASS | `project_storage_quota.py`, `staging_quota.py`, `storage_write_intents.py` | `test_concurrent_admissions_cannot_exceed_project_storage_quota`, `test_concurrent_admissions_cannot_exceed_global_storage_quota`, and `test_concurrent_staging_reservations_cannot_exceed_global_staging_quota` in `integration/test_file_registration_admission_integration.py`; all of `integration/test_registration_quota_lifecycle_integration.py` |
| 6 | **Parser containment.** Parsers and transformations run in child processes with limits on time, memory, CPU, output, files, and network. | PASS | `parser_sandbox.py`, `parser_process.py`, `transformation_process.py` | `unit/test_parser_sandbox.py` and `unit/test_transformation_process.py`, on Linux |
| 7 | **Authorization.** Every tenant route checks membership and role. A resource of another workspace looks the same as a missing one. | PASS | `authorization.py`, `auth.py` | `integration/test_auth_authorization_integration.py` |
| 8 | **Audit trail.** Membership changes, file and project deletions, AI analyses, new users, new workspaces, and new platform operators are recorded with what, when, and the request or script run, in the transaction that makes the change. API actions name the signed-in user. Scripts name the person who was declared, or nobody. If the event cannot be written, the change does not happen. The application cannot change the trail, and only platform operators read it. [What the audit trail protects against](#what-the-audit-trail-protects-against) states the limits. | PASS | `security_audit.py`, `backend/app/api/security_audit.py`, migrations `e8b47d2c6a19` and `a6c2e84b1d35` | All of `integration/test_security_audit_integration.py`, including AI analysis events and one rollback test for each protected API operation |
| 9 | **Security events.** Failed authentication, denied access (also when it is shown as `404`), and throttling are logged with the request, the source address, and the user if known. Tokens, passwords, and email addresses are never logged. | PASS | `security_events.py`, `exceptions.py`, `authorization.py` | `unit/test_security_events.py`, `unit/test_application_logging.py` |
| 10 | **Failure recovery.** Accepted work survives a killed worker, a lost commit acknowledgement, and an outage of Redis. No file is lost or processed twice. | PASS | M7 leases and fencing, unchanged | [`M7_EXIT_CRITERIA.md`](M7_EXIT_CRITERIA.md) criteria 1 to 3; phases *Redis outage*, *killed worker*, and *durable state* |
| 11 | **Load evidence.** A repeatable test measures latency and throughput and proves that load, abuse, and failure lose no work. | PARTIAL | `scripts/load_test.py`, CI job `Load and reliability` | All phases pass. The files are small, synthetic text files, and the machine is a developer computer or a CI runner. Large files, other formats, long runs, and production hardware are not measured. |
| 12 | **Security regressions.** CI runs the tests for malformed files, path traversal, archive expansion, injection, tenant isolation, and resource exhaustion, and scans the Python and npm dependencies. The repository is scanned for secrets. | PARTIAL | `.github/workflows/ci.yml` | The first sentence is enforced; see [Security checks in CI](#security-checks-in-ci). No CI job scans for secrets. GitHub's secret scanning is a repository setting that the independent review could not confirm. |
| 13 | **Independent assessment.** A penetration test of a deployment, and a review of whether a parser can escape its container. | NOT VERIFIED | None | Nobody has carried these out. The automated tests above do not replace them. |

## Design decisions

- **Redis counts, but PostgreSQL decides.** Rate limits are not durable state, so Redis holds them. If Redis fails, each API process counts on its own and asks Redis again after 5 seconds. Login attempts still fail closed, as before.
- **A process that cannot count refuses.** Admitting an identity without a count would leave it without a limit. Signed-in users and anonymous sources are counted separately, so a flood of anonymous sources does not use the space of users.
- **Downloads release the database first.** A slow client would otherwise hold a database connection for as long as it reads.
- **A full disk is proven, not assumed, to be resolved.** Each processing worker reports with its heartbeat whether its volumes have free space, because the API cannot see a worker's temporary volume.
- **The rate limit reads only the token's signature.** It needs no database query, so a flood stops before it reaches PostgreSQL. Whether the account is active is decided later by the route.
- **A full disk is not the file's fault.** A registration is therefore deferred and keeps its attempts. A processing operation uses its normal retries, because its failure also covers temporary space for one large input.
- **Audit events share the transaction of the change.** A separate log could miss a change or record one that was rolled back.

## Known limits

- The free-space check is a best-effort reserve, not a hard quota. Concurrent writes can each pass it and together use the reserve. The write that then fails is cleaned up. Only a volume with a fixed size is a hard limit.
- The check covers the storage, staging, and temporary volume of the API. A processing worker reports only whether its own volumes have free space, not how much. The registration worker does not report. The disk of PostgreSQL is not measured, and a full one stops the service.
- A fixed window of 60 seconds lets a client send up to twice its limit around the boundary between two windows.
- Transfer slots count per API process, so several processes admit several times the limit. The metrics show the slots of the process that answers.
- A download has no minimum speed. Nginx drops a client that reads nothing for 60 seconds, but a client that reads slowly keeps its slots. One user can hold only that user's share; several users together can hold all download slots.
- Each download makes a verified copy in the API's `/tmp`. The download limit and the free-space check bound this space.
- Clients that share an address without signing in share one limit. An IPv6 network of 64 bits counts as one source.
- A processing operation that finds no space on every attempt ends in `needs_attention` and waits for an operator. If it belongs to a reconstruction or project job, that job has ended, so the user must start a new one.
- Upload admission uses `solve_dependencies` of FastAPI, which is not a documented interface. The tests of criterion 3 fail if an update changes it, so they must stay mandatory in CI.
- The person whom an administration script records was declared by whoever ran it, not authenticated.
- The audit trail has no retention limit. Security events are in the application log, so their retention depends on the deployment.
- Audit events exist only from migration `e8b47d2c6a19` on.

## Rate limits without Redis

Each process enforces the limit divided by `API_RATE_LIMIT_PROCESS_COUNT`. It starts from its share of the last count that it received from Redis. When Redis returns, the process adds the requests that Redis missed.

**Guaranteed, if the setting is not lower than the real number of API processes:**

- In a window that starts during the outage, all processes together admit at most the limit.
- In the window in which the outage starts, they admit at most the limit once more.
- An active count is never dropped. Each process remembers up to 10,000 identities for each kind of request. A new identity beyond that gets `429`, and the log contains `rate_limit_capacity_exhausted`.

**Not guaranteed:**

- The limit is not shared during an outage. A client whose requests all reach one process gets only that process's share, which is stricter than normal.
- If the setting is too low, the processes together admit more than the limit.
- A flood from more than 10,000 anonymous addresses also blocks new anonymous clients, and therefore new logins, until older windows end. Signed-in users are not affected.
- If Redis loses its data, windows start again from zero.
- A request that times out may be counted twice, never zero times.

## What the audit trail protects against

| Situation | Protected? |
|---|---|
| A protected change without its record, or a record of a change that was rolled back | Yes. Both share one transaction. |
| Application code, an API client, or an ordinary SQL statement that updates, deletes, or truncates events | Yes. Triggers refuse it. |
| An accidental downgrade that would drop events | Yes. The migration refuses while events exist. |
| Someone who has the application's database credentials and wants to remove events | **No.** The application and the migrations use the same database role. That role owns the table, and a table owner can disable its triggers. With the supplied Compose files, it is also a superuser. |
| A false event inserted by someone with those credentials | **No.** Events are not signed. |
| Someone with access to the server who declares another person's name to an administration script | **No.** The name is not authenticated. |
| Loss of the database | Only as far as the backups reach. |

A separate owner role for migrations, and a runtime role that may only insert and read events, would stop the holder of the runtime credentials. This was evaluated and not added here: it changes the credentials, default privileges, backups, and restores of every deployment, which is part of M11. Copying the events to a system that the application cannot write to is the stronger measure.

## Security checks in CI

`.github/workflows/ci.yml` enforces these checks. A failure fails its job:

| Check | Job |
|---|---|
| Security regression tests in the backend suite, on Linux with the parser sandbox. An unapproved skip also fails. | `backend`, `Clean checkout setup (Linux)` |
| OSV-Scanner `v2.8.0`, verified by checksum, on every package in `uv.lock` | `Python dependency security` |
| `npm audit` of the frontend's dependencies | `frontend` |
| Detection of a test signature by the real malware scanner, and slow downloads through the real proxy | `Authenticated browser E2E` |
| Isolation of the validation executor | `Dedicated Docker/broker acceptance` |

CI does **not** scan for secrets, does not analyse the source code for vulnerabilities (SAST), and does not scan container images.

Whether a failed job blocks a merge depends on the branch protection of the repository, which these files do not show.

**Repository settings are not CI checks.** On 2026-12-30 the implementer read through the authenticated GitHub API that secret scanning and push protection were enabled. The independent reviewer had no authenticated access and could not confirm it. Until the owner confirms the settings, they count as unverified.

## Load test

```powershell
uv run python -m scripts.load_test --report load-report.json
```

The command needs Docker. It starts its own PostgreSQL and Redis, one API process, and one worker of each type, and removes them afterwards. The rate limits are the defaults. Four time limits are shorter, so that the failure phases end sooner; the report lists them.

| Phase | What happens | What must hold |
|---|---|---|
| Steady load | 8 users each upload, register, extract, and download 3 files of 2 KB to 1.5 MB at the same time | Every download has the original SHA-256, every extraction is complete, no server error, status requests below 2 s at p95 |
| Request flood | One user sends requests over 32 connections for 10 s, or up to 40 s on a slow machine until it exceeds the limit, while another works | The flood gets `429`; the other user is never refused and stays below 1 s at p95 |
| Slow uploads | One user holds 6 uploads open and sends one byte a second | Each ends with `408`; another user's upload succeeds at once |
| Redis outage | Redis accepts connections but never answers | A file is processed completely, and the flood phase passes again |
| Killed worker | The processing worker is killed during an extraction and started again | Every extraction completes |
| Durable state | The database is checked at the end | Every accepted file is registered once, and every operation is completed once |

The thresholds catch regressions. They are neither service levels nor a statement about production capacity. The test calls the API directly, so it says nothing about the proxy; `scripts/verify_proxy_downloads.py` covers that.

## Evidence

A commit cannot contain the result of its own CI run. The pull request that adds this file names its head commit, the CI run, the test totals, and the measured load figures.
