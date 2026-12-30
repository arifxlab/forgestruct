# M11 — Production Readiness

**Status:** Production deployment foundation implemented; actual production operation is environment-dependent.
**Last updated:** 2026-12-26

## Operator quick start

1. Install Docker Engine and the Docker Compose v2 plugin; clone the repository and copy `.env.example` to `.env`.
2. Replace every `local-dev-only-*` value with unique generated secrets; set `APP_ENV=production`, `APP_DEBUG=false`, `ALLOWED_HOSTS` to the real host plus `127.0.0.1`, and absolute storage paths. Protect `.env` with host filesystem permissions.
3. Configure the public host binding and TLS certificate directory as described below. Keep PostgreSQL and Redis on their default loopback-only host bindings.
4. Validate and build, apply the database migration, then start the services:

   ```powershell
   docker compose -f infrastructure/docker/docker-compose.yml config --quiet
   docker compose -f infrastructure/docker/docker-compose.yml build
   docker compose -f infrastructure/docker/docker-compose.yml run --rm migrate
   docker compose -f infrastructure/docker/docker-compose.yml up -d --wait
   ```

5. Check `/`, an SPA route, `/api/health/live`, `/api/health/ready`, and `/api/health/workers` through the public host. Create and verify a coordinated database/storage/staging backup set, and complete a disposable restore drill before accepting production data.

Do not use `docker compose down -v` on a deployment with data. This removes named volumes.

## 1. Deployment architecture

The supported self-hosted topology is a single Docker Compose project:

```text
Browser -> Nginx (built React/Vite SPA, same-origin reverse proxy) -> FastAPI
                                                            |-> PostgreSQL
                                                            |-> Redis
PostgreSQL + Redis -> registration worker and processing worker
```

- Nginx is the only service with publicly bound application ports. It serves static frontend assets and forwards `/api/` to FastAPI on the private Compose network.
- PostgreSQL is the source of truth. Redis is required infrastructure for the existing application stack; it is not the durable store for task state or file content.
- Registration and processing are separate database-backed worker processes. They are not Celery workers; the existing Celery URL settings remain for compatibility. No scheduler is started because no current scheduled task requires one.
- PostgreSQL and Redis share the internal data network and a separate loopback-access bridge; their optional host mappings bind to `127.0.0.1` and are not exposed publicly. No application container joins the loopback-access bridge. FastAPI is connected to data and proxy networks. The processing worker also joins the proxy edge network for optional outbound AI-provider requests; it has no published host port.
- Named volumes persist PostgreSQL data, Redis AOF data, uploaded originals, staging files, generated artifacts, and the shared filesystem-gate lock directory. Parser scratch space and `/tmp` are ephemeral. Lock files coordinate active processes and do not need backup.
- Images run read-only and non-root where practical; API/worker writable paths are explicit volumes and `/tmp` mounts. Services use health checks, restart policies, bounded stop grace periods, and Compose CPU/memory limits (processing worker: 2 CPU/2 GiB; API: 2 CPU/1 GiB; registration worker: 1 CPU/1 GiB; PostgreSQL: 2 CPU/2 GiB; Redis: 0.5 CPU/512 MiB; web: 0.5 CPU/256 MiB). Tune limits for measured workloads and host capacity.

The Compose file has no database/Redis host binding on a public interface by default. Change the project name with Compose's `-p` or `COMPOSE_PROJECT_NAME` only when intentionally managing a separate deployment; volumes are project-scoped.

## 2. Prerequisites and environment files

- Docker Engine with Compose v2 (the Compose plugin, not legacy `docker-compose`).
- A host with enough memory/disk for PostgreSQL, file uploads, and document parsing. Linux PDF/Office parsers and registered transformations have process-level Landlock/seccomp/resource bounds; these do not enforce aggregate host or storage-volume capacity.
- For public HTTPS, a real domain, DNS pointing to the host, firewall access to ports 80/443, and an operator-provisioned certificate/key pair.
- `.env.example` is the canonical variable inventory. Copy it to an ignored `.env`; do not commit `.env`, private keys, backups, or uploaded data. Compose reads `.env` for interpolation and passes it to the API and worker containers.

## 3. Environment variables and secret handling

