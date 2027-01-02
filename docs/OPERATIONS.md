# ForgeStruct Operations Guide

This guide documents implemented development and operational procedures but does not claim production certification. See `docs/M10_SECURITY_RELIABILITY_SCALE.md` for the tested Linux parser/transformation sandbox scope and its limits.

## Configuration and secrets

Copy `.env.example` to `.env` for local work and replace placeholders. Required infrastructure settings include `DATABASE_URL`, `REDIS_URL`, `CELERY_BROKER_URL`, and `CELERY_RESULT_BACKEND`. Permanent and staging storage use local paths by default.

Security and runtime settings:

| Variable | Default | Behavior |
|---|---:|---|
| `SECRET_KEY` | required | JWT signing fallback; production requires at least 32 characters and `APP_DEBUG=false` |
| `JWT_SIGNING_KEY` | unset | Optional separate HS256 signing secret; when set, must be at least 32 characters and not a placeholder |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access-token lifetime, limited to 1–1440 minutes |
| `AUTH_LOGIN_IP_LIMIT_PER_MINUTE` | `30` | Maximum login requests from one direct client IP per minute |
| `AUTH_LOGIN_ACCOUNT_LIMIT_PER_MINUTE` | `10` | Maximum login requests for one HMAC-pseudonymized account key per minute |
| `AUTH_LOGIN_MAX_CONCURRENT_VERIFICATIONS` | `4` | Per-process upper bound for concurrent Argon2 verifications |
| `AUTH_LOGIN_VERIFICATION_WAIT_SECONDS` | `1.0` | Maximum time a login waits for a verification slot |
| `REGISTRATION_WORKER_LEASE_SECONDS` | `120` | Registration lease duration; renewed while work is active |
| `REGISTRATION_WORKER_LEASE_RENEWAL_SECONDS` | `30` | Registration lease-renewal interval |
| `REGISTRATION_WORKER_MAX_ATTEMPTS` | `8` | Maximum registration execution attempts before intervention |
| `REGISTRATION_STAGING_CLEANUP_RETRY_SECONDS` | `300` | How often the registration worker looks for interrupted staging cleanups, and the minimum wait before each one is tried again |
| `REGISTRATION_RETRY_INITIAL_DELAY_SECONDS` | `5` | Initial bounded registration retry delay |
| `REGISTRATION_RETRY_BACKOFF_MULTIPLIER` | `2.0` | Registration retry backoff multiplier |
| `REGISTRATION_RETRY_MAX_DELAY_SECONDS` | `900` | Maximum registration retry delay before jitter |
| `REGISTRATION_RETRY_JITTER_RATIO` | `0.2` | Bounded random jitter ratio for registration retry delays |
| `PROCESSING_WORKER_POLL_INTERVAL_SECONDS` | `2` | Delay after an empty processing-worker poll |
| `PROCESSING_WORKER_LEASE_SECONDS` | `120` | Processing lease duration; renewed while work is active |
| `PROCESSING_WORKER_LEASE_RENEWAL_SECONDS` | `30` | Processing lease-renewal interval |
| `PROCESSING_WORKER_MAX_ATTEMPTS` | `8` | Maximum processing execution attempts before intervention |
| `PROCESSING_RETRY_INITIAL_DELAY_SECONDS` | `5` | Initial bounded processing retry delay |
| `PROCESSING_RETRY_BACKOFF_MULTIPLIER` | `2.0` | Processing retry backoff multiplier |
| `PROCESSING_RETRY_MAX_DELAY_SECONDS` | `900` | Maximum processing retry delay before jitter |
| `PROCESSING_RETRY_JITTER_RATIO` | `0.2` | Bounded random jitter ratio for processing retry delays |
| `WORKER_HEARTBEAT_INTERVAL_SECONDS` | `10` | Database heartbeat interval for both worker types |
| `WORKER_STALE_AFTER_SECONDS` | `45` | Liveness threshold; must be at least twice the heartbeat interval |
| `PROCESSING_PDF_MAX_INPUT_BYTES` | `104857600` | Maximum parser input (100 MiB) |
| `PROCESSING_PDF_MAX_PAGES` | `1000` | Maximum accepted page count |
| `PROCESSING_PDF_MAX_OUTPUT_BYTES` | `20971520` | Maximum total extracted UTF-8 text (20 MiB) |
| `PROCESSING_PDF_TIMEOUT_SECONDS` | `120` | Wall-clock parser timeout; termination and kill are attempted with bounded waits, but a surviving child remains owned by the reaper |
| `PROCESSING_PDF_SHUTDOWN_DRAIN_SECONDS` | `5.0` | Per-process shutdown drain deadline; finite values `>= 0` are accepted, and expiry leaves unresolved work tracked |
| `PROCESSING_CSV_MAX_INPUT_BYTES` | `104857600` | Maximum CSV input size (100 MiB) |
| `PROCESSING_CSV_MAX_ROWS` | `100000` | Maximum parsed records |
| `PROCESSING_CSV_MAX_COLUMNS` | `10000` | Maximum columns in one record |
| `PROCESSING_CSV_MAX_CELLS` | `1000000` | Maximum total parsed cells |
| `PROCESSING_CSV_MAX_CELL_BYTES` | `1048576` | Maximum individual cell size (1 MiB) |
| `PROCESSING_CSV_MAX_OUTPUT_BYTES` | `20971520` | Maximum serialized result size estimate (20 MiB) |
| `PROCESSING_CSV_MAX_MEMORY_BYTES` | `536870912` | Per-child address-space limit (512 MiB) |
| `PROCESSING_CSV_CPU_LIMIT_SECONDS` | `60` | Per-child operating-system CPU-time limit |
| `PROCESSING_CSV_TIMEOUT_SECONDS` | `120.0` | Child-process wall-clock deadline; timeout/cancellation terminates and reaps the parser before temporary input ownership is released |
| `PROCESSING_DOCX_MAX_INPUT_BYTES` | `104857600` | Maximum DOCX input size (100 MiB) |
| `PROCESSING_DOCX_MAX_ARCHIVE_ENTRIES` | `4096` | Maximum OOXML package entry count |
| `PROCESSING_DOCX_MAX_ARCHIVE_UNCOMPRESSED_BYTES` | `134217728` | Maximum combined expanded package size (128 MiB) |
| `PROCESSING_DOCX_MAX_OUTPUT_BYTES` | `20971520` | Maximum extracted metadata and text/table-cell UTF-8 bytes (20 MiB) |
| `PROCESSING_DOCX_MAX_BLOCKS` | `100000` | Maximum ordered paragraphs, headings, and tables |
| `PROCESSING_DOCX_MAX_TABLE_CELLS` | `100000` | Maximum total table cells traversed |
| `PROCESSING_DOCX_TIMEOUT_SECONDS` | `120.0` | Child-process wall-clock deadline; timeout/cancellation terminates and reaps the parser before temporary input ownership is released |
| `PROCESSING_XLSX_MAX_INPUT_BYTES` | `104857600` | Maximum XLSX input size (100 MiB) |
| `PROCESSING_XLSX_MAX_ARCHIVE_ENTRIES` | `4096` | Maximum ZIP package entries |
| `PROCESSING_XLSX_MAX_ARCHIVE_UNCOMPRESSED_BYTES` | `134217728` | Maximum declared and observed expanded archive size (128 MiB) |
| `PROCESSING_XLSX_MAX_ARCHIVE_MEMBER_BYTES` | `67108864` | Maximum declared and observed expanded size of one ZIP member (64 MiB) |
| `PROCESSING_XLSX_MAX_WORKSHEETS` | `256` | Maximum worksheets in one workbook |
| `PROCESSING_XLSX_MAX_CELLS` | `100000` | Maximum observed physical worksheet cell entries, including empty cells |
| `PROCESSING_XLSX_MAX_OUTPUT_BYTES` | `20971520` | Maximum serialized extracted metadata/cell output estimate (20 MiB) |
| `PROCESSING_XLSX_MAX_SHARED_STRINGS_BYTES` | `20971520` | Maximum shared-string XML size and decoded string bytes (20 MiB) |
| `PROCESSING_XLSX_MAX_SHARED_STRINGS` | `100000` | Maximum shared-string entries loaded |
| `PROCESSING_XLSX_MAX_STYLES` | `10000` | Maximum entries in each materialized style collection (fonts, fills, borders, formats, colors, and related tables) |
| `PROCESSING_XLSX_MAX_DEFINED_NAMES` | `10000` | Maximum workbook-level defined names |
| `PROCESSING_XLSX_MAX_CELL_CONTENT_BYTES` | `1048576` | Maximum formula text or decoded individual cell value (1 MiB) |
| `PROCESSING_XLSX_MAX_XML_DEPTH` | `128` | Maximum OOXML nesting depth (validated setting range: 1–512) |
| `PROCESSING_XLSX_MAX_ROW` | `100000` | Maximum accepted physical cell row coordinate |
| `PROCESSING_XLSX_MAX_COLUMN` | `16384` | Maximum accepted physical cell column coordinate (XFD) |
| `PROCESSING_XLSX_TIMEOUT_SECONDS` | `120.0` | Child-process wall-clock deadline; timeout/cancellation terminates and reaps the parser before temporary input ownership is released |
| `PROCESSING_TXT_MAX_INPUT_BYTES` | `20971520` | Maximum plain-text input size (20 MiB) |
| `PROCESSING_TXT_MAX_OUTPUT_BYTES` | `20971520` | Maximum persisted UTF-8 text output estimate (20 MiB) |
| `PROCESSING_TXT_MAX_LINES` | `100000` | Maximum persisted plain-text lines |
| `PROCESSING_TXT_MAX_MEMORY_BYTES` | `536870912` | Per-child address-space limit (512 MiB) |
| `PROCESSING_TXT_CPU_LIMIT_SECONDS` | `60` | Per-child operating-system CPU-time limit |
| `PROCESSING_TXT_TIMEOUT_SECONDS` | `60.0` | Child-process wall-clock deadline; timeout/cancellation terminates and reaps the parser before temporary input ownership is released |
| `HEALTH_CHECK_TIMEOUT_SECONDS` | `5` | Per-dependency health/metrics timeout, maximum 10 seconds |

PDF, DOCX, XLSX, CSV, TXT, and registered deterministic transformations use bounded, supervised child processes. Linux applies shared Landlock/seccomp policies and CPU, address-space, file-size, and descriptor limits; configured deadlines terminate and reap children before releasing their inputs. CSV and TXT parser admission is bounded to two child processes per service process. In staging/production, inability to establish the required Linux parser sandbox fails closed; non-Linux development runs do not receive Linux kernel isolation. TXT Linux enforcement probes passed PR #31 main CI run `51802255526`, and CSV probes passed PR #33 main CI run `51809299275`. No container-escape or production-host certification is claimed. Admission is per process and total capacity multiplies across replicas. Configuration is validated when the settings object is built. Keep secrets in a managed secret store in production; do not put real credentials in `.env.example`, source control, or logs.

