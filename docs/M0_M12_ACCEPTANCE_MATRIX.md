# ForgeStruct M0–M12 Acceptance Matrix

## Audit baseline and scope

- **Repository:** `arifxlab/forgestruct`
- **Target branch/baseline:** `main` at `25b11caac55780902a890537d0be61353f676970`.
- **Baseline verification:** GitHub and the fetched `origin/main` report this commit. PR #2 (`e0eb92a87a5b971b121846f3e562a948532e22da`), PR #3 (`630d9d0ea9ee23d5439c5a7c19350e92e991d334`), PR #4 (`5aff1913ad198880930626520e7d09c6fcc00f79`), PR #5 (`8be9cd83051bd201f9dfaa4183471e2f4a422f9b`), and PR #6 (`25b11caac55780902a890537d0be61353f676970`) are merged into this baseline.
- **Audit workspace:** `C:\Projects\forgestruct-m12-pr6-acceptance`, branch `junie/m0-m12-acceptance-pr6`, created from the exact baseline. The matrix is tracked at this baseline; this update is limited to reconciling PR #6 evidence.
- **Scope:** reconcile M0–M12 acceptance evidence, including implementation, automated CI execution, supplemental manual/operational records, known limitations, and follow-up verification.
- **Audit mode:** evidence review only. No local tests, services, databases, Docker containers, or browser workflows were run for this update; the cited execution evidence is from GitHub Actions.

This matrix distinguishes implementation/configuration presence, automated CI evidence, manual or operational acceptance evidence, and production certification. A green CI job proves only the checks it actually ran; skips are not passes, and no CI or supplemental evidence here certifies production deployment or security boundaries.

## Verdict definitions and summary

- **PASS:** meaningful automated or execution evidence supports the milestone's tested, stated scope. PASS is not a claim that every optional, operational, production, or deferred criterion is verified.
- **PARTIAL:** meaningful evidence exists, but one or more material acceptance criteria, operations, integrations, or documented requirements remain unverified or incomplete.
- **BLOCKED:** verification could not safely or practically proceed. BLOCKED is not an implementation failure and is not evidence that the criterion passed or failed.
- **NOT VERIFIED:** no adequate execution evidence is available for the criterion. A test file or implementation by itself is not execution evidence.

Milestone verdicts (13 total): **PASS 7 · PARTIAL 6 · NOT VERIFIED 0**. Criterion-level **BLOCKED** and **NOT VERIFIED** entries remain open even where a containing milestone has another status; neither status implies an implementation failure. A passing criterion does not make its containing milestone PASS. PRs #2–#6 added report retention, recurring lockfile scanning, populated-migration regression, skip accountability, and dedicated execution evidence for the six Docker/broker tests; these do not close unrelated acceptance criteria or justify changing the overall milestone verdicts.

| Milestone | Intended capability | Verdict | Principal remaining caveat |
|---|---|---|---|
| M0 | Engineering foundation and reproducible development | PARTIAL | Fresh-machine setup is not independently demonstrated; top-level project documentation is stale or inconsistent. |
| M1 | Backend foundation, persistence, health, and migrations | PASS | Does not certify public production deployment. |
| M2 | Project/workspace file lifecycle, registration, storage, authorization, deletion | PARTIAL | Scheduled retention/reconciliation and complete recovery/browser lifecycle are not demonstrated. |
| M3 | Content-based file-format detection | PASS | Detection is not the same as extraction support. |
| M4 | PDF extraction and persisted lifecycle | PASS | OCR, scanned-page recognition, image extraction, and embeddings are deferred. |
| M5 | Structured extraction for supported document formats | PASS | Format limits and parser thread/resource isolation remain. |
| M6 | Eight registered file transformations | PASS | Exact-baseline authenticated browser journey across all pairs is not demonstrated. |
| M7 | Durable asynchronous processing, leases, retries, recovery, cancellation | PARTIAL | Exact-baseline kill/restart recovery and operational supervision are not demonstrated. |
| M8 | Optional provider-independent AI analysis | PASS | Live provider/account behavior and full authenticated browser workflow are not demonstrated. |
| M9 | Authenticated project-scoped lexical search | PASS | No production-corpus load/latency benchmark or browser E2E. |
| M10 | Security, reliability, bounds, and scale | PARTIAL | Recurring Python lockfile scanning now runs in CI; formal security review, sandbox certification, and load testing remain open. |
| M11 | Self-hosted deployment and operator readiness | PARTIAL | Historical Compose evidence exists, but public HTTPS, off-host recovery, and baseline deployment rehearsal are not established. |
| M12 | Reconstruction workflow and bounded modernization analysis | PARTIAL | Six targeted Docker/broker tests passed in dedicated ephemeral-runner CI; deployed VM/TLS boundaries, authenticated browser E2E, held-out adjudication, and behavior equivalence remain open. |

## Evidence provenance

### Prior merged-baseline CI (PR #4)