| Variables | Requirement and behavior |
|---|---|
| `APP_NAME`, `APP_ENV`, `APP_DEBUG`, `APP_LOG_LEVEL` | `APP_ENV` must be `production` (or `staging` for a preproduction stack); `APP_DEBUG=false`. Logging defaults to `INFO`. |
| `SECRET_KEY`, `JWT_SIGNING_KEY` | Required in production/staging. Each must be at least 32 characters and not start with `local-dev-only-`; configure a distinct JWT HS256 key. Generate random URL-safe/hex values and keep them in the protected `.env` or an operator-managed secret store. Never use the sample values. |
| `ALLOWED_HOSTS` | Comma-separated explicit hostnames; wildcards are rejected for staging/production. Include the public DNS name and `127.0.0.1` for the container's local health probe. The API applies trusted-host validation only in staging/production. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL` | Required by the app/database. `POSTGRES_PASSWORD` must be at least 32 URL-safe characters. Compose builds an internal `DATABASE_URL` using the `postgres` service name and overrides the local-development URL from `.env.example`; for a directly run local API, use a host-reachable URL instead. |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Required settings. Compose overrides them with the internal `redis` service URLs. They are not public URLs. |
| `API_HOST`, `API_PORT`, `API_MAX_REQUEST_BODY_BYTES` | API process settings. Compose binds internally to `0.0.0.0:8000`; do not publish that port. General request bodies default to 1 MiB. |
| `API_MAX_CONCURRENT_UPLOADS` | Uploads each API process spools to `/tmp` at once (default 6). Further authorized uploads wait up to 15 seconds, then receive HTTP 503 with `Retry-After`. Keep this value times `MAX_UPLOAD_SIZE_BYTES` below the API container's `/tmp` size (768 MiB in Compose). |
| `MAX_UPLOAD_SIZE_BYTES` | Upload file size limit (default 100 MiB). Nginx allows 110 MiB to accommodate bounded multipart overhead; the application remains authoritative for upload size. |
| `STORAGE_BACKEND`, `STORAGE_LOCAL_PATH`, `STAGING_LOCAL_PATH` | Production currently supports the local backend. Compose mounts persistent volumes at `/var/lib/forgestruct/storage` and `/var/lib/forgestruct/staging`, overriding development-relative paths. Production paths must be absolute. |
| `STORAGE_PROJECT_QUOTA_BYTES`, `STORAGE_TOTAL_QUOTA_BYTES`, `STAGING_TOTAL_QUOTA_BYTES` | Logical caps for database-known persistent objects per project (10 GiB), across projects (1 TiB), and incoming/ready staging reservations (2 GiB). They do not cap multipart/temp-file spooling, filesystem allocation, object-store versions, or backups. |
| `FORGESTRUCT_HTTP_BIND_ADDRESS`, `FORGESTRUCT_HTTP_PORT` | Host mapping for Nginx HTTP; defaults to `127.0.0.1:8080`. For a direct public deployment use `0.0.0.0:80` only with the HTTPS override and firewall policy in place. |
| `POSTGRES_PORT`, `REDIS_PORT` | Optional host ports, still bound to loopback by Compose. Keep these loopback-only; omit external firewall access. |
| `FORGESTRUCT_HTTPS_BIND_ADDRESS`, `FORGESTRUCT_HTTPS_PORT`, `TLS_CERT_DIRECTORY` | Needed only with `docker-compose.https.yml`. The certificate directory must contain readable `fullchain.pem` and `privkey.pem`; do not store certificates in the image or Git. |
| `FORGESTRUCT_ENV_FILE` | Optional Compose-only override for the service environment file; by default it resolves to the repository-root `.env`. Relative paths are resolved from `infrastructure/docker/`. |
| `AI_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_CONCURRENT_REQUESTS`, `AI_MAX_INPUT_BYTES`, `AI_MAX_FILE_EXCERPT_BYTES`, `AI_MAX_OUTPUT_TOKENS`, `AI_MAX_RESPONSE_BYTES`, `AI_MAX_FILES_PER_ANALYSIS`, `AI_MAX_DAILY_REQUESTS_PER_PROJECT` | Optional. Keep `AI_PROVIDER=none` unless using an explicitly configured provider. A Gemini key is required only when that provider is selected. Deterministic processing does not depend on AI. |
| `REGISTRATION_WORKER_LEASE_SECONDS`, `REGISTRATION_WORKER_LEASE_RENEWAL_SECONDS`, `REGISTRATION_WORKER_MAX_ATTEMPTS`, `REGISTRATION_STAGING_CLEANUP_RETRY_SECONDS`, `REGISTRATION_RETRY_INITIAL_DELAY_SECONDS`, `REGISTRATION_RETRY_BACKOFF_MULTIPLIER`, `REGISTRATION_RETRY_MAX_DELAY_SECONDS`, `REGISTRATION_RETRY_JITTER_RATIO`, `PROCESSING_WORKER_POLL_INTERVAL_SECONDS`, `PROCESSING_WORKER_LEASE_SECONDS`, `PROCESSING_WORKER_LEASE_RENEWAL_SECONDS`, `PROCESSING_WORKER_MAX_ATTEMPTS`, `PROCESSING_RETRY_INITIAL_DELAY_SECONDS`, `PROCESSING_RETRY_BACKOFF_MULTIPLIER`, `PROCESSING_RETRY_MAX_DELAY_SECONDS`, `PROCESSING_RETRY_JITTER_RATIO`, `WORKER_HEARTBEAT_INTERVAL_SECONDS`, `WORKER_STALE_AFTER_SECONDS`, `HEALTH_CHECK_TIMEOUT_SECONDS` | Optional worker lease/retry and health timeout tuning; defaults are in `.env.example`. |
| `PROCESSING_PDF_MAX_INPUT_BYTES`, `PROCESSING_PDF_MAX_PAGES`, `PROCESSING_PDF_MAX_OUTPUT_BYTES`, `PROCESSING_PDF_TIMEOUT_SECONDS`, `PROCESSING_PDF_SHUTDOWN_DRAIN_SECONDS` | Optional PDF parser, page, output, timeout, and shutdown-drain bounds; defaults are in `.env.example`. |
| `PROCESSING_DOCX_MAX_INPUT_BYTES`, `PROCESSING_DOCX_MAX_ARCHIVE_ENTRIES`, `PROCESSING_DOCX_MAX_ARCHIVE_UNCOMPRESSED_BYTES`, `PROCESSING_DOCX_MAX_OUTPUT_BYTES`, `PROCESSING_DOCX_MAX_BLOCKS`, `PROCESSING_DOCX_MAX_TABLE_CELLS`, `PROCESSING_DOCX_TIMEOUT_SECONDS` | Optional DOCX input/archive/output/structure and child-process timeout bounds; Linux resource controls are enforced by the parser sandbox. Defaults are in `.env.example`. |
| `PROCESSING_XLSX_MAX_INPUT_BYTES`, `PROCESSING_XLSX_MAX_ARCHIVE_ENTRIES`, `PROCESSING_XLSX_MAX_ARCHIVE_UNCOMPRESSED_BYTES`, `PROCESSING_XLSX_MAX_ARCHIVE_MEMBER_BYTES`, `PROCESSING_XLSX_MAX_WORKSHEETS`, `PROCESSING_XLSX_MAX_CELLS`, `PROCESSING_XLSX_MAX_OUTPUT_BYTES`, `PROCESSING_XLSX_MAX_SHARED_STRINGS_BYTES`, `PROCESSING_XLSX_MAX_SHARED_STRINGS`, `PROCESSING_XLSX_MAX_STYLES`, `PROCESSING_XLSX_MAX_DEFINED_NAMES`, `PROCESSING_XLSX_MAX_CELL_CONTENT_BYTES`, `PROCESSING_XLSX_MAX_XML_DEPTH`, `PROCESSING_XLSX_MAX_ROW`, `PROCESSING_XLSX_MAX_COLUMN`, `PROCESSING_XLSX_TIMEOUT_SECONDS` | Optional XLSX input/archive/workbook/output and child-process timeout bounds; Linux resource controls are enforced by the parser sandbox. Defaults are in `.env.example`. |
| `PROCESSING_CSV_MAX_INPUT_BYTES`, `PROCESSING_CSV_MAX_ROWS`, `PROCESSING_CSV_MAX_COLUMNS`, `PROCESSING_CSV_MAX_CELLS`, `PROCESSING_CSV_MAX_CELL_BYTES`, `PROCESSING_CSV_MAX_OUTPUT_BYTES`, `PROCESSING_CSV_TIMEOUT_SECONDS` | Optional CSV input/row/cell/output and timeout bounds; defaults are in `.env.example`. |
| `PROCESSING_TXT_MAX_INPUT_BYTES`, `PROCESSING_TXT_MAX_OUTPUT_BYTES`, `PROCESSING_TXT_MAX_LINES`, `PROCESSING_TXT_TIMEOUT_SECONDS` | Optional plain-text input/output/line and timeout bounds; defaults are in `.env.example`. |
| `PROJECT_INVENTORY_MAX_ARCHIVE_COMPRESSED_BYTES`, `PROJECT_INVENTORY_MAX_ARCHIVE_UNCOMPRESSED_BYTES`, `PROJECT_INVENTORY_MAX_ARCHIVE_ENTRIES`, `PROJECT_INVENTORY_MAX_FILES`, `PROJECT_INVENTORY_MAX_FILE_BYTES`, `PROJECT_INVENTORY_MAX_SINGLE_FILE_BYTES`, `PROJECT_INVENTORY_MAX_NESTING_DEPTH` | Optional bounds for uploaded project-inventory archives and extracted files; defaults are in `.env.example`. |
| `ACCESS_TOKEN_EXPIRE_MINUTES`, `AUTH_TOKEN_ISSUER`, `AUTH_LOGIN_IP_LIMIT_PER_MINUTE`, `AUTH_LOGIN_ACCOUNT_LIMIT_PER_MINUTE`, `AUTH_LOGIN_MAX_CONCURRENT_VERIFICATIONS`, `AUTH_LOGIN_VERIFICATION_WAIT_SECONDS` | Optional existing authentication token and login-rate controls; see `.env.example` for defaults. |
| `BOOTSTRAP_EMAIL`, `BOOTSTRAP_PASSWORD`, `BOOTSTRAP_WORKSPACE_NAME` | Optional one-time initial-owner bootstrap inputs. Supply only to the bootstrap command; unset/remove the password after bootstrap and do not leave it available to normal services. |