PDF parser execution ownership is process-wide. Admission is bounded to four worker threads and eight total executions (running plus queued); excess work is rejected immediately as a retryable infrastructure failure. The registry retains accepted work independently of its asyncio caller, including input temporary directories. One reaper thread owns surviving child handles and result directories, checking child exit at a fixed 0.1-second interval; it does not create a thread per child. Reaper startup makes at most two attempts per trigger; a later drain retries when unresolved children remain. Startup failure is logged and leaves the child, result directory, and admission slot tracked. A persistent survivor remains tracked and retains its resources and admission capacity until exit and cleanup are confirmed.

### Unknown environment variables

The application stops at startup when a required setting is missing or a known setting is invalid. It ignores names that it does not know, both in `.env` and in the process environment. A misspelled optional setting therefore keeps its default without a message, so compare new names with `.env.example`.

Rejecting unknown names was considered and is not compatible with the current configuration contract:

- `.env` is shared. `.env.example` includes names for Docker Compose, the validation executor, storage maintenance, and the owner bootstrap command, which are not application settings. The documented setup would stop working.
- It would not find the usual mistake. The settings library reports unknown names from the `.env` file only, so a misspelled process variable, which is how containers receive their settings, would still be ignored.

`tests/unit/test_config_unknown_variables.py` checks each of these statements. Configuration errors name the setting and the rule that failed, but not the value, because a value from the shared file can be a secret.

## Database setup

Apply the current schema before starting the API or workers:

```powershell
uv run alembic upgrade head
```

Revision `f0e2d17c8a9b` adds shared source provenance to existing extraction results, TXT extraction/line tables, and the `txt_extraction` processing-operation type.

Sprint 9 adds `users`, `workspace_memberships`, operator privilege, indexed operation creation timestamps, and nullable attempt-start/finish timestamps on registration and processing operations. Sprint 10 revision `3e7268d45f91` adds DOCX extraction tables and its operation type. Sprint 11 revision `a11c5c7e902d` adds normalized XLSX workbook, worksheet, and cell tables and expands the processing-operation type constraint. M8 revision `c8d41e7f2a90` adds the AI analysis provenance table and the `ai_analysis` operation type.

The current Alembic head is `c9d4e7f1a820`, which adds the choice to allow AI-assisted repair to reconstruction jobs and its audit action. It changes the type and check of `security_audit_events.action`, so it locks that table briefly. It follows `a6c2e84b1d35`, which lets an event of an administration script name a person. It checks every stored audit event while it locks that table. It follows `f3a9c15d7e20`, which adds an empty column to `worker_processes` for the workers' free-space report, and `e8b47d2c6a19`, which adds the append-only [security audit trail](#security-audit-trail) as one empty table. Before these comes `d3a81f5c2e47`, which makes the database rule for operator reasons independent of the locale. Read [its rollout notes](#rolling-out-revision-d3a81f5c2e47) before a production upgrade that includes it. Before that comes `b6e2c94d1f70`, which adds the append-only history of retries and recoveries, and `a7d3f05b91ce`, which adds the recovery, inspection, quarantine, batch, and reconciliation records. Before those comes `c4e8a7d15b92`, a data-only revision that corrects ready-staging intents of registrations older than `d04e2bc597a1` (see [Durable storage-intent cutover and inventory](#durable-storage-intent-cutover-and-inventory)). That revision follows `b7e91f36c4ad`, which adds byte accounting to persistent storage write intents for quota decisions and follows the M12 reconstruction schema head `f0b64a179c32`. The M12 reconstruction chain begins at `a82d10f44c6e` (down revision `a9f11c72e6d4`) and proceeds through `c7f5a1d9e204`, `f4a2d8e617bc`, `d7b1c9a4f263`, `e9c2a3715f04`, and `f0b64a179c32`. Staging quota reservations and S3 backup transport reuse the existing schema; they add no migration. Inspect the complete chain and current head with `uv run alembic history --verbose` and `uv run alembic heads` before production upgrades.

## Request, transfer, and disk limits

These limits keep one client from using up the service. `.env.example` lists each setting with its default.

| Limit | Settings | Answer when it is reached |
|---|---|---|
| Requests per minute of a user, or of a source address without a valid token | `API_RATE_LIMIT_READ_PER_MINUTE`, `API_RATE_LIMIT_WRITE_PER_MINUTE`, `API_RATE_LIMIT_UPLOAD_PER_MINUTE`, `API_RATE_LIMIT_ANONYMOUS_PER_MINUTE` | `429` with `Retry-After` |
| Simultaneous uploads and downloads of an API process and of one user | `API_MAX_CONCURRENT_UPLOADS`, `API_MAX_CONCURRENT_UPLOADS_PER_USER`, `API_MAX_CONCURRENT_DOWNLOADS`, `API_MAX_CONCURRENT_DOWNLOADS_PER_USER` | Waits up to 15 seconds, then `503` with `Retry-After` |
| Request bodies that stall or are too slow | `API_BODY_IDLE_TIMEOUT_SECONDS`, `API_BODY_GRACE_SECONDS`, `API_BODY_MIN_BYTES_PER_SECOND` | `408` |
| Free space on the storage and staging volumes, and in `/tmp` | `STORAGE_MIN_FREE_BYTES`, `TEMPORARY_MIN_FREE_BYTES` | `507` for uploads; workers wait or retry |