GitHub Actions run [51068147342](https://github.com/arifxlab/forgestruct/actions/runs/51068147342) ran on `main` commit `5aff1913ad198880930626520e7d09c6fcc00f79` and completed successfully. This is historical evidence for the pre-PR #6 baseline, not the latest run. The backend, frontend Node `22.12.0`, frontend Node `24.x`, and Python dependency-security jobs all passed.

- **Backend:** workflow `.github/workflows/ci.yml` runs locked dependency checks, lint/format/type checks, fresh and lifecycle-database migrations, then the full `uv run pytest -q` discovery with JUnit and `backend/app` coverage XML. JUnit reports **1,313 passed, 6 skipped, 0 failed**. Artifacts `backend-test-reports` retain `junit.xml` and `coverage.xml`.
- **Skip accountability:** `scripts/check_backend_junit_skips.py` checks the backend JUnit report. Running that checker against the retained run-51068147342 JUnit report verified the exact six approved infrastructure-dependent test IDs and reason categories; **6 skipped, 0 passed, 0 failed among those six, 0 unapproved skips**. Its summary explicitly says skipped outcomes count as zero passes and dedicated-environment acceptance is **PENDING**. This is accountability evidence, not live runtime acceptance.
- **The six tests that were pending in this run:** `test_live_compose_broker_accepts_authenticated_fixed_profile`; `test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles`; `test_real_docker_runtime_validates_generated_react_project_profiles`; `test_real_docker_runtime_isolates_concurrent_workspaces`; `test_real_runtime_through_authenticated_broker_api`; and `test_standalone_html_upload_reconstruct_validate_and_download_package`. The Compose test lacked its configured broker-container selector; the five runtime tests lacked the Docker/pinned executor image prerequisite. No test in this historical run is counted as passing. Several exercise Docker locally or in-process broker transport and do not by themselves prove remote worker-to-broker TLS, network policy, VM placement, or container-escape resistance.
- **Frontend:** both Node matrix jobs passed their dependency audit, Vitest, production build, and OpenAPI compatibility checks. Their retained JUnit reports each contain **151 tests, 0 failures, 0 errors**. Artifacts are `frontend-test-reports-node-22.12.0` and `frontend-test-reports-node-24.x`.
- **Python dependency security:** the `dependency-security` job downloads Google OSV-Scanner `v2.8.0`, verifies the official checksum manifest and Linux AMD64 binary, and scans committed `uv.lock` with `--all-packages --format=json`. The run artifact reports scanner status `clean`, exit code `0`, and **78 packages**; no applicable findings were reported. The report artifact is `python-dependency-security`. This is a point-in-time advisory-database result, not a guarantee against future or unknown vulnerabilities.
- **Artifact retention:** all four run-51068147342 artifacts were reported unexpired, with expiry `2027-03-22T13:21:41Z` at inspection.

The workflow at that baseline kept the full backend pytest suite and frontend `npm audit`, tests, build, and API checks. The OSV job is scheduled and runs on pushes and pull requests. A scanner failure or scan/database error fails the job rather than being reported as clean. At that time, hosted CI did not build/configure the validation broker or executor image and did not execute the six Docker/broker checks; PR #6 added a separate dedicated acceptance job, recorded below.

### Latest merged-baseline CI (PR #6)

GitHub Actions run [51107790603](https://github.com/arifxlab/forgestruct/actions/runs/51107790603) ran on merge commit `25b11caac55780902a890537d0be61353f676970` and succeeded. All five jobs passed: backend, frontend Node `22.12.0`, frontend Node `24.x`, Python dependency security, and **Dedicated Docker/broker acceptance**.

- **Dedicated execution environment:** the `validation-runtime-acceptance` job ran on an ephemeral GitHub-hosted Ubuntu `24.04` runner using its local Docker Unix socket (Docker Engine `28.0.4`, cgroup v2). The job built the executor image (`sha256:6f1635a71a6c4487924b42ad5421eb237f91f200e2c5b3a6c78d7c65a0f6716d`), started the broker for this run, and used a disposable PostgreSQL service bound to loopback. The retained `environment.txt` records a synthetic token directory owned by `10001:10001` with mode `0700` and token file owned by `10001:10001` with mode `0400`; it contains no token value.
- **Six Docker/broker tests — PASS in this job:** the retained `validation-runtime-acceptance` JUnit report contains exactly **6 tests, 0 skipped, 0 failures, 0 errors**. It records `test_live_compose_broker_accepts_authenticated_fixed_profile`; `test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles`; `test_real_docker_runtime_validates_generated_react_project_profiles`; `test_real_docker_runtime_isolates_concurrent_workspaces`; `test_real_runtime_through_authenticated_broker_api`; and `test_standalone_html_upload_reconstruct_validate_and_download_package`. The workflow invokes the strict JUnit checker with `--require-all-passed`, so a missing, skipped, failed, or unapproved outcome fails the job. The broad backend suite retains its separate skip-accountability behavior; those outcomes are not what this dedicated JUnit report measures.
- **Artifacts:** `validation-runtime-acceptance`, `backend-test-reports`, `frontend-test-reports-node-22.12.0`, `frontend-test-reports-node-24.x`, and `python-dependency-security` were available and unexpired at verification; GitHub listed expiry `2027-03-22T16:19:52Z`.
- **Scope limitation:** this is executed Docker/broker integration evidence on a disposable hosted runner, not proof of the selected production Dedicated VM architecture. The tests include broker-local or in-process API paths; they do not establish remote worker-to-broker TLS, production network/firewall enforcement, a deployed VM boundary, container-escape resistance, or production certification. The six test IDs are no longer outstanding as unexecuted CI acceptance, but these separate operational/security criteria remain open.

### Merged CI improvements and migration evidence

These records distinguish each merged change and its CI run. The merge commits are part of the current `25b11ca…` baseline; each cited run remains evidence for its own commit and executed scope.

- **PR #2 — CI reports and Python dependency scan:** merged as `e0eb92a87a5b971b121846f3e562a948532e22da`; post-merge run [51035445394](https://github.com/arifxlab/forgestruct/actions/runs/51035445394) passed. It added backend JUnit/coverage artifacts, Node-version-specific frontend JUnit artifacts, and the recurring pinned OSV-Scanner lockfile job. The official v2.8.0 release checksum manifest and Linux binary are verified in the workflow. The separate recorded point-in-time audit at `2026-12-22 12:32:07.4853270 +05:00` covered all 78 locked package records (direct, transitive, development, optional, and platform-conditional entries) and reported zero applicable findings. No future or unknown-vulnerability guarantee follows from that clean result.
- **PR #3 — populated M11→M12 migration regression:** merged as `630d9d0ea9ee23d5439c5a7c19350e92e991d334`; post-merge run [51047771486](https://github.com/arifxlab/forgestruct/actions/runs/51047771486) passed, including execution of the new regression against CI's disposable PostgreSQL service. The test begins at verified M11 head `a9f11c72e6d4`, seeds synthetic M11 relational records, then upgrades through all six M12 revisions to `f0b64a179c32`. It asserts preservation and file identity/hash, report/plan lineage, expected processing-operation backfill, validated foreign keys, Alembic current/heads, and no pending Alembic operations; it drops its unique test database. The run reported **1,308 passed, 6 skipped**; those six were the Docker/broker checks, not migration skips. This is repeatable synthetic CI evidence, not production-scale data or physical-file recovery evidence.
- **PR #4 — CI skip accountability:** merged as `5aff1913ad198880930626520e7d09c6fcc00f79`; post-merge run [51068147342](https://github.com/arifxlab/forgestruct/actions/runs/51068147342) passed all four jobs. The JUnit checker requires the six known test outcomes and approved skip reasons and fails on unexpected/missing skips; that run's report confirms six infrastructure skips and zero unapproved skips. This historical result was superseded for test execution by the PR #6 dedicated acceptance job below.
- **PR #6 — dedicated Docker/broker acceptance:** merged as `25b11caac55780902a890537d0be61353f676970`; post-merge run [51107790603](https://github.com/arifxlab/forgestruct/actions/runs/51107790603) passed all five jobs. Its dedicated ephemeral-runner job executed the six test IDs listed above, and the retained JUnit records **6 passed, 0 skipped, 0 failed, 0 errors** under the strict acceptance gate. The five evidence artifacts were unexpired at verification. This closes the six tests' pending execution gap in CI only; it does not prove remote TLS, production VM/network isolation, or security certification.

### Historical evidence (not a rerun at the current baseline)

- The prior acceptance-matrix audit covered baseline `3182714565cf7a0eef2293b72edaea070d9e5526` and GitHub Actions run [50919819150](https://github.com/arifxlab/forgestruct/actions/runs/50919819150). Its successful job conclusions remain evidence for that historical commit only; its statements that JUnit reports, current test counts, and recurring Python advisory scanning were unavailable are superseded by PR #2 and the current run above.
- `docs/M11_PRODUCTION_READINESS.md` §15 records an earlier disposable Compose exercise: production-mode API/workers/PostgreSQL/Redis/Nginx health, upload/transform, container recreation, custom-format database backup verification and restore to a new `forgestruct_restore_` target, migration chain and `alembic check`, backend **1,032 passed, 15 skipped**, frontend **115 passed**, and build/static/OpenAPI checks. The report says public HTTPS was not verified. These are documented historical results; they are not results from run `51068147342` or a rerun at this baseline.
- `docs/M6_TRANSFORMATION_ENGINE_CLOSEOUT.md` records an earlier Edge/browser journey. It is historical evidence from an older revision, not an exact-baseline authenticated browser acceptance run. The available evidence does not establish its exact baseline SHA.
- Other milestone closeout documents are useful design and historical test records, but are not substituted for current-baseline execution records.

### Supplemental evidence from prior Junie records (separate from exact-baseline CI)

These are separately reported point-in-time results and attempts. They are not represented as the current CI run or as production certification:

- **M11→M12 populated migration rehearsal — PASS for the exercised synthetic relational dataset, with qualifications.** Exact database, count, identity, lineage, and verification details are recorded under M12 below. The source was the prior Junie rehearsal report in conversation history; no separate artifact path was recorded.
- **Earlier local live Docker broker attempt — BLOCKED.** The shared Docker daemon had unrelated active workloads, so that attempt was unsafe; zero tests ran and no containers or resources were changed. This is not an implementation failure. The later PR #6 dedicated hosted-runner job successfully executed the six specified Docker/broker tests; the historical block remains true for the local attempt and does not imply the CI tests are still unexecuted.
- **Authenticated browser E2E — BLOCKED.** No isolated test stack or browser E2E framework was available, and the available Docker context was shared; zero journeys completed. This is not evidence of failed application behavior.
- **Held-out reconstruction benchmark — BLOCKED.** Independent provenance, adjudication, and evaluation evidence are missing; no sample was selected or evaluated.
- **Validation executor security assessment — PARTIAL.** A read-only source/configuration review identified risks summarized under M12 below. That assessment did not perform a penetration test or live enforcement test; the later PR #6 runtime checks provide limited execution evidence but no container-escape certification.

## Milestone acceptance matrix

### M0 — Engineering Foundation — PARTIAL

- **Acceptance intent:** reproducible project setup, dependency locks, configuration, engineering documentation/tooling, and CI.
- **Implementation/configuration:** `pyproject.toml`, `uv.lock`, `apps/web/package-lock.json`, `.env.example`, `infrastructure/docker/`, and `.github/workflows/ci.yml`.
- **Test/evidence type:** CI setup, locked dependency installation, lint/format/type checks, migrations, backend tests, frontend tests/build, and API parity; no separate M0 product test suite.
- **Execution evidence:** latest merged-baseline run `51107790603` passed backend, both frontend Node matrix jobs, Python dependency security, and dedicated Docker/broker acceptance; reports and the distinction between ordinary-suite skips and dedicated test passes are detailed above.
- **Not covered / remaining:** a fresh-machine operator setup is not independently demonstrated. Documentation disagrees about current status: `README.md` §Project Status still says M8 is current and hosted CI is pending; `docs/ROADMAP.md` §Current Development Position says M12.6 is in progress; `docs/OPERATIONS.md` retains M5-era migration summaries. **Verdict rationale:** PARTIAL pending setup verification and documentation reconciliation.

### M1 — Backend Foundation — PASS

- **Acceptance intent:** FastAPI application/configuration, PostgreSQL persistence, async database access, Alembic migrations, health endpoints, and test infrastructure.
- **Implementation:** `backend/app/main.py`, `backend/app/core/config.py`, `backend/app/db/`, SQLAlchemy models, and `alembic/`.
- **Automated tests:** unit `tests/unit/test_config.py`, `tests/unit/test_health.py` (including `test_liveness_does_not_consult_external_dependencies` and `test_readiness_checks_database_redis_and_storage_with_bounded_timeout`); database integration `tests/integration/test_health.py` and `tests/integration/test_database_constraints.py`.
- **Test types/evidence:** unit and PostgreSQL integration tests; latest merged-baseline CI passed fresh PostgreSQL migration, `alembic check`, and full backend pytest step.
- **Not covered:** public deployment and production operational readiness are outside this milestone's PASS claim.

### M2 — File Management Foundation — PARTIAL

- **Acceptance intent:** project/workspace-scoped upload, staging, registration, integrity validation, storage, metadata, authorization, deletion/purge, and recovery.
- **Implementation areas:** file registration/content APIs and services in `backend/app/api/` and `backend/app/services/`; storage and staging abstractions; `FileAsset`, registration/processing operations, storage-write intents, and purge lifecycle; frontend file, project, registration, and purge views under `apps/web/src/features/`.
- **Relevant migrations:** `b8128cf55e81`, `d04e2bc597a1`, `e512ad80c7f4`, and project-purge lifecycle migration `f4a2d8e617bc`.
- **Automated tests:** unit `tests/unit/test_file_staging.py`, `tests/unit/test_file_registration*.py`, `tests/unit/test_file_content.py`, `tests/unit/test_file_deletion_api.py`, and `tests/unit/storage/`; database/storage integration `tests/integration/test_file_registration_*_integration.py`, `tests/integration/test_file_deletion_integration.py`, `tests/integration/test_storage_orphan_cleanup_integration.py`, and `tests/integration/test_auth_authorization_integration.py`.
- **Test types/evidence:** unit, API, PostgreSQL/storage integration; full backend suite passed in latest merged-baseline CI. Test file presence is not a claim that each named test's individual outcome was reported by Actions.
- **Not covered / remaining:** no scheduled staging retention or automated storage/database reconciliation; operational repair and alternate storage backends are absent; controlled worker interruption/ambiguous-commit recovery and complete browser lifecycle are not demonstrated. `docs/REQUIREMENTS.md` still marks full project-scoped file management and the complete authenticated file-management API partial. **Verdict rationale:** PARTIAL.

### M3 — File Intelligence and Format Detection — PASS

- **Acceptance intent:** identify formats from file bytes rather than relying solely on filename or MIME type; represent unknown/unsupported formats safely.
- **Implementation:** `backend/app/services/file_format_detection.py`.
- **Automated tests:** `tests/unit/test_file_format_detection.py`, including `test_detects_docx_from_package_contents_not_filename_or_extension`, `test_arbitrary_zip_remains_zip`, `test_detects_utf8_and_bom_marked_utf16_text_by_content`, and `test_empty_and_binary_files_are_not_misidentified_as_text`.
- **Test types/evidence:** unit tests; latest merged-baseline backend suite passed in CI.
- **Not covered / remaining:** format detection does not mean every detected format has an extractor. Unsupported formats remain unsupported as stated in `docs/REQUIREMENTS.md` and `docs/ROADMAP.md`.

### M4 — PDF Intelligence — PASS

- **Acceptance intent:** validate and extract PDF metadata and per-page text, persist normalized results, and provide authorized creation/retrieval APIs.
- **Implementation:** `backend/app/services/pdf_extraction.py`, PDF processing/persistence services, PDF API/models, and migration `49972ecf9ff8_add_pdf_extraction_persistence.py`. The parser uses a child process with configured byte, page, output, and time limits.
- **Automated tests:** `tests/unit/test_pdf_extraction.py`, `tests/unit/test_pdf_extraction_api.py`, PDF service tests, `tests/integration/test_pdf_processing_integration.py`, and `tests/integration/test_pdf_lifecycle_api_integration.py`.
- **Test types/evidence:** unit, API, storage, and PostgreSQL integration; latest merged-baseline backend CI passed.
- **Not covered / remaining:** OCR, scanned-document recognition, image extraction, and embeddings are explicitly deferred. Child-process time/resource limits are not host security certification.

### M5 — Document Processing and Extraction — PASS

- **Acceptance intent:** durable, bounded extraction with format-specific structure and provenance for PDF, DOCX, XLSX, CSV, and TXT.
- **Implementation:** format-specific APIs, models, extraction services, and frontend extraction/status views. Relevant migrations: `3e7268d45f91`, `a11c5c7e902d`, `e2a41d8c6b7f`, and `f0e2d17c8a9b`.
- **Automated tests:** format-specific unit/API tests; PostgreSQL worker/lifecycle integrations include `tests/integration/test_docx_processing_integration.py`, `tests/integration/test_xlsx_processing_integration.py`, `tests/integration/test_csv_extraction_api_integration.py`, `tests/integration/test_txt_extraction_integration.py`, `tests/integration/test_pdf_processing_integration.py`, and PDF lifecycle integration.
- **Test types/evidence:** unit, API, frontend Vitest, worker/database integration; latest merged-baseline backend/frontend CI passed.
- **Not covered / remaining:** TXT encoding support is limited; OCR and other spreadsheet formats are deferred. DOCX/XLSX/TXT thread timeouts do not forcibly terminate parser threads and do not provide OS-enforced CPU/RSS caps. Browser extraction tests are not part of CI.

### M6 — Transformation Engine — PASS

- **Acceptance intent:** eight deterministic, registered, authorized transformations using durable worker operations, separate output assets, hashes/provenance, and safe downloads.
- **The eight supported pairs:**

  | Source | Output |
  |---|---|
  | XLSX | CSV |
  | CSV | JSON |
  | JSON | CSV |
  | CSV | XLSX |
  | JSON | XLSX |
  | XLSX | JSON |
  | JSON | HTML |
  | CSV | HTML |

- **Implementation:** `backend/app/services/transformation_engine.py`, transformation adapters and admission/completion services, generic capability/status/content APIs, and React discovery/action/status components under `apps/web/src/features/csv-export/`. Source files remain immutable; spreadsheet values are emitted safely; HTML is escaped; outputs have separate asset identities.
- **Automated tests:** `tests/unit/test_transformation_adapters.py`, `tests/unit/test_transformation_engine.py`, `tests/unit/test_transformations_api.py`, capability/API tests, `tests/integration/test_registered_transformation_integration.py`, and pair-specific CSV/JSON/XLSX integration tests. Frontend Vitest covers discovery/status views.
- **Test types/evidence:** unit, API, PostgreSQL/worker integration, frontend Vitest; latest merged-baseline CI backend/frontend suites and OpenAPI parity passed.
- **Not covered / remaining:** no exact-baseline browser run over all eight pairs. The Edge journey in `docs/M6_TRANSFORMATION_ENGINE_CLOSEOUT.md` is older historical evidence. HTML as a source, chaining, and hard process sandboxing are explicitly out of scope.

### M7 — Asynchronous Processing Infrastructure — PARTIAL

- **Acceptance intent:** durable operation state, claims, leases/renewal, retries, recovery, cancellation, fencing, concurrency, worker health, and operator visibility.
- **Implementation:** PostgreSQL-backed registration/processing operations and workers, claim/completion/failure services, write intents and purge worker, and worker-process registry. Relevant migrations: `6448b1dfa444`, `ab18cd27ef90`, and `7a34d9c2e501`.
- **Automated tests:** unit operation/lease/executor tests; PostgreSQL integration `tests/integration/test_processing_operation_admission_integration.py`, `test_processing_operation_claim_integration.py`, `test_processing_operation_completion_integration.py`, `test_processing_operation_failure_integration.py`, `test_processing_operation_lease_integration.py`, `test_processing_operation_worker_concurrency_integration.py`, `test_processing_operation_worker_failure_integration.py`, `test_processing_worker_registry_integration.py`, and operator API tests.
- **Test types/evidence:** unit and PostgreSQL concurrency/lifecycle integration; latest merged-baseline backend suite passed.
- **Not covered / remaining:** automated failure/retry/fencing tests provide meaningful coverage, but deliberate mid-operation kill-and-restart at the exact baseline is not demonstrated. Process supervision, alerting, and time-series export are documented as deferred. **Verdict rationale:** durable core is evidenced; operational recovery remains partial.

### M8 — AI Intelligence Integration — PASS

- **Acceptance intent:** optional provider-independent structured analysis while deterministic file operations remain useful with AI disabled.
- **Implementation:** `backend/app/ai/` provider contracts/registry, mock and Gemini adapters, analysis APIs/models, bounded evidence/redaction, project-scoped quotas, and React AI panel; migration `c8d41e7f2a90`.
- **Automated tests:** `tests/unit/test_ai_provider.py` covers disabled/missing-key diagnostics and mocked Gemini response handling; `tests/integration/test_ai_analysis_integration.py` covers durable worker/persistence, authorization, redaction, and failure paths; frontend `ai-analysis-panel.test.tsx`.
- **Test types/evidence:** unit, PostgreSQL/worker integration, frontend Vitest; latest merged-baseline CI passed.
- **Not covered / remaining:** no live Gemini request or provider/account quota/data-handling verification. Per-project limits are not global cross-worker token/cost accounting. No complete authenticated browser AI workflow is demonstrated.

### M9 — Search and Retrieval — PASS

- **Acceptance intent:** authenticated, project-scoped lexical search over persisted PDF, DOCX, XLSX, CSV, and TXT extraction rows, with source references and bounded paging.
- **Implementation:** `backend/app/services/project_search.py`, search API/schemas, project search frontend, and PostgreSQL expression GIN indexes; migration `a9f11c72e6d4`.
- **Automated tests:** `tests/integration/test_project_search_service_integration.py` and `tests/integration/test_project_search_api_integration.py`, plus deletion/authorization/search unit tests. Coverage includes supported source formats, filename matching, phrases, deleted/failed exclusion, paging, authorization, and index eligibility.
- **Test types/evidence:** unit, PostgreSQL/API integration, frontend tests; latest merged-baseline backend/frontend CI and API parity passed.
- **Not covered / remaining:** lexical search only; no browser E2E or production corpus/load/latency benchmark. These are limitations rather than evidence of a defect in the tested lexical scope.

### M10 — Security, Reliability and Scale — PARTIAL

- **Acceptance intent:** enforce request/upload/parser bounds, authorization, safe errors/logging, database-backed lifecycle reliability, and bounded operational metrics.
- **Implementation:** `RequestBodyLimitMiddleware`, authentication/role checks, API error/logging controls, parser and query bounds, health and metrics. No M10 migration.
- **Automated tests/evidence:** `tests/unit/test_request_body_limit.py`, `tests/unit/test_config.py`, `tests/unit/test_auth.py`, `tests/unit/test_health.py`, authorization and processing integration tests; latest merged-baseline CI passed. Frontend `npm audit` passed on Node `22.12.0` and `24.x`. Recurring Python lockfile scanning now runs in CI using checksum-verified OSV-Scanner `v2.8.0`; run `51068147342` scanned all 78 `uv.lock` package records and reported a clean result. The prior point-in-time audit timestamp and details are recorded above. The scan is not a guarantee against future/unknown vulnerabilities.
- **Not covered / remaining:** no formal penetration test or container-escape certification; parser CPU/memory is not OS-isolated; malware scanning, general storage quotas, and global API rate limiting are absent; no representative load/capacity benchmark. **Verdict rationale:** PARTIAL.

### M11 — Production Readiness and Release — PARTIAL

- **Acceptance intent:** self-hosted Compose deployment, private service networking, health checks, non-root/read-only containers, migrations, backup/restore, storage reconciliation, and operator runbooks.
- **Implementation:** `infrastructure/docker/` Dockerfiles, Compose and Nginx configurations; `scripts/database_backup.py`; `scripts/storage_write_intent_inventory.py`; `docs/M11_PRODUCTION_READINESS.md`.
- **Tests/evidence:** `tests/unit/test_database_backup.py` tests safeguards, not an actual restore. Historical operational results are recorded in `docs/M11_PRODUCTION_READINESS.md` §15 (see Historical evidence). PR #6 CI builds and runs the validation broker Compose service on an ephemeral runner for the bounded M12 tests; it is not a full M11 deployment, backup/restore, or public endpoint rehearsal.
- **Not covered / remaining:** historical disposable Compose/backup evidence has not been rerun at the current baseline. No actual public DNS/TLS/firewall endpoint, off-host encrypted backup/retention, coordinated database+storage-volume backup, automated restore schedule, HA/release automation, or production performance certification. **Verdict rationale:** deployment foundation is evidenced; production readiness remains environment- and operator-dependent.

### M12 — Reconstruction and Modernization — PARTIAL

- **Acceptance intent:** evidence-based analysis and planning; isolated validation; separate faithful-generation artifacts; validation-gated packaging and purge; bounded modernization analysis with explicit limitations.
- **Implementation:** APIs `backend/app/api/reconstruction.py` and `backend/app/api/modernization.py`; services for source/behavior analysis, planning, validation, generation, packaging, purge, and modernization; frontend under `apps/web/src/features/reconstruction/`.
- **Relevant migrations:** M11 reconstruction base `a82d10f44c6e` (down revision `a9f11c72e6d4`), then `c7f5a1d9e204`, `f4a2d8e617bc`, `d7b1c9a4f263`, `e9c2a3715f04`, and `f0b64a179c32`.
- **Automated tests:** database-backed `tests/integration/test_reconstruction_workflow_integration.py` covers workflow/API/purge paths. Unit tests include `tests/unit/test_reconstruction_migration.py`, `test_reconstruction_source_analysis.py`, `test_reconstruction_behavior_analysis.py`, `test_reconstruction_planning.py`, `test_reconstruction_generation.py`, `test_reconstruction_validation.py`, `test_modernization_analysis.py`, and `test_modernization_benchmark.py`. The populated regression is `tests/integration/test_m11_m12_migration_regression.py` and runs in the backend CI suite.
- **Populated migration regression — CI evidence:** PR #3 post-merge run `51047771486` passed the test; runs `51068147342` and `51107790603` also passed their backend jobs with this regression in the suite. It creates a unique disposable PostgreSQL database, upgrades to M11 head `a9f11c72e6d4`, seeds synthetic records, and advances through each of the six M12 revisions to `f0b64a179c32`. Assertions cover record preservation, file ID/SHA-256, reconstruction report/plan lineage, expected `reconstruction_analysis` backfill, 86 validated foreign keys, rejected invalid foreign key, Alembic current/heads, and `alembic check`; the database is dropped in `finally`. This is synthetic relational CI evidence, not production-scale or physical-file recovery proof.
- **Supplemental M11→M12 rehearsal — PASS only for the exercised synthetic relational dataset, with qualifications:** The prior Junie rehearsal report (no separate artifact path recorded; not rerun for this matrix update) used disposable PostgreSQL database `forgestruct_m11_m12_rehearsal`, role `forgestruct_rehearsal`, PostgreSQL server ID `7722016630415863842`, at `127.0.0.1:25432`. Preserved relational counts were: users 2, workspaces 1, memberships 2, projects 1, batches 1, registrations 1, assets 1, storage intents 1, and processing operations 1 before / 2 after the expected `reconstruction_analysis` backfill. The recorded file identity was file ID `66666666-6666-4666-8666-666666666601`, SHA-256 `2b3a5e3b9937221ecb4a7f356a20dc9929432205dabe40273cb555e5d31f8dab`. Report revision 1 had SHA-256 `773817ff0c51d0ba30588cfea042916a3ba2e502eef991310ba8642c6c90d2d3`; plan revision 1 had SHA-256 `7b2048d284910cbad8e5676596c9fb7bf707cdc0ebb20f636dbf859ee4d039e6` and referenced report revision 1 with the matching report hash.

  The separately reported rehearsal chain was `a82d10f44c6e → c7f5a1d9e204 → f4a2d8e617bc → d7b1c9a4f263 → e9c2a3715f04 → f0b64a179c32`; Alembic current/head was `f0b64a179c32`, with one Alembic version row. Eighty-six public foreign keys were validated, `alembic check` reported no new operations, and 14 migration/reconstruction integration cases passed in 25.34 seconds. A SQLAlchemy cyclic-FK sorting warning was observed, so schema comparison is qualified; the live foreign-key validations passed. **Dataset limitation:** no physical file object was included; only relational file/storage metadata and the recorded identity/hash were exercised. This PASS applies only to the stated synthetic relational dataset and checks, not to production-scale data or physical-file availability.
- **Frontend/browser evidence:** `apps/web/src/features/reconstruction/reconstruction-page.test.tsx` uses Vitest/Testing Library and mocks project access. This is not authenticated browser E2E. No Playwright/Cypress browser suite is configured in `apps/web/package.json` or CI. The separate authenticated browser attempt was **BLOCKED**: no isolated test stack or browser E2E framework was available, and the available Docker context was shared with unrelated active containers. Zero journeys were completed; no services or test accounts were created and no screenshots or traces were produced. This does not indicate failed application behavior.
- **Validation runtime acceptance:** the ordinary backend suite retains skip-accountability for missing Docker/image/broker prerequisites. Separately, PR #6 run `51107790603` built the executor, started a run-scoped broker on the ephemeral runner's local Docker daemon, provisioned loopback-only synthetic PostgreSQL, and executed the six exact Docker/broker tests: **6 passed, 0 skipped, 0 failures, 0 errors**. The JUnit and environment evidence are in the unexpired `validation-runtime-acceptance` artifact. An earlier local attempt remains historically **BLOCKED** because the available shared daemon had unrelated workloads; no containers/resources were changed in that attempt. The hosted CI job does not verify remote worker-to-broker TLS, production VM placement, external network rules, or container-escape resistance.
- **Generation and packaging:** focused tests include `test_standalone_html_generates_reproducible_react_project`, `test_multifile_project_preserves_styles_scripts_assets_and_hashes`, `test_secret_runtime_files_are_excluded_and_source_build_config_is_inert`, and `test_standalone_html_upload_reconstruct_validate_and_download_package`. Dynamic/scripted pages may be preserved in an inert source-document frame; benchmark checks do not execute output pages or prove behavior equivalence.
- **Benchmark and modernization:** `test_development_corpus_measures_source_evidence_and_package_integrity` checks four synthetic M12.9 development cases and structural/package integrity using synthetic successful validation records. The held-out-labeled case is `pending_independent_review`; independent provenance, adjudication, and evaluation evidence are missing, so the held-out assessment is **BLOCKED** and no sample was selected or evaluated. Runtime behavior, comparative quality, and reconstruction behavior equivalence remain unverified. M12.7's synthetic modernization corpus also lacks held-out adjudication and comparative quality evidence. Modernization is bounded analysis, not verified automatic refactoring.
- **Validation executor security assessment — PARTIAL, read-only source/configuration review:** identified high-risk shared-host Docker socket authority at `infrastructure/docker/docker-compose.yml` and the broker runtime; token-file ownership/modes are not enforced by the application; effective container `PidsLimit` is not asserted; startup cleanup uses a global managed label without broker-instance ownership; a shared bearer capability relies on worker-side lineage checks; Docker volumes lack a total disk quota; and npm transitive dependencies/API base images/build provenance are not fully locked or attested. PR #6 adds bounded runtime execution evidence and checks synthetic token metadata in CI, but it does not remediate those findings or establish production enforcement. No penetration test, production-boundary validation, or container-escape certification occurred. The separate security-remediation plan remains planning-only.
- **Verdict rationale:** analysis/planning and artifact integrity have substantial automated coverage; the synthetic populated migration regression has repeatable CI evidence; and PR #6 demonstrates all six targeted Docker/broker test cases on an ephemeral hosted runner. Deployed VM/TLS/network isolation, browser verification, held-out adjudication, and behavior-preservation acceptance remain open. Therefore M12 remains PARTIAL.

## Cross-cutting acceptance and open criteria

| Area | Evidence in scope | Current finding |
|---|---|---|
| Project/workspace and file lifecycle | M2 registration, content, storage, authorization, deletion/purge APIs/services and integration tests; frontend project/file views | Core code and automated test evidence exist; scheduled retention, reconciliation, controlled interruption recovery, and complete browser lifecycle remain open. |
| Upload validation, storage, metadata, authorization | M2 tests and storage/auth integrations; request bounds under M10 | CI suite passed; no full authenticated browser lifecycle or operational reconciliation/repair proof. |
| Extraction and supported formats | M3–M5 format detection and PDF/DOCX/XLSX/CSV/TXT services/tests | Tested extraction scope has CI evidence; OCR, scanned PDFs, images, additional spreadsheet formats, and stronger resource isolation are deferred/unverified. |
| Eight transformations | M6 adapters/engine/API/frontend and integration tests; pair list above | Automated backend/frontend CI passed; no exact-baseline all-pairs browser E2E. |
| Durable workflows, retry/recovery, cancellation, concurrency | M7 operations, lease, worker, failure, and concurrency tests | Strong unit/database integration evidence; exact-baseline process-kill recovery and operational supervision not demonstrated. |
| Search/retrieval | M9 search service/API, GIN indexes, project-scoped authorization tests | Lexical behavior has CI evidence; no corpus-scale performance benchmark or browser E2E. |
| Authentication/authorization | `tests/unit/test_auth.py`, `tests/integration/test_auth_authorization_integration.py`, workspace-owner tests, auth checks across APIs | Automated backend evidence; no demonstrated authenticated browser E2E, self-registration/password reset/MFA/identity-provider flow. |
| API contracts and frontend integration | OpenAPI parity, frontend Vitest/build on Node 22/24, retained frontend JUnit | Current CI passed with 151 tests per Node version; component tests and contract parity do not demonstrate end-to-end authenticated browser use. |
| Security/configuration/resource limits | M10 middleware/config/auth/parser/query tests, frontend `npm audit`, recurring OSV-Scanner, read-only executor source/configuration assessment, PR #6 bounded runtime job | Latest lockfile scan was clean for 78 packages; future/unknown vulnerabilities remain possible. Assessment is PARTIAL; formal penetration testing, production-boundary enforcement, container-escape certification, complete OS-level parser sandbox, and capacity testing are open. |
| Docker deployment, health, backup, restore | Docker configs and M11 runbook; historical disposable Compose and DB backup/restore record | Prior operational run exists, but not repeated at baseline; public HTTPS and off-host/coordinated storage recovery remain unverified. |
| Reconstruction analysis/planning/validation/generation/package/purge | M12 services, migration and workflow tests, automated populated migration regression, synthetic rehearsal, PR #6 runtime JUnit | Six Docker/broker test cases passed in ephemeral-runner CI; deployed VM/TLS/network isolation and independent behavior-equivalence acceptance are not established. |
| Modernization | M12.7 static analysis and synthetic benchmark tests | Bounded analysis only; held-out assessment is BLOCKED by missing independent provenance/adjudication/evaluation; no verified automatic refactoring or comparative quality claim. |
| Frontend usability/authenticated workflows | Vitest/component tests and historical M6 Edge record | Separate authenticated browser attempt was BLOCKED with zero completed journeys; no authenticated browser workflow is demonstrated at the audit baseline. |

## Known verification items (seven tracked)

1. **Dedicated Docker/broker test execution — PASS in CI; production boundary open:** PR #6 run `51107790603` executed the six named test cases on an ephemeral Ubuntu 24.04 runner; its retained JUnit records **6 passed, 0 skipped, 0 failed, 0 errors**. They are no longer outstanding as unexecuted CI acceptance. The earlier local attempt remains **BLOCKED** because the shared daemon had unrelated active workloads; zero tests ran and no resources changed in that attempt. This CI evidence does not establish remote TLS, production VM/network isolation, or container-escape resistance.
2. **Authenticated browser E2E — BLOCKED:** no isolated test stack or browser E2E framework was available, and the Docker context was shared. Zero journeys completed; this is not evidence of failed application behavior.
3. **M11→M12 migration rehearsal and CI regression:** the populated synthetic regression passed in CI run `51047771486` and is in current baseline; the prior manual rehearsal details are under M12. Manual rehearsal had no physical file object and no separate artifact path; neither record proves production-scale upgrade behavior.
4. **Python dependency vulnerability scan — PASS for the recorded point-in-time results:** recurring checksum-verified OSV-Scanner `v2.8.0` scanning now runs against all packages in `uv.lock`; run `51068147342` scanned 78 package records and reported clean. This does not guarantee future or unknown dependency security.
5. **Held-out reconstruction benchmark adjudication — BLOCKED:** independent provenance, adjudication, and evaluation evidence are missing. Synthetic development checks do not establish reconstruction quality or behavior equivalence.
6. **Formal security certification — PARTIAL assessment only:** a read-only source/configuration review identified risks, and PR #6 exercised bounded runtime checks on an ephemeral runner; no penetration test, production-boundary enforcement, or container-escape certification occurred.
7. **Public HTTPS and off-host backup/restore:** these depend on external DNS, certificate, firewall, storage, and operator infrastructure and remain unverified.

## Additional gaps identified

- No representative throughput, latency, load, or capacity test.
- No scheduled staging retention or automated periodic storage reconciliation; operational repair and alternate storage backends are not present.
- No OS-enforced CPU/memory sandbox for all parser formats; parser thread timeouts do not forcibly terminate all work.
- No coordinated database plus storage-volume backup utility or demonstrated off-host restore.
- No complete authenticated browser journey recorded at this baseline.
- No account self-registration, password-reset, MFA, or identity-provider flow was established by the reviewed evidence.
- Modernization is bounded/static analysis, not automatic refactoring; held-out comparative-quality claims remain disabled.
- Top-level `README.md`, `docs/ROADMAP.md`, and `docs/OPERATIONS.md` status/migration information is stale or inconsistent with the M12 baseline and CI evidence.

## Prioritized verification sequence

Perform environment-dependent work only in disposable, isolated resources; never point commands at production or existing user data. Capture actual pass/fail/skip output rather than inferring execution from test presence.

1. **Verify the deployed validation boundary.** The six targeted Docker/broker tests have passed in PR #6's ephemeral hosted-runner job; do not treat them as pending or repeat them against the shared daemon. In a separately authorized dedicated Linux VM, verify daemon/socket locality, private TLS and network boundaries, effective container policies, cleanup, and recovery. No production VM, remote worker-to-broker route, or container-escape claim is established by the hosted run.
2. **Run authenticated browser acceptance after API/runtime gates.** Use a disposable test stack and synthetic owner/member/viewer accounts. Cover login, project/file upload and registration, extraction/search, all eight transformations, reconstruction submission/status/download, authorization denial, and deletion/purge. No browser framework or isolated stack was available in the blocked attempt; use a reviewed E2E harness or documented manual operator run. Component tests alone do not close this gap.
3. **Independently adjudicate held-out reconstruction and modernization cases.** Establish independent provenance and frozen blind splits; record reviewer, rubric, evidence, uncertainty, and acceptance thresholds. Do not infer this from synthetic development tests.
4. **Close remaining security and capacity gaps.** Preserve and monitor recurring Python lockfile scan artifacts, obtain formal penetration/container-boundary review, and perform representative load/resource tests before publishing capacity claims. The existing clean OSV result is point-in-time only.
5. **Close deployment operations in external infrastructure.** Configure real DNS/TLS/firewall and verify HTTPS externally; practice backup/restore into a new disposable target and verify representative data plus storage-volume consistency/off-host recovery. These cannot be established from local Compose configuration alone.
6. **Extend migration evidence only where acceptance requires it.** The automated and supplemental synthetic relational regressions passed their recorded scopes, but no physical file object was included in the manual rehearsal. If physical-file preservation or more representative production-scale data is part of the acceptance criterion, capture an auditable run artifact and rehearse that additional scope on a disposable database.

### Current CI evidence commands and outputs

The commands below are present in `.github/workflows/ci.yml`. The ordinary backend/frontend/security evidence in run `51068147342` is historical for the PR #4 baseline; PR #6 run `51107790603` is the latest merged-baseline CI evidence.

```powershell
uv lock --check
uv sync --locked
uv run ruff check backend tests
uv run ruff format --check backend tests
uv run mypy backend
uv run alembic upgrade head
uv run alembic check
uv run pytest -q --junitxml=artifacts/test-reports/backend/junit.xml --cov=backend/app --cov-report=xml:artifacts/test-reports/backend/coverage.xml
uv run python scripts/check_backend_junit_skips.py artifacts/test-reports/backend/junit.xml
npm ci --prefix apps/web
npm audit --prefix apps/web
npm run test --prefix apps/web -- --reporter=default --reporter=junit --outputFile=artifacts/test-reports/frontend/node-${{ matrix.node-version }}/junit.xml
npm run build --prefix apps/web
npm run check:api --prefix apps/web
osv-scanner scan source --lockfile=uv.lock --all-packages --format=json --output-file=artifacts/security/osv-results.json
```

The backend JUnit/coverage, per-Node frontend JUnit, and Python security outputs are uploaded as artifacts even when the corresponding tests or scan fail. The default checker call enforces approved skip accountability for the ordinary backend suite; the dedicated job separately runs the six selected tests and invokes `scripts/check_backend_junit_skips.py --require-all-passed` against `artifacts/test-reports/validation-runtime/junit.xml`. Its strict gate passed in run `51107790603`; this is CI execution evidence, not proof of deployed infrastructure boundaries. The workflow's OSV job verifies scanner release checksums and fails closed on download, verification, scan, or advisory-service errors.

The dedicated job's selected pytest command was:

```bash
uv run pytest -q \
  tests/integration/test_validation_compose_broker_integration.py::test_live_compose_broker_accepts_authenticated_fixed_profile \
  tests/integration/test_validation_runtime_integration.py::test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles \
  tests/integration/test_validation_runtime_integration.py::test_real_docker_runtime_validates_generated_react_project_profiles \
  tests/integration/test_validation_runtime_integration.py::test_real_docker_runtime_isolates_concurrent_workspaces \
  tests/integration/test_validation_runtime_integration.py::test_real_runtime_through_authenticated_broker_api \
  tests/integration/test_validation_runtime_integration.py::test_standalone_html_upload_reconstruct_validate_and_download_package \
  --junitxml=artifacts/test-reports/validation-runtime/junit.xml
uv run python scripts/check_backend_junit_skips.py --require-all-passed \
  artifacts/test-reports/validation-runtime/junit.xml
```

### Targeted M12 commands for isolated follow-up

Run only with the required disposable database/Docker image and dedicated broker configured:

```powershell
uv run pytest -q tests/integration/test_reconstruction_workflow_integration.py
uv run pytest -q tests/unit/test_reconstruction_benchmark.py tests/unit/test_modernization_benchmark.py
uv run pytest -q tests/integration/test_validation_runtime_integration.py
$env:FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER = '<dedicated-test-broker-container>'
uv run pytest -q tests/integration/test_validation_compose_broker_integration.py
```

The benchmark command reruns synthetic development assertions; it does **not** adjudicate the held-out case. No existing command performs authenticated browser E2E or formal penetration/container-escape certification. M11's documented isolated deployment and backup commands are in `docs/M11_PRODUCTION_READINESS.md` §§1, 7, and 15; use a unique Compose project and disposable data, and restore only to a new `forgestruct_restore_` target.

## Final acceptance statement

At current baseline `25b11caac55780902a890537d0be61353f676970`, GitHub Actions run [51107790603](https://github.com/arifxlab/forgestruct/actions/runs/51107790603) passed all five jobs: backend, both frontend Node matrix jobs, Python dependency security, and dedicated Docker/broker acceptance. The ordinary backend suite retains its approved skip-accountability gate; separately, the dedicated runtime JUnit and strict checker report **6 passed, 0 skipped, 0 failed, 0 errors** for the six Docker/broker test IDs. All five run artifacts were unexpired at verification. The populated synthetic M11→M12 regression passed CI with the documented scope and the separate manual rehearsal was qualified PASS; the point-in-time OSV scan was clean for 78 locked packages. Authenticated browser E2E and held-out benchmark adjudication remain BLOCKED; the executor security assessment remains PARTIAL. The overall M0–M12 verdict remains **PARTIAL**: **7 PASS, 6 PARTIAL, 0 NOT VERIFIED milestones**. The hosted-runner result does **not** establish remote worker-to-broker TLS, production VM/network isolation, container-escape resistance, production certification, complete operational readiness, or reconstruction behavior equivalence.