The values prefixed `local-dev-only-` in `.env.example` are intentionally weak development values and are rejected in staging/production. Never copy them unchanged into a production environment. Use a distinct random `SECRET_KEY`, `JWT_SIGNING_KEY`, and PostgreSQL password; changes to signing keys invalidate existing tokens. Changing the PostgreSQL password on an already-initialized database also requires an explicit database credential rotation, not just editing `.env`.

## 4. Container build and startup

Run the quick-start commands from the repository root. Compose builds the API runtime from a dependency stage and builds the React/Vite bundle into a non-root Nginx image. `.dockerignore` excludes local environment files, caches, data, and backups. Never pass a production `.env` as a Docker build argument.

Migrations are intentionally not run implicitly by API startup. For each schema release:

1. Stop API and worker writers, then create and verify a coordinated database/storage/staging backup set as described in §7. Use the same `COMPOSE_PROJECT_NAME` and `FORGESTRUCT_ENV_FILE` as the deployment.
2. Build/pull the release images and run `docker compose run --rm migrate`; it waits for PostgreSQL health and runs `alembic upgrade head` once.
3. Start or update the stack with `docker compose up -d --wait` and check API, proxy, and both worker health states.

The API liveness check does not imply database readiness or worker availability. Start workers only after migrations are complete.