- **Rate limits** are shared through Redis. The API needs the address of the client, which the supplied Nginx sets. Another proxy must overwrite `X-Forwarded-For` too, or all clients share one limit or can choose their own. If Redis fails, the log contains `api_rate_limit_degraded`, until `api_rate_limit_restored`. Set `API_RATE_LIMIT_PROCESS_COUNT` to the exact number of API processes over all replicas, and raise it before you add processes. A number that is too low admits too many requests in an outage. One that is too high leaves each process with only its share of the limits, also while Redis works. With several processes, `api_rate_limit_split` means that each one enforces only its share, and `api_rate_limit_shared` that they share the limits again. The split is normal for about a minute after an outage, a start, or a change of the Redis clock. `api_rate_limit_clock_changed` reports such a change of more than a second, or a paused API process. The limits still hold, but repeated events keep the processes at their share: correct the clock in small steps, for example with NTP, and check for paused machines. If it lasts, a process is missing, the number is wrong, or a process logs `api_rate_limit_lease_failed`. `rate_limit_capacity_exhausted` means that a process had no room to count new clients and refused them. [Rate limits without Redis](M10_EXIT_CRITERIA.md#rate-limits-without-redis) lists what is guaranteed. `GET /health/live` is never limited. A metrics scraper counts as a user.
- **Downloads** include reconstruction archives and output packages. Nginx response temporary-file spooling is disabled (`proxy_max_temp_file_size 0`); bounded in-memory response buffering remains enabled. A slow client therefore slows the API's response instead of filling the proxy's 32 MB `/tmp`. It drops a client that reads nothing for 60 seconds. Another proxy needs the same settings. `forgestruct_transfers_active` and `forgestruct_transfers_limit` show the used and available slots. If downloads stay at the limit, look for slow clients in the proxy's access log.
- **A minimum speed** of 8 KiB/s refuses very slow uploads. Lower `API_BODY_MIN_BYTES_PER_SECOND` if your users have them.
- **Free space** is checked before a write. This is not a quota, because concurrent writes can pass the check together. Give each volume a fixed size if you need a hard limit.

### When a volume is full

`ForgeStructVolumeFull` fires, uploads get `507`, and the log contains `storage_capacity_exhausted`. Downloads and deletions still work.

1. Compare `forgestruct_volume_free_bytes` with `forgestruct_volume_reserve_bytes` to find the volume.
2. Free space or enlarge the volume. Do not delete files from the storage or staging directory by hand; delete files or projects through the application, and let the workers purge them.
3. Registrations with the code `storage_capacity_unavailable` continue on their own. Processing operations with `STORAGE_CAPACITY_UNAVAILABLE` are retried. Those that ran out of attempts wait in `needs_attention`.
4. Retry those that wait, as described below.

#### Retrying operations that a full disk exhausted

1. Check that `forgestruct_volume_free_bytes` is above the reserve, and that no processing worker is marked *low disk space* on the operations page. A worker reports this with each heartbeat, every 10 seconds by default.
2. On the operations page, find the operations in `needs_attention` with the code `STORAGE_CAPACITY_UNAVAILABLE`.
3. Choose **Retry** and give a reason, or call `POST /platform/processing-operations/{operation_id}/retry`. The operation starts at once with all its attempts. Its history keeps the number of attempts that it had used, your user, and the reason.
4. Check that the operation reaches `completed`.

The retry is refused with `409`, and nothing changes, while the storage volume or a live processing worker has no free space, or while no processing worker is ready. An operation of a reconstruction or project job cannot be retried this way, because its job has already ended. Start a new job instead. Operations that need attention for another reason are still refused.

The disk of PostgreSQL is not measured by the application. Monitor it separately.

## Logical storage quotas

`STORAGE_PROJECT_QUOTA_BYTES` (10 GiB default) limits database-known persistent objects within a project. `STORAGE_TOTAL_QUOTA_BYTES` (1 TiB default) limits aggregate database-known persistent objects across projects. `STAGING_TOTAL_QUOTA_BYTES` (2 GiB default) reserves the combined incoming/ready staging budget before file writes; incoming/ready hard-link pairs count once and reservations reconcile to actual size after inspection. Reservations serialize through PostgreSQL advisory transaction locks. Unknown sizes fail closed until reconciled. These are logical application limits, not filesystem, multipart/tmpfs spool, backup, object-store-version, replica, or host-volume caps.

Review local objects without mutation:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml exec -T api python scripts/storage_write_intent_inventory.py
```

For a local persistent, incoming-staging, or ready-staging intent with unknown size, `--reconcile-sizes` records the size of its matching regular file under the object gate. Missing/non-regular objects and non-local backend objects remain unresolved; the command returns nonzero. Inspect results before recording orphan intents or using cleanup flags.

## Interrupted staging cleanup after registration

The registration worker deletes the staged copy right after it commits a completed registration. A lost commit acknowledgement, a crash, or a failed deletion can interrupt that step. The accepted file is not affected, but the staged copy stays on disk and counts against `STAGING_TOTAL_QUOTA_BYTES`.

The registration worker finishes these cleanups itself; no profile, command, or migration is needed. At startup, and then every `REGISTRATION_STAGING_CLEANUP_RETRY_SECONDS`, it looks in PostgreSQL for completed registrations whose ready staging intent is still `published` or `purge_pending` and has not changed for that long. For each one it:

1. Records the attempt time in the intent's `updated_at`, so other workers skip it and a crash only delays the next attempt.
2. Takes the object's filesystem gate and checks again that the registration is committed as `completed`.
3. Measures `incoming/<staging key>.part` and records it, in the transaction that closes the ready intent. An old release may have left a second hard link there. Recovery does not delete such a leftover, but its bytes stay in the staging quota.
4. Deletes the staged copy and marks the intent `purged`. A copy that is already gone is not an error.

An interrupted cleanup is normally finished within twice the configured delay. A failed one is retried without limit, after the same delay, and does not hold up the others. Registrations that are pending, processing, waiting for a retry, failed, or in `needs_attention` keep their content. A registration whose commit has not finished is treated as not completed. Files deleted by a user are left to the purge worker.

| Signal | Meaning |
|---|---|
| `registration_staging_cleanup.pending_count` in `/health/metrics`; `forgestruct_registration_staging_cleanup_pending` in Prometheus | Completed registrations whose staged copy is not confirmed deleted, plus old registrations whose ready intent was closed before leftover incoming links were checked. Brief nonzero values are normal. |
| `registration_staging_cleanup.oldest_pending_age_seconds`; `forgestruct_registration_staging_cleanup_oldest_age_seconds` | Time since the oldest of those registrations finished. Absent when nothing is pending. |
| `registration_staging_cleanup_deferred` | The first cleanup, right after completion, failed. Recovery will retry it. |
| `registration_staging_cleanup_recovered` | Recovery finished an interrupted cleanup. |
| `registration_staging_cleanup_recovery_failed` | A recovery attempt failed; `operation_id` and the exception type identify it. It will be retried. |
| `registration_staging_recovery_iteration_failed` | Recovery could not read or claim work, usually because PostgreSQL was unavailable. |
| `registration_storage_cleanup_iteration_failed` | Deletion of discarded or expired content could not read or claim work, usually because PostgreSQL was unavailable. |

Unlike the operation aggregates, these two metrics are not limited to the 30-day window. Alert when the oldest age stays above three times the configured delay (900 seconds by default). The application does not deliver alerts. Then:

1. Check that a registration worker is `ready`; without one, nothing is recovered.
2. Find `registration_staging_cleanup_recovery_failed` and fix the cause it names, usually permissions on the staging volume or an unexpected non-regular file at `ready/<staging key>`.
3. Wait for the next attempt, or restart the worker to look at once. An attempt made within the delay is still not repeated early.

Do not edit intents or delete staging files by hand. The maintenance command below also handles these objects after its own minimum age, so running both is safe.

## Stopped, failed, and quarantined registrations

| Status | Meaning | What to do |
|---|---|---|
| `retry_wait` | A temporary failure. The worker tries again by itself. With `malware_scanner_unavailable` the file waits for the scanner without using up attempts. | Fix the scanner or the service named by `last_error_code`. |
| `needs_attention` | The attempts are used up, or the content could not be verified or fully scanned. | Fix the cause, then retry or discard. |
| `failed` | A permanent failure, such as unusable registration data. | Usually discard and upload again. |
| `quarantined` | The scanner found malware. | See the next section. |
| `discarded` | Someone gave up the registration. Its content is deleted. | Nothing. A new upload needs a new `Idempotency-Key`. |

Project members retry and discard on the **Uploads and quarantine** page of a project. Platform operators see every project's stopped registrations on the operations page. The API equivalents are `POST /projects/{project_id}/file-registrations/{operation_id}/retry` and `/discard`, and the same actions under `/platform/file-registrations/{operation_id}`. Both accept an optional `{"reason": "..."}`.

- A retry gives a fresh set of attempts and raises the lease generation, so a worker from an earlier attempt can no longer finish the registration. It is refused with `409` when the uploaded content is already gone.
- A retry does not check the quota again, because the registration still holds its reservation. Lowering a quota, or an unknown object size, blocks new uploads only.
- A discard deletes the content permanently. If the deletion fails, the registration worker repeats it every `REGISTRATION_STAGING_CLEANUP_RETRY_SECONDS`, and the content keeps counting against the quota until it is gone. Watch `discarded_registration_objects` in `/health/metrics` (`forgestruct_discarded_registration_objects_pending`).
- Each action writes a row with the user, time, previous status, error code, and reason in the same transaction. `GET .../file-registrations/{operation_id}/events` returns them. They are removed when the file or project is purged.

Uploads that broke off before registration are deleted by the registration worker after `REGISTRATION_ABANDONED_UPLOAD_SECONDS` (one hour by default). A running upload renews its activity record every minute until it is registered, and a finished write is recorded before cleanup can reach the file, so slow uploads are not deleted. When the API process stops, the renewals stop and the age counts from the last one. The event `staging_activity_renewal_failed` means that a renewal could not reach PostgreSQL; it is tried again a minute later.

## Malware scanning and quarantine

Every upload is scanned by ClamAV before it reaches permanent storage. Staging and production refuse to start with `MALWARE_SCANNER=disabled`; the Compose deployment always uses its own `clamav` service. That service needs about 1.1 GB of memory (limit 3 GB), and outbound access to download signatures at first start and for updates. It mounts no ForgeStruct data.

After installing or changing the scanner, prove that it works. The command uses the harmless EICAR test file and touches no registered file:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml exec -T registration-worker python -m scripts.verify_malware_scanner
```

It must print four `PASS` lines. In `infrastructure/clamav/clamd.conf`, keep `MaxFileSize` equal to `MaxScanSize`: ClamAV reports an archive as clean if it had to skip a member above a lower `MaxFileSize`. `StreamMaxLength` must stay above `MALWARE_SCAN_MAX_BYTES`, which in turn must be at least `MAX_UPLOAD_SIZE_BYTES`.

- **Scanner down.** Files wait in `retry_wait` and are scanned when it is back. Nothing is published unscanned.
- **`malware_scan_incomplete`.** The file exceeds a scan limit, typically an archive that expands beyond 400 MB. It stops in `needs_attention` and is never treated as clean.
- **Malware found.** The file is `quarantined`. It has no file record, so it cannot be downloaded, processed, or searched. Workspace owners and admins, and platform operators, can scan it again or discard it. There is no way to release a file without a clean scan. For a false positive, update the signatures, then use **Scan again**.
- **Retention.** The registration worker deletes quarantined uploads automatically once `QUARANTINE_RETENTION_DAYS` (30 by default) have passed since the scan. No manager has to approve this, and it is recorded as `quarantine_expired` without a user. Before that, only a manual scan or discard ends a quarantine. Until they are deleted, they are in the staging volume and in backups of it. Handle backup sets accordingly.

Files registered before this release show **Not scanned** until you inspect them. The command identifies their format and scans them, `--limit` files at a time, and prints where to continue with `--after-id`:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml exec -T registration-worker python -m scripts.inspect_registered_files --limit 100
```

Before the M3 release, a damaged Office file could stop a registration with `content_inspection_failed`. After the upgrade, retry such a registration on the operations page or the project's file page. It then completes as a `zip` file with an extension warning. Files that already have a format keep it; the command does not identify them again.

An infected older file becomes `quarantined`: its download and processing stop at once, but it is not deleted. Delete it on the project's file page. Results of transformations are derived from scanned files and are shown as not scanned. Files are not scanned again when signatures change. ClamAV cannot see into encrypted archives and documents; such a file can be reported as clean.

## Scheduled local storage reconciliation

The `storage-reconciliation` Compose service starts with the deployment. It runs at startup and then every `STORAGE_RECONCILIATION_INTERVAL_SECONDS`, and it needs the current migrations. Each run:

- records files that no database row knows as orphans, and deletes them only once that record is older than `STORAGE_RECONCILIATION_MINIMUM_AGE_SECONDS` (both settings default to 24 hours) and a new check under the file's lock still finds no owner;
- reports files that the database expects but that are missing, after looking twice;
- reports deletions that failed, which the next run repeats;
- measures files of unknown size.

It never deletes unclassified paths, and it never repairs or removes the record of a missing file. **Before you upgrade an existing deployment to this release,** review what the first runs would delete:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml run --rm --no-deps api python scripts/storage_write_intent_inventory.py --cleanup-orphans --minimum-age-seconds 86400
```

The operations page and `GET /platform/storage/findings` show the last run and open findings. A finding closes by itself when a later run no longer confirms it.

| Signal | Alert when |
|---|---|
| `forgestruct_storage_reconciliation_last_run_age_seconds` | It is absent, or above twice the interval. |
| `forgestruct_storage_findings_open{kind="missing_object"}` | It is above 0. |
| `forgestruct_storage_findings_open{kind="cleanup_failed"}` | It stays above 0 for two runs. |

For a missing file, first check that the storage volume is mounted. Then restore the object under the same key from a verified backup set, and let the next run confirm it. If no copy exists, delete the file in ForgeStruct so that users can upload it again.

Stop the service before a coordinated backup; the backup tool refuses to run while it is active:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml stop storage-reconciliation
```

The service supports local storage only. It does not limit the physical volume or deliver alerts.

## Coordinated database and storage backup

Use the same `COMPOSE_PROJECT_NAME` and `FORGESTRUCT_ENV_FILE` as the deployment. Stop application writers and storage reconciliation first, and ensure the one-shot migration has exited; the backup tool checks that API, migration, both workers, and storage reconciliation are stopped. Choose a new host directory outside the source checkout and application volumes:

```powershell
docker compose --profile ops -f infrastructure/docker/docker-compose.yml stop api registration-worker processing-worker storage-reconciliation
uv run python scripts/database_backup.py backup-set --output-directory D:\forgestruct-backups\backup-20261224
uv run python scripts/database_backup.py verify-set D:\forgestruct-backups\backup-20261224
docker compose -f infrastructure/docker/docker-compose.yml up -d --wait
```

The set contains `database.dump`, `storage.tar.gz`, `staging.tar.gz`, and a checksum manifest. It is assembled while writers are stopped; a read-only `--require-known-sizes` inventory gate checks database/file references before snapshotting, the database dump is checked with `pg_restore --list`, and archive paths/types are validated. Copy verified sets to access-controlled, encrypted off-host storage and enforce retention externally; this repository does not schedule backups or provide off-host credentials.

For an S3-compatible destination, the backup utility uses boto3's normal credential-provider chain (such as an instance role or protected `AWS_PROFILE`). The completion manifest is uploaded last; a partial prefix is not a valid set. Configure bucket encryption, versioning, lifecycle, and access policy externally:

```powershell
uv run --group ops python scripts/database_backup.py publish-s3-set D:\forgestruct-backups\backup-20261224 --bucket <bucket-name> --prefix forgestruct/production --region us-east-1 --server-side-encryption aws:kms --kms-key-id <kms-key-id>
uv run --group ops python scripts/database_backup.py download-s3-set --bucket <bucket-name> --prefix forgestruct/production --set-id <backup-set-id> --region us-east-1 --output-directory D:\forgestruct-restore\downloaded-set
uv run python scripts/database_backup.py verify-set D:\forgestruct-restore\downloaded-set
```

Retention is an explicit, dry-run-first operation. Run it with the same Compose project and protected environment file as the backup sets; verification uses the running PostgreSQL service. Application writers do not need to be running. The tool verifies complete bundles, refuses to prune if a recognized bundle is corrupt, and keeps at least the configured minimum:

```powershell
uv run python scripts/database_backup.py prune-backup-sets --root D:\forgestruct-backups --retention-days 90 --minimum-keep 3
uv run python scripts/database_backup.py prune-backup-sets --root D:\forgestruct-backups --retention-days 90 --minimum-keep 3 --apply
```

Test a restore into a new disposable database and separate directories; this does not change the active database or named volumes:

```powershell
uv run python scripts/database_backup.py restore-set D:\forgestruct-backups\backup-20261224 --target-database forgestruct_restore_drill --output-directory D:\forgestruct-restore\drill-20261224 --confirm-disposable-target
```

Verify representative restored rows and matching object sizes/SHA-256. A successful drill proves only the tested bundle and disposable restore path; cutover into a new application project, public production restore, off-host encryption/retention, and physical-capacity enforcement remain operator responsibilities. If restore fails after target database creation, leave the database and output directory for inspection rather than deleting automatically.

## Initial owner and user provisioning

Create the first owner and workspace once. Set the following values in the process environment (or a protected one-time environment file) and run the command; the password is never a command-line argument:

```powershell
$env:BOOTSTRAP_EMAIL = 'owner@example.test'
$env:BOOTSTRAP_PASSWORD = 'replace-with-a-long-random-password'
$env:BOOTSTRAP_WORKSPACE_NAME = 'Example Workspace'
uv run python -m scripts.bootstrap_owner
```

The bootstrap command creates one user, one workspace, and an `owner` membership in one database transaction. It is not an idempotent reset tool; a duplicate email fails on the unique index. Remove the bootstrap variables from the environment after use.

For an installation that already contains workspaces/projects, do not create or select a replacement workspace. Apply the migration, provision or identify the intended user, then assign ownership to the explicit existing workspace UUID:

```powershell
$env:OWNER_WORKSPACE_ID = '00000000-0000-0000-0000-000000000000'
$env:OWNER_EMAIL = 'owner@example.test'
# Set only if this email does not already identify a provisioned user.
$env:OWNER_PASSWORD = 'replace-with-a-long-random-password'
uv run python -m scripts.assign_workspace_owner
```

The command verifies the supplied workspace and user, creates or updates that user's owner membership transactionally, and is safe to rerun. It never chooses a workspace or changes project data. Keep the command and database credentials restricted to trusted operators; ownership cannot be bootstrapped through an authenticated user-facing endpoint.

Provision additional unassigned users through a trusted operator command, then grant membership from an owner/admin account:

```powershell
$env:CREATE_USER_EMAIL = 'member@example.test'
$env:CREATE_USER_PASSWORD = 'replace-with-a-long-random-password'
uv run python -m scripts.create_user
```

Passwords must be 12–1024 characters and are hashed with Argon2id (`pwdlib`). There is no public self-registration, password-reset, MFA, or external identity-provider flow yet.

Provision the initial platform operator separately from workspace roles, using a trusted host/process environment:

```powershell
$env:PLATFORM_OPERATOR_EMAIL = 'operator@example.test'
$env:PLATFORM_OPERATOR_PASSWORD = 'replace-with-a-long-random-password'
uv run python -m scripts.provision_platform_operator
```

For an existing user, omit `PLATFORM_OPERATOR_PASSWORD`; the command grants the dedicated platform capability without changing workspace memberships. Workspace `owner`/`admin` roles do not confer operator access. The command may create the first operator account when given a password; protect its execution and database credentials as a privileged administrative action.

### Naming who runs a script

Set `ADMINISTRATION_ACTOR_EMAIL` to your own account before you run one of the four scripts above. The [audit trail](#security-audit-trail) then records your user ID with the change:

```powershell
$env:ADMINISTRATION_ACTOR_EMAIL = 'your-account@example.test'
```

The account must exist and be active; otherwise the script stops before it changes anything. The name is not checked with a password, so it documents who ran the script but does not prove it. Without the variable, for example for the first owner or in an automated setup, the script logs a warning and the event names nobody.

## Authentication and workspace access

Authenticate with `POST /auth/login`:

```json
{"email":"owner@example.test","password":"your-password"}
```

The response contains a signed HS256 bearer token and `expires_in`. Send it as `Authorization: Bearer <access_token>`; `GET /auth/me` verifies token signature, expiry, issuer, access-token type, and that the user is active. Invalid and expired tokens, unknown users, and wrong passwords return a generic authentication error.

Login attempts are limited independently by direct client IP and HMAC-pseudonymized normalized account identifier using Redis. Redis/rate-limit failures fail closed with a safe `503` response. Argon2 verification is also bounded by a per-process semaphore; saturation returns a safe `503` rather than accumulating unbounded verification work. Configure trusted-proxy handling at the ingress and do not treat untrusted forwarded headers as client identity.

Roles and capabilities:

| Role | Tenant reads | File/extraction writes | Manage membership |
|---|---:|---:|---:|
| `owner` | Yes | Yes | Yes; may grant any role |
| `admin` | Yes | Yes | Yes; cannot grant `owner` or `admin` |
| `member` | Yes | Yes | No |
| `viewer` | Yes | No | No |

Owners/admins use `GET` and `POST /workspaces/{workspace_id}/members`, `PATCH /workspaces/{workspace_id}/members/{membership_id}`, and `DELETE` on the same membership path. A workspace must retain at least one owner. Only provisioned users can be added; membership operations do not create credentials.

All existing tenant routes check workspace membership at the API boundary: project upload/registration polling, file metadata and original-content retrieval, processing-operation polling, PDF, DOCX, and XLSX extraction admission/results, and membership administration. XLSX worksheet-cell queries are scoped through the supplied file asset and its extraction; a guessed worksheet ID from another asset returns 404. A user outside a workspace gets the same generic 404 for guessed and nonexistent tenant resource IDs. An authenticated viewer attempting a write, or a non-manager accessing membership administration inside their workspace, receives 403. Authentication is intentionally a compatibility change: callers must now supply bearer tokens.

## Original file-content retrieval

`GET /files/{file_asset_id}/content` requires an authenticated workspace reader and serves only an `AVAILABLE` asset. The API resolves the storage backend recorded on the asset and inspects actual stored size/SHA-256 under the existing object gate before allocating a temporary copy. It rejects metadata/limit mismatches, copies the original into a private generated temporary directory, verifies the copied bytes again, then returns an attachment as `application/octet-stream` with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`. It does not modify the source object. Missing, deleted, tombstoned, or cross-workspace assets return the same `404`; inconsistent stored bytes return `409`. The temporary copy is removed when the response ends, also after an error or a disconnect.

## API, worker lifecycle, and shutdown

Run the API and both durable workers in separate processes:

```powershell
uv run uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
uv run python -m backend.app.workers.registration
uv run python -m backend.app.workers.processing
```

If an API startup step fails, the API runs the same cleanup sequence as a normal shutdown and then stops with the original startup error. Each cleanup failure at that point, including a cancellation, is logged as `application_startup_cleanup_failed` with its exception type and does not replace the startup error. Cancellation during normal operation or normal shutdown is not suppressed.

Workers handle `SIGINT`/`SIGTERM`, stop polling, and dispose their database resources. The processing worker and API close PDF parser admission and perform the bounded PDF execution/reaper drain before closing their shared resources. DOCX and XLSX threads are not forcibly cancelled at the per-operation timeout; they retain temporary inputs and parser slots until completion, and Python may wait for executor threads at interpreter shutdown. Durable operations remain in PostgreSQL; lease ownership and generation fencing remain authoritative. Recoverable iteration failures are logged with safe error codes and the worker continues polling. Do not interpret a worker process being alive as proof that it is making progress.

Apply Alembic migrations before starting API or worker processes; workers do not run migrations. Both workers register in `worker_processes` with `starting`, `ready`, `stopping`, and `stopped` states. The default heartbeat interval is 10 seconds and the default stale threshold is 45 seconds; the threshold must be at least twice the heartbeat interval. Heartbeat failures are logged and surfaced as stale diagnostics; the worker does not claim that a failed heartbeat canceled work. The registry is PostgreSQL-backed and diagnostic, while operation leases and fencing generations remain the ownership authority. Stopped worker records older than 30 days are pruned on worker startup; dashboards return at most 50 recent process records.

## Health and metrics

- `GET /health/live` is liveness only and does not query external dependencies.
- `GET /health/ready` checks PostgreSQL, Redis, and local permanent/staging storage with bounded timeouts. Its response reports only `available`/`unavailable` statuses; it does not return connection details or secrets. A configured non-local permanent storage backend is reported unavailable because no such backend is implemented.
- `GET /health/metrics` requires the explicit platform-operator capability; workspace roles alone are insufficient. It exposes system-wide aggregates, not tenant data: registration/processing counts by status, retry counts, the complete backlog of each queue (`operation_backlog`), average recorded attempt duration and sample count, expired processing leases, the pending registration staging-cleanup count and oldest age, and worker-process readiness/staleness by type with recent heartbeat ages.
- `GET /health/metrics/prometheus` requires the same platform-operator capability and returns Prometheus text exposition format `0.0.4` for the complete backlog, operation aggregates, the registration staging-cleanup backlog, and worker active/stale/state counts. Unlike the JSON diagnostics, it omits per-worker heartbeat ages. The output uses only operation type, status, worker type, and worker state labels; it never includes worker IDs or tenant identifiers. Restrict this endpoint at the network ingress as well. Do not give a scraper an operator token: it could also retry and recover operations. [`M11_PRODUCTION_READINESS.md`](M11_PRODUCTION_READINESS.md#metrics-collection-and-alert-delivery) describes the credential a deployment needs.

Metrics are calculated on request, and every value is a gauge. There are two kinds:

- **Throughput** covers operations created in the last 30 days: status counts, retry totals, and attempt durations. The names end in `_30d`. Duration averages include only rows with both attempt timestamps, so crashed and recovered attempts are excluded.
- **Unfinished work** covers every operation, however old. An age is absent when no operation is in that state.

| Prometheus metric | Meaning |
|---|---|
| `forgestruct_operations_active{operation_type,status}` | Pending, processing, and retry-wait operations |
| `forgestruct_oldest_pending_operation_age_seconds` | Time since the oldest pending or retry-wait operation was created |
| `forgestruct_oldest_claimable_operation_age_seconds` | Longest time an operation has been ready to claim: pending, or with a retry that is due |
| `forgestruct_operation_retries_due`, `forgestruct_oldest_due_retry_age_seconds` | Retries whose time has come, and how long the oldest has waited since |
| `forgestruct_oldest_active_attempt_age_seconds` | Time since the oldest unfinished attempt started |
| `forgestruct_operation_expired_leases` | Processing operations whose lease expired and was not reclaimed yet. It replaces `forgestruct_processing_expired_leases_30d`. |
| `forgestruct_active_attempts_without_live_worker` | Attempts with a valid lease whose worker has no fresh heartbeat |
| `forgestruct_operations_needs_attention`, `forgestruct_operations_exhausted` | Operations that wait for a person, and those of them without attempts left |
| `forgestruct_newest_exhausted_operation_age_seconds` | Time since an operation last ran out of attempts |
| `forgestruct_worker_processes_active{worker_type}` | Workers with a fresh `ready` heartbeat |
| `forgestruct_transfers_active{direction}`, `forgestruct_transfers_limit{direction}` | Used and available upload and download slots of the API process that answers |
| `forgestruct_volume_total_bytes{volume}`, `forgestruct_volume_free_bytes{volume}`, `forgestruct_volume_reserve_bytes{volume}` | Size, free space, and reserve of the `storage`, `staging`, and `temporary` volume of the API process that answers |

`operation_type` is `registration` or `processing`. The JSON fields `oldest_pending_age_seconds` and `expired_processing_leases` also cover every operation now.

### Alert rules

[`forgestruct-operations.rules.yml`](../infrastructure/prometheus/rules/forgestruct-operations.rules.yml) contains the alerts. The application does not run Prometheus or deliver alerts; a deployment loads this file (M11).

| Alert | Fires when | Why this threshold | What to do |
|---|---|---|---|
| `ForgeStructOperationMetricsMissing` (critical) | No metrics for 5 minutes | Several failed scrapes in a row. Without metrics, no other alert can fire. | Check the API, the scrape credential, and PostgreSQL. |
| `ForgeStructWorkerTypeUnavailable` (critical) | No ready worker of a type for 2 minutes | A heartbeat is stale after 45 seconds, and a restart takes less than 2 minutes. | Check the worker process and its logs, then restart it. |
| `ForgeStructBacklogOverdue` | An operation has been ready for more than 15 minutes, for 10 minutes | Workers poll every 2 seconds. The 10 minutes ignore an old operation that was requeued and is claimed normally. | Check whether workers are busy, stuck, or too few. |
| `ForgeStructActiveAttemptStale` | An attempt has run for more than 30 minutes, for 5 minutes | The longest default time limit is 5 minutes. Raise the threshold if you raise a limit, such as the malware scan's, above 30 minutes. | Find the operation on the operations page, then look at its worker's logs. |
| `ForgeStructActiveAttemptWithoutLiveWorker` | An attempt with a valid lease has no live worker for 5 minutes | A lease lasts 2 minutes, so the worker still renews it although its heartbeat stopped. | Check the worker. Do not requeue the operation: its worker may still finish it. |
| `ForgeStructLeasesExpired` | A lease has been expired for 15 minutes | Workers normally reclaim expired leases within seconds. | Check that workers are running and claiming. An operator can recover the operation. |
| `ForgeStructOperationsExhausted` | An operation ran out of attempts in the last 24 hours | Such an operation stays that way, so an alert on the total would never clear. | Read its error code on the operations page and fix the cause. |
| `ForgeStructVolumeFull` (critical) | Free space is at or below the reserve for 2 minutes | From this point on, uploads are refused. | See [When a volume is full](#when-a-volume-is-full). |
| `ForgeStructVolumeAlmostFull` | A storage or staging volume has less than 10% free for 15 minutes | It leaves time to act before uploads are refused. | Free space or enlarge the volume. |

Test the rules after changing them. The `backend` CI job runs the same tests:

```powershell
docker run --rm --entrypoint promtool -v "${PWD}/infrastructure/prometheus:/prometheus-rules:ro" prom/prometheus:v3.13.7 test rules /prometheus-rules/tests/forgestruct-operations.test.yml
```

Worker gauges report the current bounded registry snapshot. Attempt timestamps use database time. Older attempts before Sprint 9 have no duration sample.

## Logs and request diagnostics

HTTP responses include an `X-Request-ID`. A valid incoming UUID request ID is preserved; malformed IDs are replaced with a generated UUID. Application JSON logs use allowlisted fields and safe event codes. Operational identifiers can include `request_id`, `workspace_id`, `project_id`, `file_asset_id`, `operation_id`, and `worker_id`; failure events may include a fixed `error_code` and retry outcome/time.

The formatter does not emit raw log messages, interpolation arguments, exception text/tracebacks, arbitrary `extra` values, passwords, bearer tokens, document text, or file metadata. This safety applies to the configured application JSON handler; deployments must not attach an alternate handler that serializes raw `LogRecord` objects.

The logger `forgestruct.security` reports refused requests: `authentication_failed` (401), `authorization_denied` (403, and 404 for a resource of another workspace), and `request_throttled` (429, once for each client and minute). They contain the request ID, the method and path, the source address, and the user ID if the token is valid. A failed login contains a keyed digest of the account instead of its email address. Decide how long to keep this log, because it contains IP addresses.

## Security audit trail

`GET /platform/security/audit-events` lists the recorded changes, newest first. It needs the platform-operator capability and accepts the filters `action`, `workspace_id`, and `actor_user_id`, with `limit` and `offset`.

Recorded are membership changes, requested deletions of files and projects, requested AI analyses, and users, workspaces, and platform operators created by the administration scripts. Each event is written in the transaction of the change. If it cannot be written, the change fails. Reading files and refused attempts are not recorded here.

Every event has a `request_id`: the ID of the API request, or one ID for each run of an administration script. For a script, `actor_user_id` is the user named in [`ADMINISTRATION_ACTOR_EMAIL`](#naming-who-runs-a-script), or empty.

Database triggers refuse to update, delete, or truncate the events, and the events outlive the user, file, project, and workspace they name. This stops the application and mistakes. It does not stop someone who holds the application's database credentials, because that role owns the table and can disable the triggers. [What the audit trail protects against](M10_EXIT_CRITERIA.md#what-the-audit-trail-protects-against) lists the limits. There is no retention limit. The downgrade of `e8b47d2c6a19` refuses to run while events exist. If you must downgrade under an approved retention procedure, stop the API and the workers, export the events, empty the table as its owner, and downgrade:

```sql
ALTER TABLE security_audit_events DISABLE TRIGGER USER;
DELETE FROM security_audit_events;
```

## Retry and stuck-operation investigation

Use the platform-operator dashboard and `/health/metrics` (JSON) or `/health/metrics/prometheus` (scrape format) to see queue counts, due retry backlog, oldest due retry age, expired processing leases, worker readiness, stale heartbeats, and recent safe failures. The operator endpoints `GET /platform/processing-operations`, `GET /platform/processing-operations/{operation_id}`, and `GET /platform/processing-operations/dashboard` provide bounded inspection; the detail response includes lease generation, recovery count, last recovery time, and sanitized failure information. Ordinary workspace users cannot access these platform-wide routes.

`POST /platform/processing-operations/{operation_id}/retry` schedules `failed` operations that remain under the attempt limit and whose file state is eligible. It also accepts file operations that [a full disk exhausted](#retrying-operations-that-a-full-disk-exhausted), once there is free space. `POST /platform/processing-operations/{operation_id}/recover` accepts only an expired `processing` lease with an eligible file state; it fences the old owner, records recovery, and schedules retry or transitions exhausted work to `needs_attention`. Both actions use PostgreSQL row locks and database time, return `409` when current state is ineligible, and leave storage objects/write intents intact. An ordinary retry does not reset attempt history. Both actions require a JSON body with a `reason` of 1 to 500 characters. A missing, blank, or longer reason returns `422` and changes nothing. [Blank reasons](M7_EXIT_CRITERIA.md#blank-reasons) lists the characters that do not count as text.

`GET /platform/processing-operations/events` lists the recorded retries and recoveries, newest first, and accepts `operation_id` and `project_id` filters. Each event stores the actor, the reason, the error code, and the status and lease before and after. `retry_requested` and `recovery_requested` come from an operator. `lease_reclaimed` and `attempts_exhausted` come from a worker and have no user. The history is written in the transaction that changes the operation, cannot be changed or deleted, and remains after the operation, file, project, or user is gone. Reasons are kept permanently, so do not put personal data in them.

For registration-specific failures, use the registration operation status and existing registration recovery behavior; the platform-processing action endpoints do not mutate registration operations.

Registration and processing attempt counts, lease state, `next_attempt_at`, safe `last_error_code`, and lease generation remain in PostgreSQL. Do not manually clear leases, edit generations, or remove possibly valid objects to recover work. `needs_attention` requires an operator decision; there is no action that bypasses the normal fenced worker publication path.

## Optional AI analysis

AI is opt-in. The default `AI_PROVIDER=none` requires no provider key and leaves upload, registration, deterministic extraction, transformations, and project inventory fully functional. `AI_PROVIDER=mock` selects the deterministic no-network provider and is permitted only with `APP_ENV=development` or `APP_ENV=testing`; staging/production configuration rejects it. `AI_PROVIDER=gemini` configures the official Gemini Interactions REST adapter; missing credentials do not prevent application startup, but `/ai/capabilities` reports `unavailable` and admission returns `503` until credentials are configured. No provider request is made during startup or by the normal deterministic-processing paths.

| Environment variable | Default | Purpose |
|---|---:|---|
| `AI_PROVIDER` | `none` | `none`, local/test-only `mock`, or `gemini`; no implicit fallback is performed. |
| `GEMINI_API_KEY` | unset | Backend-only secret for Gemini; load it through the deployment secret manager. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Provider model identifier. |
| `AI_REQUEST_TIMEOUT_SECONDS` | `45` | Bounded provider request timeout. |
| `AI_MAX_CONCURRENT_REQUESTS` | `1` | Per processing-worker process concurrent provider calls. |
| `AI_MAX_INPUT_BYTES` | `32768` | Maximum serialized, selected evidence context. |
| `AI_MAX_FILE_EXCERPT_BYTES` | `8192` | Maximum source size/excerpt bytes for small whitelisted text/config files. |
| `AI_MAX_OUTPUT_TOKENS` | `2048` | Provider output-token cap. |
| `AI_MAX_RESPONSE_BYTES` | `65536` | Maximum provider response bytes. |
| `AI_MAX_FILES_PER_ANALYSIS` | `10` | Maximum selected project sources. |
| `AI_MAX_DAILY_REQUESTS_PER_PROJECT` | `25` | Rolling daily project admission limit; idempotent repeats do not consume additional requests. |

Example configuration uses the normal application environment/secrets mechanism; do not put a real key in `.env.example`, source control, logs, or command history. Restart the processing worker after configuration changes. Gemini uses HTTPS egress to `generativelanguage.googleapis.com`; the provider adapter uses `store=false`. Provider quotas, model availability, free tiers, retention, and data-processing terms may change and must be checked against current Google account/region terms. No provider is selected automatically if Gemini is unavailable or over quota.

### AI API and operations

- `GET /ai/capabilities` is authenticated and returns only enabled/available state, supported analysis kinds, and the maximum selectable file count.
- `POST /ai/projects/{project_id}/ai-analyses` requires a project writer, one of the supported analysis kinds, selected available file IDs from that project, and accepts an `Idempotency-Key`. It returns `202` after writing the AI provenance row and normal `AI_ANALYSIS` processing operation.
- Project readers can use `GET /ai/projects/{project_id}/ai-analyses` and `GET /ai/projects/{project_id}/ai-analyses/{analysis_id}` to observe operation status and validated result data. These routes never return provider credentials.
- `GET /ai/platform/diagnostics` requires the existing platform-operator capability. Detailed provider configuration is not exposed to regular workspace members.
- AI work appears in the existing `/platform/processing-operations` dashboard and `GET /health/metrics` aggregate counts. Retry, expiry recovery, fencing, and exhausted-attempt `needs_attention` behavior use existing processing-operation controls; inspect selected-source failures before retrying.
- `AI_RATE_LIMITED`, provider timeouts, and transient service failures use the configured processing retry/backoff policy. Authentication/configuration failures, malformed structured output, quota exhaustion, invalid evidence, and exceeded input limits are permanent or intervention outcomes; quota exhaustion is not retried indefinitely.

The worker first reuses available deterministic extraction and inventory data. Without stored extraction, only small checksum-verified UTF-8 prefixes of selected whitelisted text/config files are copied via the storage abstraction; archives and binary files are not sent. Sensitive filenames are excluded and common secret formats are redacted. This is a best-effort defensive boundary, not a guarantee against prompt injection or accidental disclosure; file contents remain untrusted, output is advisory, and no generated code, commands, or reconstruction instructions are executed. `ai_analyses` stores selected source IDs/names/hashes, a context digest, validated result, provider/model, usage metadata, and operation timestamps; it does not persist complete prompts or file bodies. Deleting any selected source cancels/fences the associated analysis and clears its result while the normal storage cleanup proceeds.

The M8 migration `c8d41e7f2a90` adds the analysis table and allows the AI operation type in the existing processing-operation constraint. It was verified on a fresh disposable PostgreSQL database; do not apply M8 migrations to an unverified shared development database. Downgrading this revision drops persisted AI analysis data and restores the previous operation-type constraint; export any required analysis history before an approved rollback.

Live Gemini smoke testing is optional and was not performed for this verification because no API credential was available. All automated provider and worker integration tests use mocked responses and make no paid/live provider calls.

## PDF processing safety and limits

PDF parsing is performed in a spawned child process. The parent enforces configured input bytes, page count, extracted-text bytes, and wall-clock execution time. On cleanup, termination and kill escalation each use bounded joins; pipe endpoints are closed, and the process handle is closed only after the child is confirmed stopped. A child still alive after those attempts is transferred, with its process handle and result directory, to the single PDF reaper. The reaper checks children at a fixed 0.1-second interval; persistent survivors remain explicitly tracked rather than being reported as terminated. A sentinel-based wait was not adopted because a single cross-platform waiter must also be woken when the registry adopts new children; the bounded polling loop remains the simpler one-thread handoff while preserving ownership. The parser execution registry retains its input temporary directory and admission slot until worker use and any child ownership are resolved. Invalid/encrypted/unsupported documents and configured limit violations are permanent failures; process startup, IPC, parser overload, and unexpected infrastructure failures use safe retryable classifications. Cleanup errors do not replace a primary processing exception.

Both API lifespan and processing-worker shutdown close parser admission before starting the bounded drain. `PROCESSING_PDF_SHUTDOWN_DRAIN_SECONDS` defaults to `5.0`; settings validation accepts finite values greater than or equal to zero. If the deadline expires, shutdown logs safe counts of active executions and unresolved child survivors and leaves their records, process handles, and directories owned; expiry does not terminate a running thread or a persistent child. The single reaper continues checking unresolved children at its fixed interval while the process remains alive. `asyncio.run()` shuts down its loop's default executor, not this separate process-wide parser executor. Python's executor/interpreter shutdown hooks may still wait for running executor threads, and multiprocessing may perform additional child cleanup at interpreter exit; neither the application drain nor Python provides a hard process-exit deadline here. A child that never exits remains tracked and retains its resources until process termination or external intervention.

The child-process boundary makes bounded termination attempts practical, but it does **not** impose an OS memory cap, CPU quota, syscall sandbox, or filesystem sandbox. A parser can consume substantial memory before a per-page text limit is observed, and a surviving child may continue running. Do not claim hard memory/CPU isolation; use OS/container-level limits at deployment if those guarantees are required. Originals remain immutable; processing uses a temporary copy.

## DOCX processing safety and limits

DOCX parsing uses a process-wide `ThreadPoolExecutor` with two parser slots and non-blocking admission; saturated work fails retryably instead of growing an unbounded queue. `python-docx` opens the package without extracting its members to the filesystem. The parser bounds input bytes, member count, declared expanded bytes, extracted UTF-8 bytes, block count, table-cell count, and async wall-time wait. The async timeout does not terminate a running thread: its admission slot and temporary input remain owned until parsing returns, and repeated slow parses can temporarily reduce DOCX capacity. A Python thread provides no hard memory/CPU cap or OS sandbox; deploy container/OS limits where those guarantees are required. Original files remain immutable.

## XLSX processing safety and limits

XLSX is independently validated as an OOXML spreadsheet package during extraction; detection is not a substitute for worker validation. The parser rejects arbitrary ZIPs, other OOXML content types (including XLSM, XLTX, and XLSB), duplicate or unsafe entries, encrypted parts, external relationships, missing relationship targets, malformed XML, and configured resource-limit violations. No archive member is extracted to a filesystem path. Worksheet XML is streamed and actual cell coordinates/counts are enforced rather than trusting declared dimensions. Values and formulas are capped; formulas are never executed. Cached values, when present, are returned only as workbook-stored values and can be stale.
## Plain-text processing safety and limits

Plain-text extraction accepts strict UTF-8 and BOM-marked UTF-16. Invalid byte sequences, NUL/binary content, and unsupported control characters fail without persisting an extraction result. The parser uses two process-wide thread slots with non-blocking admission; overload is retryable, while malformed/unsupported input and configured resource-limit failures are permanent. Stable limit codes include `TXT_INPUT_LIMIT_EXCEEDED`, `TXT_OUTPUT_LIMIT_EXCEEDED`, `TXT_LINE_LIMIT_EXCEEDED`, and `TXT_PROCESSING_TIMEOUT`; `TXT_UNSUPPORTED_ENCODING` and `TXT_MALFORMED` identify unsupported or malformed content.

Defaults are `PROCESSING_TXT_MAX_INPUT_BYTES=20971520` (20 MiB), `PROCESSING_TXT_MAX_OUTPUT_BYTES=20971520` (20 MiB), `PROCESSING_TXT_MAX_LINES=100000`, and `PROCESSING_TXT_TIMEOUT_SECONDS=60`. Input is copied to a private temporary directory and never changes the stored original. Timeout/cancellation does not terminate a running thread or release its input/admission slot early; these limits do not provide hard OS memory/CPU isolation. Public status pages expose safe error codes and fixed guidance, not stored diagnostic text.


The process-wide XLSX thread pool has two slots and rejects excess admission immediately (`XLSX_PARSER_OVERLOADED`, retryable). Stable permanent error codes include `XLSX_UNSUPPORTED_FORMAT`, `XLSX_INVALID`, `XLSX_INPUT_LIMIT_EXCEEDED`, `XLSX_ARCHIVE_ENTRY_LIMIT_EXCEEDED`, `XLSX_ARCHIVE_SIZE_LIMIT_EXCEEDED`, `XLSX_XML_PART_LIMIT_EXCEEDED`, `XLSX_WORKSHEET_LIMIT_EXCEEDED`, `XLSX_DEFINED_NAME_LIMIT_EXCEEDED`, `XLSX_STYLE_LIMIT_EXCEEDED`, `XLSX_CELL_LIMIT_EXCEEDED`, `XLSX_COORDINATE_LIMIT_EXCEEDED`, `XLSX_SHARED_STRINGS_LIMIT_EXCEEDED`, `XLSX_CELL_CONTENT_LIMIT_EXCEEDED`, `XLSX_OUTPUT_LIMIT_EXCEEDED`, `XLSX_XML_DEPTH_LIMIT_EXCEEDED`, and `XLSX_PROCESSING_TIMEOUT`. Unexpected `XLSX_EXTRACTION_FAILED` infrastructure errors are retryable; `XLSX_ASSET_INTEGRITY_ERROR` and `XLSX_EXTRACTION_INTEGRITY_ERROR` are integrity dispositions, and fencing failures never persist stale results. Public operation errors expose safe codes/messages only.

`openpyxl` is opened with `read_only=True` and closed in a `finally` path. Read-only mode still loads shared strings and workbook-level metadata into memory; the parser also validates and decodes shared strings within configured byte limits. The worksheet pass is streamed, but the normalized result and database output consume memory. The timeout cannot forcibly stop a Python thread, and configured bytes/cell/output bounds do not guarantee hard CPU/RSS limits or an OS sandbox. Apply container/OS restrictions if hard isolation is required. The original workbook is never modified.

## Transformation engine safety and limits

Every discovered transformation is admitted through the source file's project and the existing `XLSX_CSV_TRANSFORMATION` processing operation. PostgreSQL owns request state, retry scheduling, lease generations, and output publication metadata; Redis and workers are not authoritative. The worker validates the source format and availability, verifies the immutable source checksum before CSV/JSON conversion, and requires completed checksum-matched XLSX extraction for XLSX → JSON. Existing fenced completion and storage write intents prevent stale workers from publishing competing results.

CSV/JSON transformation inputs use the configured `PROCESSING_CSV_MAX_INPUT_BYTES`, `PROCESSING_CSV_MAX_ROWS`, `PROCESSING_CSV_MAX_COLUMNS`, `PROCESSING_CSV_MAX_CELLS`, and `PROCESSING_CSV_MAX_CELL_BYTES` limits. CSV, JSON, and HTML output uses `PROCESSING_CSV_MAX_OUTPUT_BYTES`; XLSX output uses `PROCESSING_XLSX_MAX_OUTPUT_BYTES`. JSON nesting is capped at 64 levels. XLSX generation additionally respects spreadsheet row/column maxima. These application bounds do not provide a hard process RSS/CPU quota; very large but permitted inputs still consume parser and output memory, and deployment-level container limits remain advisable.

The registry-backed endpoints are `GET /projects/{project_id}/transformation-capabilities`, `POST /files/{file_asset_id}/transformations`, `GET /files/{file_asset_id}/transformations/{transformation_id}`, and the matching `/content` route. Submission requires an idempotency key and project writer access; status/download require file reader access. A user-visible retry creates a new idempotent transformation request rather than mutating an existing terminal operation. Downloads verify the published asset's configured maximum size and SHA-256 in a private temporary directory; generated filenames and extensions come from the trusted capability and persisted output metadata.

CSV-to-XLSX explicitly writes all cell values as strings, and JSON-to-XLSX also retains JSON-to-CSV formula-prefix protections; neither evaluates formulas. XLSX-to-JSON returns sparse row/column coordinates and cached values only. JSON/CSV-to-HTML escapes untrusted content, emits no scripts or source-generated links, and uses a restrictive CSP. There is no HTML-to-file conversion, format chaining, PDF/DOCX conversion, or inline output preview in M6.

## Sessions

The web application keeps the access token in memory only. It is never written to a cookie, to local storage, or to session storage, so a script that runs in the page later cannot find it there. The consequence is that a reload, a new tab, or a closed browser ends the session. After the next sign-in the application opens the address that was requested, with its query and fragment. Sessions that survive a reload need a server-side session design, which is [not part of this release](reviews/SPRINT_14_FINAL_REVIEW_HANDOFF.md).

## Isolated reconstruction validation (M12.5)

M12.5 adds an unpublished internal validation broker. The broker is the only Compose service with `/var/run/docker.sock`; the processing worker calls it on `forgestruct-validation-control` with a dedicated token loaded from a protected file. The broker has no application env file, database/Redis/provider credentials, storage volume, or application data-network attachment. Do not publish a broker port or attach it to the application data/edge network. The worker must not be granted a runtime socket.

Before enabling the broker:

1. Generate a dedicated high-entropy URL-safe token of at least 43 characters. Store it as `validation_broker_token` in a protected directory containing no other files, and set `VALIDATION_TOKEN_SECRET_DIRECTORY` to that directory's absolute host path. Do not put the token value in `.env`, the shared application environment, or command-line arguments. Compose mounts the directory read-only only into the processing worker and broker. On POSIX, grant access only to the deployment account and container UID/GID `10001` (for example directory `root:10001` mode `0750` and file `root:10001` mode `0440`). On Windows, use a protected ACL and verify the mounted file is readable by container UID 10001.
2. Configure `DOCKER_SOCKET_GID` for the group that can access the local Docker socket. The broker runs as UID/GID `10001:10001` with that supplementary group, no capabilities, `no-new-privileges`, read-only root, a bounded `/tmp` tmpfs, and the internal control network. If the socket group or daemon controls are unsupported, the broker remains unavailable and validation fails closed.
3. Build the executor image using the `validation-build` Compose profile and set `VALIDATION_EXECUTOR_IMAGE` to the returned local `sha256:` image ID. The broker never pulls an executor image during a run. Rebuild and update the configured ID together when changing Node, TypeScript, or the fixed runner. An empty image ID is accepted only for image construction; broker startup rejects it.
4. Configure limits only within the model's hard maxima. The broker accepts at most 17.5 MB per request and 30 seconds per upload by default. Executor defaults are 0.5 CPU, 256 MiB memory with no additional swap, 64 processes, 16 MiB scratch tmpfs, 16 MiB aggregate source, 4 MiB per file, 256 files, 64 KiB output/logs, two concurrent runs, and a 60-second command deadline. The broker process itself is Compose-bounded to 0.5 CPU, 512 MiB memory, 64 PIDs, and a 64 MiB `/tmp` tmpfs.
5. Start or recreate only the intended Compose services after setting the secret path, image ID, and socket group. Verify `validation-broker` is healthy and inspect its effective mounts, networks, published ports, user, capabilities, and read-only state before enabling workflow invocation.

The executor uses separate Docker-managed volumes populated through bounded archive transfer; it does not bind-mount a worker path. The validator has `network_mode=none`, non-root identity, no privileges/capabilities, read-only root and input volume, default seccomp, no-new-privileges, memory/CPU/PID limits, bounded no-exec tmpfs, and capped logs. The broker inspects actual container settings before execution. Its Docker socket is still a host-control capability; do not treat these controls as protection against a compromised broker or daemon.

Operational checks and recovery:

- Inspect health without exposing secrets: `docker compose ps validation-broker processing-worker`; review safe broker error classifications with `docker compose logs --tail 100 validation-broker`.
- The broker has no host-published port. Worker/broker communication is only on the dedicated internal network; execution containers use no network. The separate token directory should contain only `validation_broker_token`; settings validation rejects directories containing other files.
- On broker restart, a startup sweeper removes stale containers and volumes carrying `org.forgestruct.validation.managed=true`. Review only those labeled resources if cleanup fails; do not prune unrelated Docker resources or volumes.
- Executor processes are wrapped by trusted GNU `timeout` as well as a broker-side deadline. If the broker is killed, the executor process self-terminates at its in-container deadline; the restarted broker sweeps residual containers/volumes. A daemon/host outage can delay cleanup and requires operator verification after recovery.
- `tests/integration/test_validation_runtime_integration.py` exercises and inspects a real Docker runtime when available. `tests/integration/test_validation_compose_broker_integration.py` is an opt-in live Compose smoke test; set `FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER` to a test broker's exact name/ID only for that run. Fake-runtime tests are not isolation proof.

The worker runs the security, type-check, and build gates of every generated project through this broker. No public route accepts code to validate. See [`M12.5_ISOLATED_VALIDATION_EXECUTION.md`](M12.5_ISOLATED_VALIDATION_EXECUTION.md) for the threat model and residual risks.

### Limits of a generated project

The limits of step 4 apply to the **generated** project, not only to the upload. It contains the browser files of the source once each, at most one more copy for a page that stays a source document, and about 10 generated files plus one for each page. The worker checks the limits before it stores the project, so a source that is too large fails in the generation stage, once, with the name of the limit:

| Failure code | Default limit | Setting |
|---|---|---|
| `GENERATED_PROJECT_FILE_COUNT_LIMIT_EXCEEDED` | 256 files | `VALIDATION_MAX_FILES` |
| `GENERATED_PROJECT_FILE_SIZE_LIMIT_EXCEEDED` | 4 MiB for one file | `VALIDATION_MAX_FILE_BYTES` |
| `GENERATED_PROJECT_TOTAL_SIZE_LIMIT_EXCEEDED` | 16 MiB for all files | `VALIDATION_MAX_SOURCE_BYTES` |

The defaults are also the maxima. A setting can only make a limit smaller, and the broker and the worker need the same value.

### When a reconstruction run fails

The run page shows the code and its explanation. The results of each check are listed below it.

| Failure code | Meaning | What to do |
|---|---|---|
| `GENERATED_VALIDATION_BROKER_UNAVAILABLE` | The worker has no broker, or the broker does not answer. The files are not the cause. | Check that the broker runs and that `VALIDATION_BROKER_URL` and the token are set for the processing worker. Then retry the run. |
| `GENERATED_VALIDATION_INCOMPLETE` | A check reached its time or memory limit, or its container could not be removed. | Look at the broker log. Retry the run when the machine is less busy. |
| `GENERATED_VALIDATION_FAILED` | A security, type, or build check found a problem. | Read the findings of the check. |
| `GENERATED_PROJECT_*_LIMIT_EXCEEDED` | The project is larger than the isolated checks allow. | Remove or compress files. A retry of the same files fails again. |
| `NO_RECONSTRUCTABLE_PAGE` | The upload has no HTML page. | Upload the files of a web page, including its HTML file. |
| `SOURCE_APPLICATION_NOT_SUPPORTED` | The application needs npm packages other than React. The message names them. | Not supported. Upload the built site instead, if there is one. |
| `SOURCE_PAGE_BLANK` | The opening page shows nothing unless code runs that ForgeStruct could not rebuild. | Check that the upload contains the source files that the page loads. |

### Releasing, disabling, and rolling back reconstruction

- **Release:** rebuild the executor image and set `VALIDATION_EXECUTOR_IMAGE` to its new ID **together with** the new application version. The profile version changed, and the broker refuses results of an executor with another version.
- **Disable generation:** stop `validation-broker`. Reconstruction runs then fail at validation and produce no package. Analysis-only runs, published revisions, and downloads keep working. Failed runs can be retried later.
- **Disable AI-assisted repair:** it is off for every run unless a person allows it, and without a configured provider it never runs. The deterministic repair does not need it.
- **Roll back:** stop the API and the workers, cancel or finish running jobs, downgrade `c9d4e7f1a820`, and restore the earlier version with its executor image. The downgrade refuses to run if the audit trail records an allowed AI repair, because that trail must not be changed. Published revisions and packages stay readable.

## Known limitations

- No self-service account registration, password recovery, MFA, OAuth/OIDC, API-key authentication, or fine-grained per-operation permissions.
- Membership management is workspace-wide; there is no invitation lifecycle. Changes are in the [security audit trail](#security-audit-trail).
- Metrics are synchronous aggregate database queries over a 30-day indexed rolling window. The Prometheus-compatible endpoint does not configure production scraping, time-series retention, or alert delivery.
- Local storage is the only implemented storage backend; readiness correctly fails for unsupported permanent backends.
- Storage reconciliation reports missing files but does not restore them, and it supports the local backend only.
- Parsers run in child processes with limits on time, memory, CPU, and output, and on Linux also in a Landlock and seccomp sandbox. Nobody has reviewed whether a parser could escape its container.
- Authorization covers the API routes currently present; future tenant routes must add an appropriate reusable dependency and regression test.

## Migration rollback warning

Downgrading revision `f0e2d17c8a9b` removes TXT extraction results/operation history and the shared provenance columns added to existing extraction results. Export any TXT content and provenance needed for retention before rollback.

Downgrading revision `9b20f81d3a6c` drops the `users` and `workspace_memberships` tables, including all password hashes and workspace roles. This removes application access to every workspace, including existing workspace/project data, which remains in the earlier schema but has no application owner assignment. Before rollback, take and verify a database backup and separately export any identity data needed for later restoration. The downgrade is intentionally destructive and is not guarded by a nonstandard Alembic refusal mechanism.

Downgrading revision `c3f1978a4d21` also removes the `is_platform_operator` capability and both metrics indexes. Export the platform-operator grants before that rollback and re-provision them after re-upgrade; no user or workspace rows are removed by this later revision.

Downgrading revision `3e7268d45f91` removes DOCX result tables. It also restores a PDF-only processing-operation constraint and therefore cannot be applied while DOCX processing-operation rows remain. Export any DOCX results needed before rollback and do not delete durable operation history without an approved recovery plan.

Downgrading revision `a11c5c7e902d` removes XLSX result tables and restores the PDF/DOCX-only operation constraint. Its preflight refuses downgrade while any XLSX operation history or extraction result exists; it does not delete durable rows. Before rollback, export required XLSX results/history and follow an approved retention procedure. An offline SQL-only downgrade is refused because it cannot perform the data-loss preflight.

Downgrading revision `4d91c73a8ef2` removes the project-scoped XLSX-to-CSV idempotency column and restores globally unique idempotency keys. Its preflight refuses the downgrade if any idempotency key is used by more than one project, because global uniqueness could not be restored; the refused downgrade leaves transformation records and generated assets intact. Do not remove transformation or output-asset records merely to make this rollback pass without an approved data-retention procedure.

Downgrading revision `7a34d9c2e501` removes worker-process liveness history. Stop API and worker processes before applying this downgrade; it does not delete durable operation rows, retry schedules, storage objects, or storage write intents.

Downgrading revision `b6e2c94d1f70` removes the history of retries and recoveries. Stop API and worker processes before applying this downgrade: this version writes to that table, so its recoveries and lease reclaims fail once the table is gone. As a safeguard, the downgrade first takes an exclusive lock on the table, which waits for events that are being written, and then refuses to run if any event exists. Export the events and drop the table deliberately only under an approved retention procedure. The upgrade only adds the table and changes no existing row.

Revision `d3a81f5c2e47` replaces the database rule that an operator event needs a reason with one that does not depend on the database locale. A database that already ran `b6e2c94d1f70` needs only the normal `alembic upgrade head`; do not downgrade it first. The upgrade keeps every event, but it locks the event table; see the rollout notes below. If operator events with a blank reason exist, it prints a notice and leaves the constraint `NOT VALID`. New events are still checked, and backups and restores work. Do not edit or delete the old events to validate it. Downgrading this revision changes nothing except the recorded revision: the events and the rule stay, and the previous version works with them.

Downgrading revision `c9d4e7f1a820` removes the record of which reconstruction jobs allowed AI-assisted repair. It refuses to run if the audit trail contains such a choice.

Downgrading revision `a6c2e84b1d35` restores the rule that only events of API users name a person. It refuses to run if a script event names one, because the audit trail must not be changed. Downgrading `f3a9c15d7e20` removes only the workers' latest free-space report.

### Rolling out revision `d3a81f5c2e47`

Plan a maintenance window for this upgrade on a production database:

- **Lock.** It takes an `ACCESS EXCLUSIVE` lock on `processing_operation_events`, which blocks every read and write of that table. It first waits for transactions that already use the table, and new ones queue behind it.
- **Duration of the lock.** The lock is held until the migration transaction commits. `alembic upgrade head` runs all pending revisions in one transaction, so later revisions in the same run extend it.
- **Scans.** The upgrade looks for operator events without a usable reason, and if there are none, it validates the constraint. Each step can scan the whole table while the lock is held.
- **What waits.** Manual retries and recoveries, workers that reclaim an expired lease or find an operation without attempts left, and requests for the event history.

The time depends on the size of the table, the storage, and the other transactions. It has not been measured on production-sized data, so do not assume that it is short. Before the rollout, check the size, and time the upgrade on a restored copy of the production database:

```sql
SELECT count(*), pg_size_pretty(pg_total_relation_size('processing_operation_events'))
FROM processing_operation_events;
```

Choose the window from that measurement. Stopping the API and the workers during the upgrade avoids blocked requests and claims.

## Durable storage-intent cutover and inventory

Revision `d04e2bc597a1` backfills only objects discoverable from PostgreSQL rows: every `file_assets` storage location, every file-registration persistent key and ready-staging key regardless of operation status, and every XLSX-to-CSV deterministic output key (`str(transformation.id)`), including transformations without an output asset. Transformation output backfill uses the source asset's recorded storage backend. Registration-only and not-yet-produced transformation objects are marked `reserved`; an asset-backed object is marked `published`. These states describe relational intent and do not verify that bytes exist.

Revision `c4e8a7d15b92` corrects the ready-staging intents that this backfill created. It changes data only:

- **Size:** every unpurged ready-staging intent without a size gets the size stored on its registration, which was measured from the staged file at admission. Without it, one such intent makes the staging quota reject every new upload.
- **State:** a `reserved` intent becomes `published` only if its registration is committed as `completed` and has a file that is not deleted. The registration worker then deletes the staged copy as described in [Interrupted staging cleanup after registration](#interrupted-staging-cleanup-after-registration). `published_at` is set to the registration's creation time, the latest moment at which the file can have been published.

Registrations that are not completed keep their state and content; the worker publishes their intent when it processes them. The migration deletes no files. After the upgrade, expect `registration_staging_cleanup.pending_count` to start at the number of old completed registrations, including those whose staged copy is already gone, and to fall to zero as the worker closes them in batches.

The size stays unknown for a file that was deleted before the upgrade, because its registration details were erased, and for staged objects that no registration owns. The purge operation of a deleted file deletes its staged copy and removes its intent. Use `--reconcile-sizes` for unowned objects that still exist. New uploads are rejected until no unknown size is left.

Downgrading `c4e8a7d15b92` changes nothing, because the corrected values are also valid under the previous schema.

Neither revision records an incoming-staging intent for these registrations, although an older release may have left an `incoming/<uuid>.part` hard link behind. The application adds the intent as soon as it matters:

- **Closing the ready copy.** The registration worker, its recovery loop, and `--cleanup-orphans --apply-cleanup` look at the incoming path under the object's filesystem gate before they close a ready intent. A leftover gets a `reserved` incoming intent with its measured size. If there is none, a `purged` intent records that the path was checked. All staging changes that affect usage take the same PostgreSQL advisory lock as upload admission.
- **Ready copies closed by an earlier version.** The database cannot tell whether a leftover exists, so new uploads are rejected with unknown staging usage until recovery has checked those registrations. This happens in batches as soon as a registration worker starts. `registration_staging_cleanup.pending_count` includes them. If it does not fall to zero, look for `registration_staging_cleanup_recovery_failed`.
- **Deleting a project.** The purge adds the intent for old registrations that never produced a file.

A recorded leftover counts against the staging quota until its file or project is deleted. To free the space without deleting the file, run `--cleanup-orphans --apply-cleanup`, which removes leftovers of completed registrations after the minimum age.

When a file is deleted before any of this has happened, the deletion request adds the missing intent in the same transaction, and the purge then removes any `incoming/<uuid>.part` file that an older release left behind. This applies only if the registration is `completed` and its ready-staging intent has no `write_started_at`, which every upload made since `d04e2bc597a1` records. The added intent takes the size of the ready-staging intent if it matches the size stored on the registration, so a surviving `.part` file counts against the staging quota after the ready copy is gone. While both are open, the pair counts once. If the size is missing or does not match, it stays unknown, and new uploads can be rejected until the purge finishes or `--reconcile-sizes` measures the file. An incoming intent that `--record-orphans` already created for the same key is reused. In every other case, incomplete staging coverage still rejects the deletion with HTTP 503.

The stable logical identity is `(backend, object_kind, object_key)`. A retry reuses that logical identity; lease generations/attempt counters are not encoded into the key. If a later design requires attempt-specific physical keys, each attempt must receive its own immutable intent rather than overwriting the key on this row.

The Alembic migration does **not** inspect local storage or staging directories. Physical inventory is a separate, operator-run census. For the current local adapters, the durable namespaces are `<storage-root>/<uuid>`, `<storage-root>/.upload-<uuid>.tmp`, `<staging-root>/incoming/<uuid>.part`, and `<staging-root>/ready/<uuid>`; staging publication hard-links incoming to ready under one staging-key gate. Storage `copy_to()` uses a deterministic `.forgestruct-copy-<digest>.tmp` beside its caller-supplied destination. The inventory recognizes persistent UUID files, ready/incoming staging objects, and temporary files found directly under the storage root; it takes the corresponding object gate while inspecting each recognized entry. Recognized untracked paths can be represented as `is_orphan_cleanup` intents while holding that gate. Unknown paths and published intents whose object is absent are reported for manual classification; active asset, registration, and transformation references are also considered before an orphan intent can be cleaned.

The inventory scans only the configured storage and staging roots. It does not scan arbitrary directories used by `copy_to()` or the system temp directory. Copy temporary files outside the configured roots remain scoped to their destination gate and caller lifetime, not durable purge intents.

Use the following conservative cleanup procedure in a maintenance window. All API and worker processes that can write local storage/staging must use the filesystem-gated writer implementation; stop older binaries before proceeding. Lease expiry alone does not prove a writer has stopped.

1. If this is the initial durable-intent cutover, apply the schema migration only after old writers are drained. Review the migration's relational conflict preflight and confirm the three relational source sets were backfilled. Resolve incompatible key claims rather than merging them by hand.
2. Run the read-only physical inventory using the same configured local storage/staging roots as the application:

   ```powershell
   uv run python -m scripts.storage_write_intent_inventory
   ```

   Review unclassified paths, missing published objects, and live file assets whose physical objects are missing. Do not treat absent reserved registration/transformation objects as proof of data loss because those writes may never have completed. Missing database references are reported, not automatically rewritten or deleted.
3. After classifying every path, record only recognized untracked physical artifacts as orphan-cleanup intents:

   ```powershell
   uv run python -m scripts.storage_write_intent_inventory --record-orphans
   ```

   This inserts intent rows only; it performs no physical cleanup. Re-run the inventory and investigate all unclassified paths and missing objects. Newly recorded intents are deliberately ineligible until they are at least 24 hours old by default.
4. Inspect the cleanup plan without deleting anything:

   ```powershell
   uv run python -m scripts.storage_write_intent_inventory --cleanup-orphans
   ```

   The command is a dry run unless `--apply-cleanup` is explicitly supplied. It lists only stale, explicitly orphan-marked intents without database ownership links or matching live asset/registration/transformation references; existing `purge_pending` intents are included for interrupted-cleanup recovery. Unclassified paths and ambiguous objects are never automatically removed. Review the exact candidate identities and retain the output with the change record.
5. After review, apply the plan explicitly:

   ```powershell
   uv run python -m scripts.storage_write_intent_inventory --cleanup-orphans --apply-cleanup
   ```

   The minimum age defaults to 86,400 seconds and can be changed with `--minimum-age-seconds`. Before each deletion, the command acquires the object's existing filesystem gate, locks and rechecks the intent and references, and commits `purge_pending`; it marks the intent `purged` only after idempotent physical deletion succeeds. If the process or database fails between those steps, rerun the same inventory/cleanup command to resume pending intents. Candidates that became referenced are skipped; failures remain pending and are logged for retry. This command supports only the local backend and configured roots. Network/shared filesystems and non-local storage are unsupported.

Local filesystem gates use a persistent lock file under the sibling `.forgestruct-gates` directory. Windows uses a `msvcrt` byte-range lock; POSIX uses `flock`. Lock files must not be deleted or replaced while any application process is running. The contract is limited to same-host local filesystems with lock semantics validated for the deployed platform; NFS, SMB/CIFS, and other shared/network filesystems are unsupported. The inventory does not follow symlinked roots or entries. Temporary files with unrecognized names, unexpected directories, and non-regular entries are intentionally left unclassified rather than removed. A failed or interrupted inventory may be rerun: physical object identity is unique by backend, object kind, and key, and existing intents are not duplicated.

Downgrade of `d04e2bc597a1` requires an online preflight and refuses while any `DELETED` asset, purge/cancelled operation history, orphan-cleanup intent, unassociated reservation, incoming/temporary object intent, in-progress/purge state, or published object without a reconstructable `FileAsset` remains. Relationally backfilled persistent/ready-staging intents in baseline `reserved`/`published` states can be recreated from their source rows, so they do not by themselves block rollback.