## 5. Reverse proxy, same-origin routing, and HTTPS

The default topology is local HTTP at `http://127.0.0.1:8080`. The static root falls back to `index.html` for SPA routes. `/api/` is proxied to FastAPI with the `/api` prefix removed; API 404/errors are not rewritten to the SPA. `/api` redirects to `/api/`. Authorization and request-correlation headers are forwarded, client IP forwarding is replaced with the proxy-observed address, and host/proto forwarding is set explicitly.

Nginx enforces a 110 MiB request-body cap, bounded connection/send/read timeouts, CSP, `X-Content-Type-Options`, `X-Frame-Options`, referrer and permissions policies, and hides its version. HTTPS mode adds HSTS and TLS 1.2/1.3. The CSP permits same-origin scripts and inline styles only; test any future frontend resource changes against this policy. The app does not enable wildcard credentialed CORS; same-origin requests need no CORS exception.

For HTTPS:

1. Provision certificates and private keys outside the repository/container; make the mounted key readable by the Nginx non-root UID without making it world-readable.
2. Edit both `server_name example.com` and the redirect target in `infrastructure/docker/nginx-https.conf` to the real DNS name. Set the same host in `ALLOWED_HOSTS`.
3. Set `FORGESTRUCT_HTTP_BIND_ADDRESS=0.0.0.0`, `FORGESTRUCT_HTTP_PORT=80`, and `TLS_CERT_DIRECTORY` to the host certificate directory. Set the HTTPS bind/port to `0.0.0.0`/`443` as appropriate.
4. Validate and start with both files:

   ```powershell
   docker compose -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/docker-compose.https.yml config --quiet
   docker compose -f infrastructure/docker/docker-compose.yml -f infrastructure/docker/docker-compose.https.yml up -d --build --wait
   ```

5. Confirm certificate renewal/replacement procedures with the certificate provider and reload/recreate the `web` service when files change. This repository does not provision certificates or renew them automatically.

Local/staging tests can use HTTP without a domain. They do not prove public DNS, certificate validity, TLS reachability, firewall policy, or public HTTPS.

## 6. Database migrations and diagnostics

- Readiness endpoint: `GET /api/health/ready`; it checks PostgreSQL, Redis, and configured storage with a bounded timeout. It reports sanitized service status, not connection strings.
- Liveness endpoint: `GET /api/health/live`; it checks only that FastAPI is responding.
- Database service readiness: `docker compose ps` and `docker compose logs postgres`; the container health check uses `pg_isready`.
- Useful diagnostics: `docker compose logs --tail=200 api postgres redis` and `docker compose exec -T postgres pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"` (run through a shell that has the variables set).
- Connection failures: verify database health, `POSTGRES_*` values, the internal `DATABASE_URL` host (`postgres`), and the Compose data network. Do not paste passwords into command-line arguments or support logs.
- Current pool budget: each process has SQLAlchemy `pool_size=10`, `max_overflow=20`, `pool_timeout=30s`, `pool_recycle=1800s`, and `pool_pre_ping`; Redis has `max_connections=20` and 5-second connect/socket timeouts. One API plus two workers therefore has a theoretical PostgreSQL ceiling of 90 connections before operator/migration sessions.
- Before migrations, review the Alembic revision and downgrade behavior. Migrations may be irreversible; database rollback is not assumed to be safe. Prefer a forward corrective migration. Restore a backup only into a new disposable target, then plan any production recovery explicitly.

## 7. Coordinated database and file-storage backup, verification, and restore

The coordinated backup set contains a PostgreSQL custom-format dump, `storage_data`, `staging_data`, and a manifest with sizes/SHA-256 checksums. The script fails closed unless API, migration, registration-worker, processing-worker, and storage-reconciliation containers are stopped; its Compose check inspects both `ops` and `maintenance` profiles and rechecks writer state between snapshots. Before dumping, it runs the read-only storage inventory with `--require-known-sizes`; missing referenced objects, unknown persistent sizes, or unclassified paths abort the bundle. Quiescence keeps PostgreSQL references and both file volumes at one recovery point. Lock-gate files are not included because they are coordination state, not user data. The command writes to a new directory and refuses to overwrite an existing destination.

Run each command from the repository root with the deployment's exact Compose project and protected environment file configured. Keep application writers stopped until the backup verifies; only run the final `up` command after the verification succeeds. If any earlier command fails, do not treat the bundle as usable.

```powershell
docker compose --profile ops -f infrastructure/docker/docker-compose.yml stop api registration-worker processing-worker storage-reconciliation
uv run python scripts/database_backup.py backup-set --output-directory D:\forgestruct-backups\forgestruct-20261224
uv run python scripts/database_backup.py verify-set D:\forgestruct-backups\forgestruct-20261224
docker compose -f infrastructure/docker/docker-compose.yml up -d --wait
```

`verify-set` checks the manifest, artifact sizes and SHA-256, safe tar member types/paths, and runs `pg_restore --list` on the database dump. The S3-compatible transport can publish/download verified sets, but this repository does not provision the bucket, credentials, KMS policy, object versioning, off-host retention, or scheduling. The individual `backup`/`verify` commands remain available for database-only operations but are not a coordinated file recovery point.

For an S3-compatible off-host bucket, `publish-s3-set` uses the normal boto3 credential-provider chain (for example an instance role or protected `AWS_PROFILE`), uploads the three artifacts first, and writes the completion manifest last. Do not pass access keys on the command line. SHA-256 detects accidental corruption but is not a digital signature; protect write/delete access with the bucket policy and use provider versioning/retention appropriate to the recovery objective. Configure bucket encryption and lifecycle retention in the storage provider; the client-side server-side-encryption option can be specified explicitly:

```powershell
uv run --group ops python scripts/database_backup.py publish-s3-set D:\forgestruct-backups\forgestruct-20261224 --bucket <bucket-name> --prefix forgestruct/production --region us-east-1 --server-side-encryption aws:kms --kms-key-id <kms-key-id>
uv run --group ops python scripts/database_backup.py download-s3-set --bucket <bucket-name> --prefix forgestruct/production --set-id <backup-set-id> --region us-east-1 --output-directory D:\forgestruct-restore\downloaded-set
uv run python scripts/database_backup.py verify-set D:\forgestruct-restore\downloaded-set
```

The S3 transport refuses an existing set prefix. If publication fails before the manifest is written, treat the prefix as incomplete; inspect it and remove only that unique prefix after deliberate confirmation before retrying. `prune-backup-sets` manages verified local directories only; use the provider's reviewed lifecycle policy for S3 object retention.

Retention is an explicit operator action, not a scheduler. The command verifies every complete backup set before planning deletions, aborts without pruning if any set is corrupt, enforces a minimum number of retained sets, and defaults to dry-run:

Run retention with the same Compose project and protected environment file as the backup sets; bundle verification uses that project's running PostgreSQL service. Application writers do not need to be running for retention verification.

```powershell
uv run python scripts/database_backup.py prune-backup-sets --root D:\forgestruct-backups --retention-days 90 --minimum-keep 3
```

Review the listed eligible sets and verify an independent recovery point before applying:

```powershell
uv run python scripts/database_backup.py prune-backup-sets --root D:\forgestruct-backups --retention-days 90 --minimum-keep 3 --apply
```

The retention root must be outside the source checkout. Incomplete/unrecognized directories are preserved; an invalid recognized backup set aborts the prune operation.

Exercise a full restore into a fresh disposable database and separate directories. The command requires explicit confirmation, accepts only a new `forgestruct_restore_<name>` database, and refuses an existing output directory:

```powershell
uv run python scripts/database_backup.py restore-set D:\forgestruct-backups\forgestruct-20261224 --target-database forgestruct_restore_drill --output-directory D:\forgestruct-restore\drill-20261224 --confirm-disposable-target
docker compose -f infrastructure/docker/docker-compose.yml exec -T postgres psql -U forgestruct -d forgestruct_restore_drill -c "SELECT version_num FROM alembic_version"
```

`restore-set` verifies the bundle before restoring, creates the database only if it does not exist, and safely extracts the storage/staging archives into the new output directory. The restore root/directories are mode `0700` and files mode `0600`; this prevents broadening access to private uploads. It does not modify active databases or named volumes and does not cut over an application. Verify representative database references and compare restored file sizes/SHA-256 with their metadata; only then plan a separate, reviewed cutover. When transferring restored files into a Compose volume, set ownership/permissions for the service UID (`10001`) using an approved procedure. If restore fails after target database creation, leave it intact for inspection. Never test restore on the live production database. Operators remain responsible for off-host protection, retention, and periodic drills.

## 8. File persistence and storage reconciliation

Original uploads and generated artifacts are permanent objects under the `storage_data` named volume. Staging objects use `staging_data`; temporary parser material belongs in ephemeral scratch paths. The API, both workers, and storage-reconciliation service mount the same storage, staging, and filesystem-gate volumes so cross-process locks protect shared filesystem transitions. Recreating containers preserves named volumes; `docker compose down` preserves them, while `docker compose down -v` deletes them.

Run a read-only inventory first:

```powershell
docker compose -f infrastructure/docker/docker-compose.yml exec -T api python scripts/storage_write_intent_inventory.py
```

The command reports untracked objects, missing published objects/assets, unclassified paths, and cleanup candidates; default mode makes no database changes and deletes nothing. `--reconcile-sizes` and `--record-orphans` update database metadata, while `--cleanup-orphans` only previews eligible deletion unless paired with `--apply-cleanup`. Cleanup rechecks references while holding object gates and honors `--minimum-age-seconds` (one day by default). Preserve inventory output in the change record before applying one-shot cleanup.

The `storage-reconciliation` service starts with the deployment, runs the inventory at startup and once per day by default, deletes only unowned objects after a one-day minimum age, and records missing files and failed deletions for the operations page and the metrics. It supports local storage only and does not deliver alerts. Before the first start on existing data, review its candidates as described in `docs/OPERATIONS.md` under “Scheduled local storage reconciliation.”

```powershell
docker compose -f infrastructure/docker/docker-compose.yml logs -f storage-reconciliation
docker compose -f infrastructure/docker/docker-compose.yml stop storage-reconciliation
```

`database_backup.py backup-set` includes both permanent and staging file volumes in the same quiesced bundle as PostgreSQL and refuses to run while the reconciler is active. The shared filesystem-gate volume contains coordination lock files and does not need backup.

## 9. Worker operations and task recovery

`GET /api/health/workers` separates registration and processing availability from API readiness. It reports active/stale counts only, without worker identifiers or internal database detail. Each worker container has an independent DB-backed health check. `docker compose ps` shows service health; use `docker compose logs --tail=200 registration-worker processing-worker` for worker start/stop, heartbeat/retry, and sanitized failure events. Structured JSON application logs include request IDs and operation IDs where available; task identifiers and statuses remain in PostgreSQL.

Processing operations are durable PostgreSQL rows with leases, fencing, and retry state. Transient worker/container restart should not erase operation state; lease expiry and recovery can make eligible work available again. For a failed/stuck processing operation, a platform operator can inspect `GET /api/platform/processing-operations` and `GET /api/platform/processing-operations/{operation_id}`; use `POST /api/platform/processing-operations/{operation_id}/recover` for an eligible expired operation, or `POST .../{operation_id}/retry` for an eligible failed operation. These endpoints require platform-operator authorization and may return `409` when the transition is unsafe. Do not modify task rows or clear Redis state manually. A registration that stopped is retried or discarded on the operations page or through `/api/platform/file-registrations`; see `docs/OPERATIONS.md` under “Stopped, failed, and quarantined registrations.”

If a worker is unavailable, inspect its Compose health/logs, PostgreSQL and Redis readiness, and `/api/health/workers`. Restart only the affected worker after collecting logs. If a database operation remains stuck, inspect the operator dashboard and eligibility before using the recover action. Failed tasks may be terminal or unrecoverable; review the safe error code and source asset state before retrying. Avoid repeated retries for deterministic parser/validation failures.

## 10. Health, logging, and diagnostics

| Check | Meaning |
|---|---|
| `GET /api/health/live` | FastAPI process responds; no dependency guarantee. |
| `GET /api/health/ready` | PostgreSQL, Redis, and configured storage respond within the health timeout. Does not assert workers are active. |
| `GET /api/health/workers` | PostgreSQL-backed active/stale availability per worker type. A missing worker type produces `503`. |
| `docker compose ps` | Container runtime/health-check status; API process, web, and each worker are separate services. |

Application logs are structured JSON to stdout; Nginx access/error logs go to container stdout/stderr. Correlation fields include request IDs and operation IDs where present. Logs are suitable for `docker compose logs` or an operator-selected log collector. Health responses and routine logs avoid passwords, tokens, file contents, and storage paths. Restrict log access because operational identifiers and failure metadata can still be sensitive.

Common triage: `web` unhealthy → validate Nginx config, TLS mount (HTTPS mode), and port binding; API unready → inspect PostgreSQL/Redis/storage health and API logs; worker unhealthy → inspect the worker's logs, database connectivity, and worker table heartbeat; repeated task failures → check operation error code and input constraints; missing outputs → inspect operation state and run storage inventory in read-only mode first.

### Metrics collection and alert delivery

M7 provides the metrics and the tested alert rules in `infrastructure/prometheus/`. A deployment still needs the following, and none of it exists yet:

- **A scrape-only credential.** `GET /api/health/metrics/prometheus` accepts only a platform operator's access token. That token expires, and it can also retry and recover operations, so do not give it to a collector. Add a separate credential that is accepted only by this endpoint, is read from a secret file, can be rotated without a restart of the collector, and is stored only as a hash or compared in constant time.
- **Network restriction.** Allow the endpoint only from the collector's address at the ingress.
- **Prometheus itself**, with a scrape interval of one minute or less, the rules file, and enough retention for incident reviews.
- **Alert delivery** and an owner for each severity. Test it end to end by stopping a worker.

## 11. Restart, shutdown, and recovery

```powershell
docker compose restart api
docker compose restart registration-worker processing-worker
docker compose logs --tail=200 -f api registration-worker processing-worker
docker compose stop storage-reconciliation
docker compose stop
```

API and proxy use bounded stop grace periods; worker and storage-reconciliation services have longer grace periods to finish in-flight lifecycle work. PostgreSQL and Redis volumes preserve their data when containers restart or are recreated. After restart, check readiness and worker health, then inspect active operations before taking manual action. Restarting a container is not a substitute for a backup or database restore.

## 12. Deployment rollback

Keep the prior image/build artifact and record the deployed commit/config revision. Before deploying a schema change, create and verify a database backup and review migration downgrade code. Roll back application images only when the previous image is compatible with the migrated schema; otherwise prefer a forward fix. Never run `alembic downgrade` or restore over the active database as an automatic rollback. To test a restore, select a new disposable database and verify application/schema records before planning any production cutover.

## 13. Security considerations

- Keep `.env`, private TLS keys, database backups, and user data out of Git and container images; restrict file and Docker daemon access.
- Replace development secrets, use distinct long random values, protect signing keys, and rotate credentials deliberately. Compose environment values are visible to privileged Docker administrators.
- Keep `ALLOWED_HOSTS` explicit in staging/production; publish only Nginx, terminate HTTPS at the documented proxy, and keep PostgreSQL/Redis bound to loopback/private networking.
- Use same-origin APIs, restrictive browser security headers, bounded upload/body/timeouts, non-root users, read-only root filesystems, and explicit writable mounts. Do not mount the Docker socket.
- The processing worker has outbound network access for optional AI providers. Use `AI_PROVIDER=none` if that integration is not approved; provider terms and data handling are operator choices.
- PostgreSQL backups and uploaded files may contain sensitive user data. Encrypt and restrict them according to policy; retention is operator-configurable.

## 14. Verification commands

From the repository root:

```powershell
uv run python -m scripts.run_backend_tests
uv run ruff check .
uv run mypy backend scripts
npm --prefix apps/web test -- --run
npm --prefix apps/web run build
npm --prefix apps/web run check:api
docker compose -f infrastructure/docker/docker-compose.yml config --quiet
docker compose -f infrastructure/docker/docker-compose.yml ps
```

See §15 for the actual runtime evidence and explicit non-verification. Repeat deployment checks only with a unique Compose project and disposable data; local HTTP validation is not evidence of public HTTPS.

## 15. M11 verification evidence

**PASS —** Production-mode API, both workers, PostgreSQL, Redis, and Nginx built and started healthy in a disposable Compose project. Nginx served the frontend and SPA routes, proxied live/readiness/worker endpoints and API JSON 404s, forwarded authorization, rejected an unlisted host, applied browser security headers, and rejected an oversized request. PostgreSQL/Redis host ports bound only to `127.0.0.1`; the loopback-access bridge contained only those two services.

**PASS —** Disposable CSV uploads registered and transformed to JSON; original and generated objects remained readable after API and worker-container recreation. A newly rebuilt registration worker marked the completed staging intent `PURGED`; a failed-cleanup path preserved the completed asset and staged copy. Worker availability stayed distinct from API readiness. Read-only storage inventory found 11 recognized objects and no untracked objects, missing published objects/assets, unclassified paths, or deletion actions. Explicit reconciliation retired stale missing staging-intent records from earlier disposable tests without deleting files.

**PASS —** A custom-format database backup passed archive verification and restored into a separate `forgestruct_restore_` target. The restored revision was `a9f11c72e6d4`, with 3 users, 3 workspaces, 5 projects, 11 file assets, and 7 CSV/XLSX transformation records. A fresh isolated database migrated through the full Alembic chain, and `alembic check` found no schema drift.

**PASS —** Backend: 1,032 passed, 15 skipped because Windows symlink creation was unavailable. Frontend: 115 passed; production build succeeded. Ruff passed, mypy reported no issues in 163 source files, and generated OpenAPI types matched 47 paths, 58 operations, and 81 component schemas.

**PASS —** HTTP Nginx configuration passed `nginx -t`; both base and HTTPS Compose configurations parsed. **NOT VERIFIED —** Public HTTPS with real DNS/certificate/firewall reachability; the TLS override is operator-configured and no real domain or certificate was available. See limitations below.

**PASS — coordinated database/storage/staging restore:** PR #17 run `51615398012` and PR #22 main run `51646714002` passed the dedicated Compose drill. It seeded a synthetic database asset and published storage/staging intents, created matching volume files, restored into a unique `forgestruct_restore_*` database and separate directories, then verified the restored row, file metadata/bytes/SHA-256, staging intent/file, and unchanged source database. This is a repeatable synthetic CI drill, not an off-host or production restore.

**PASS — S3-compatible emulator transport:** PR #24 run `51667891377` passed the dedicated backup/restore job. The integration test published the three verified artifacts to an isolated S3-compatible Silo service with the manifest last, downloaded and verified the set, restored it into a new database/filesystem tree, and checked row/file integrity. The test uses synthetic credentials and no server-side encryption; it does not verify a production provider, KMS policy, object versioning, lifecycle retention, or an external off-host destination.

## 16. Limitations and findings

- This repository provides a deployment foundation, not a hosted service. Public DNS, HTTPS certificate issuance/renewal, firewalling, secret custody, off-host backups, retention, and on-call ownership require real operator infrastructure.
- Public HTTPS cannot be verified without a real domain/certificate and external reachability. Local HTTP/TLS configuration validation is not that evidence.
- Coordinated database/storage/staging backup creation and disposable restore are CI-verified. Scheduling, encryption/KMS, off-site replication, and retention scheduling remain operator-managed; full restores must also be exercised periodically in the actual deployment environment.
- Project, aggregate persistent, and staging quotas are logical caps over database-known bytes/reservations; they do not enforce multipart/tmp or physical-volume capacity. File-volume sizing, S3 lifecycle, and backup storage remain operator responsibilities.
- Pool sizes/timeouts are bounded but are currently code defaults rather than environment overrides; additional API/worker replicas require explicit pool and PostgreSQL `max_connections` capacity tuning.
- Automated staging cleanup, managed certificate renewal, CI/CD release automation, high-availability deployment, aggregate physical-volume enforcement, and production-scale load certification are outside M11. M10's Linux parser sandbox is per-process enforcement, not host/container-escape certification.
- Optional AI processing requires separately approved provider credentials and outbound access; deterministic processing remains independent of AI.

M11 must not be interpreted as a claim that a public production deployment has been provisioned or certified. See the final M11 verification report for exact PASS, FAIL, and NOT VERIFIED items.