# ForgeStruct M0–M12 Acceptance Matrix

## Audit baseline and scope

- **Repository:** `arifxlab/forgestruct`
- **Application runtime baseline:** `main` at PR #37 merge commit `3356557b9ded82a36ea8381654aa44c2e4260291`; PR #41 adds browser acceptance coverage and CI gating without changing runtime authorization code.
- **Documentation baseline:** PR #38 reconciled M0–M12 evidence after PR #37; PR #41 added viewer-role, revocation, and TXT purge browser assertions.
- **Baseline verification:** PR #42 post-merge run `51843107365` passed all seven jobs on the PR #41 acceptance-test baseline. PR #41 run `51837245697` passed viewer read/write, membership removal, TXT purge, and post-revocation 404 checks; PR #33 run `51809299275` passed CSV Linux sandbox and PostgreSQL-backed processing.
- **Audit workspace:** `C:\Projects\forgestruct-m0-m12-pr43-evidence-20261225`, branch `junie/m0-m12-pr43-evidence-20261225`, created from verified PR #42 `origin/main`. This increment records the post-merge CI result without changing application code.
- **PR #18 matrix refresh:** reconciled M0–M12 evidence against the PR #17 code baseline; no application code was changed.
- **Scope:** reconcile M0–M12 acceptance evidence, including implementation, automated CI execution, supplemental manual/operational records, known limitations, and follow-up verification.
- **Current worktree:** `junie/m0-m12-pr43-evidence-20261225`, based on PR #42 main. PR #42 main run `51843107365` passed all seven checks; no production services or credentials were used.
- **Verification scope:** PR #42 run `51843107365` reran integrated CI on unchanged application runtime. PR #41's browser checks and the PR #38 same-host setup rehearsal remain supporting evidence; independent-machine and production behavior remain unverified.

This matrix distinguishes implementation/configuration presence, automated CI evidence, manual or operational acceptance evidence, and production certification. A green CI job proves only the checks it actually ran; skips are not passes, and no CI or supplemental evidence here certifies production deployment or security boundaries.

## Verdict definitions and summary

- **PASS:** meaningful automated or execution evidence supports the milestone's tested, stated scope. PASS is not a claim that every optional, operational, production, or deferred criterion is verified.
- **PARTIAL:** meaningful evidence exists, but one or more material acceptance criteria, operations, integrations, or documented requirements remain unverified or incomplete.
- **BLOCKED:** verification could not safely or practically proceed. BLOCKED is not an implementation failure and is not evidence that the criterion passed or failed.
- **NOT VERIFIED:** no adequate execution evidence is available for the criterion. A test file or implementation by itself is not execution evidence.

Milestone verdicts (13 total): **PASS 7 · PARTIAL 6 · NOT VERIFIED 0**. Criterion-level **BLOCKED** and **NOT VERIFIED** entries remain open even where a containing milestone has another status; neither status implies an implementation failure. A passing criterion does not make its containing milestone PASS. PRs #2–#42 add report retention, recurring lockfile scanning, populated-migration regression, skip accountability, dedicated Docker/broker and browser acceptance, Linux parser/transformation/TXT/CSV isolation, logical storage quotas, coordinated backup/restore, backup-set retention, S3-compatible transport, cross-workspace browser denial, worker-process restart recovery, expanded resource/role/lifecycle browser checks, and clean-worktree documentation evidence. They do not close unrelated acceptance criteria or justify changing the overall milestone verdicts.

| Milestone | Intended capability | Verdict | Principal remaining caveat |
|---|---|---|---|
| M0 | Engineering foundation and reproducible development | PARTIAL | Fresh-machine setup is not independently demonstrated. |
| M1 | Backend foundation, persistence, health, and migrations | PASS | Does not certify public production deployment. |
| M2 | Project/workspace file lifecycle, registration, storage, authorization, deletion | PARTIAL | PR #41 verifies viewer reads, viewer write denial, owner TXT purge, and post-revocation outsider denial across selected file/registration/content/TXT extraction resources. Scheduled cleanup, physical storage limits, broader lifecycle/resource coverage, and production acceptance remain open. |
| M3 | Content-based file-format detection | PASS | Detection is not the same as extraction support. |
| M4 | PDF extraction and persisted lifecycle | PASS | OCR, scanned-page recognition, image extraction, and embeddings are deferred. |
| M5 | Structured extraction for supported document formats | PASS | CSV child-process and Linux sandbox enforcement passed PR #33 CI; advanced formats and OCR remain unsupported. |
| M6 | Eight registered file transformations | PASS | The browser journey does not exercise all eight transformation pairs; exact-baseline all-pairs browser coverage is not demonstrated. |
| M7 | Durable asynchronous processing, leases, retries, recovery, cancellation | PARTIAL | PR #42 main CI reran PostgreSQL process-kill/restart recovery; operational supervision, alerting, and time-series export remain unverified. |
| M8 | Optional provider-independent AI analysis | PASS | Live provider/account behavior and an authenticated browser AI workflow are not demonstrated. |
| M9 | Authenticated project-scoped lexical search | PASS | No production-corpus load/latency benchmark or authenticated browser search journey. |
| M10 | Security, reliability, bounds, and scale | PARTIAL | PDF/Office/TXT/CSV/transformation isolation and logical quotas have CI evidence; production enforcement, formal security review, physical capacity, and load testing remain open. |
| M11 | Self-hosted deployment and operator readiness | PARTIAL | Coordinated restore, retention CLI, and S3-compatible emulator transport have CI evidence; public HTTPS, production S3/KMS/lifecycle, off-host operational retention, and production restore remain unverified. |
| M12 | Reconstruction workflow and bounded modernization analysis | PARTIAL | Six Docker/broker tests and an authenticated browser journey with viewer controls, TXT purge, and post-revocation denials across file-processing resources passed in ephemeral-runner CI; deployed VM/TLS boundaries, full cross-account browser coverage, held-out adjudication, and behavior equivalence remain open. |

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

### Prior merged-baseline CI (PR #6)

GitHub Actions run [51107790603](https://github.com/arifxlab/forgestruct/actions/runs/51107790603) ran on merge commit `25b11caac55780902a890537d0be61353f676970` and succeeded. This is historical evidence for the pre-PR #8 baseline. All five jobs passed: backend, frontend Node `22.12.0`, frontend Node `24.x`, Python dependency security, and **Dedicated Docker/broker acceptance**.

- **Dedicated execution environment:** the `validation-runtime-acceptance` job ran on an ephemeral GitHub-hosted Ubuntu `24.04` runner using its local Docker Unix socket (Docker Engine `28.0.4`, cgroup v2). The job built the executor image (`sha256:6f1635a71a6c4487924b42ad5421eb237f91f200e2c5b3a6c78d7c65a0f6716d`), started the broker for this run, and used a disposable PostgreSQL service bound to loopback. The retained `environment.txt` records a synthetic token directory owned by `10001:10001` with mode `0700` and token file owned by `10001:10001` with mode `0400`; it contains no token value.
- **Six Docker/broker tests — PASS in this job:** the retained `validation-runtime-acceptance` JUnit report contains exactly **6 tests, 0 skipped, 0 failures, 0 errors**. It records `test_live_compose_broker_accepts_authenticated_fixed_profile`; `test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles`; `test_real_docker_runtime_validates_generated_react_project_profiles`; `test_real_docker_runtime_isolates_concurrent_workspaces`; `test_real_runtime_through_authenticated_broker_api`; and `test_standalone_html_upload_reconstruct_validate_and_download_package`. The workflow invokes the strict JUnit checker with `--require-all-passed`, so a missing, skipped, failed, or unapproved outcome fails the job. The broad backend suite retains its separate skip-accountability behavior; those outcomes are not what this dedicated JUnit report measures.
- **Artifacts:** `validation-runtime-acceptance`, `backend-test-reports`, `frontend-test-reports-node-22.12.0`, `frontend-test-reports-node-24.x`, and `python-dependency-security` were available and unexpired at verification; GitHub listed expiry `2027-03-22T16:19:52Z`.
- **Scope limitation:** this is executed Docker/broker integration evidence on a disposable hosted runner, not proof of the selected production Dedicated VM architecture. The tests include broker-local or in-process API paths; they do not establish remote worker-to-broker TLS, production network/firewall enforcement, a deployed VM boundary, container-escape resistance, or production certification. The six test IDs are no longer outstanding as unexecuted CI acceptance, but these separate operational/security criteria remain open.

### Prior merged-baseline CI (PR #8)

GitHub Actions run [51131907952](https://github.com/arifxlab/forgestruct/actions/runs/51131907952) ran on merge commit `c86a49d5d3f240c60014433f7b97cbfd768853ee` and succeeded. All six jobs passed: backend, frontend Node `22.12.0`, frontend Node `24.x`, Python dependency security, Dedicated Docker/broker acceptance, and Authenticated browser E2E.

- **Docker/broker acceptance:** the retained `validation-runtime-acceptance` JUnit report records all six named tests from the PR #6 section: **6 passed, 0 skipped, 0 failures, 0 errors**. The dedicated job uses an ephemeral GitHub-hosted Linux runner and its local Docker daemon; this is CI execution evidence, not proof of the production VM, remote TLS, public network controls, or container-escape resistance.
- **Authenticated browser E2E:** the `authenticated-browser-e2e` artifact records Playwright `1.66.0` on Ubuntu `24.04`, Node `22.12.0`, and a run-scoped Compose environment with synthetic PostgreSQL/account data. Its JUnit contains exactly one test: **1 passed, 0 skipped, 0 failures, 0 errors**. The single real-browser journey establishes login/session, workspace/project navigation, file upload and registration, reconstruction status/report access, generated revision ZIP download, logout, and denial after logout (API `401` and protected-page redirect). The CI account is the synthetic `browser-e2e@example.test`; the environment report records secret ownership/modes without secret values.
- **Browser scope limits:** this is one single-owner journey, not a multi-user authorization assessment. Cross-account/object-level tenant isolation, member/viewer permissions, all eight M6 transformations, search/AI browser workflows, deletion/purge, and a complete browser lifecycle remain unverified. A generated ZIP being non-empty and downloadable proves artifact retrieval only; it does not prove output behavior equivalence or reconstruction quality.
- **Artifacts:** `backend-test-reports`, `frontend-test-reports-node-22.12.0`, `frontend-test-reports-node-24.x`, `python-dependency-security`, `validation-runtime-acceptance`, and `authenticated-browser-e2e` were all available and unexpired; GitHub listed expiry `2027-03-22T18:08:15Z`.
- **Acceptance boundary:** CI evidence closes the previously pending execution of the six Docker/broker cases and demonstrates the one authenticated browser workflow. It does not establish manual operator acceptance, cross-account isolation, deployed Dedicated VM/network controls, production HTTPS, backup/recovery, formal security certification, representative load capacity, or full M0–M12 acceptance.

### Prior merged-main CI (PR #13)

GitHub Actions run [51582953168](https://github.com/arifxlab/forgestruct/actions/runs/51582953168) ran on push to `main` at merge commit `68d3af3a3bc01e27a131a92e114db233c1e3eb62` and succeeded. All six jobs passed: backend, frontend Node `22.12.0`, frontend Node `24.x`, Python dependency security, Dedicated Docker/broker acceptance, and Authenticated browser E2E.

- **Backend and migration:** full backend checks passed, including the populated regression upgrading M11 through M12 and quota migration `b7e91f36c4ad`. The regression verifies known active-asset byte backfill, preserves unknown sizes for a deleted/unpurged object and an active orphan intent, and validates schema consistency. This is synthetic relational migration evidence, not proof of production-scale data or external object-store recovery.
- **Project storage quota:** PR #13 adds configurable logical per-project quotas for registration, XLSX/CSV transformation output, and reconstruction archive, manifest, and package objects. The runtime acceptance test verifies exact reconstruction intent sizes and rejects an additional authenticated upload when the project quota would be exceeded. The quota does not impose aggregate staging/volume limits or demonstrate production storage capacity.
- **Docker/broker and browser acceptance:** the strict dedicated job passed all six runtime cases, including the post-reconstruction quota probe; authenticated browser E2E passed its single synthetic-owner journey. These remain ephemeral CI evidence and do not certify a deployed VM/network boundary or broader browser coverage.
- **Security and capacity boundary:** the dependency scan job completed successfully. No claim is made for public HTTPS, off-host backup/restore, container-escape resistance, formal certification, or representative throughput/latency.

### Prior merged-main CI (PR #15)

GitHub Actions run [51592731674](https://github.com/arifxlab/forgestruct/actions/runs/51592731674) ran on main merge commit `07119d1870be52f07ba2f14a537b4d56f98d0808` and succeeded. All six jobs passed: backend, both frontend Node matrix jobs, Python dependency security, Dedicated Docker/broker acceptance, and Authenticated browser E2E. GitHub reported only non-blocking Node.js 20 deprecation annotations.

- **Aggregate logical storage quota:** PR #15 adds `STORAGE_TOTAL_QUOTA_BYTES` and a PostgreSQL advisory transaction lock to serialize persistent-object reservations across projects. CI exercised concurrent uploads against the total limit and a runtime rejection after reconstruction archive, manifest, and package objects were created. The global and project quotas cover database-known logical persistent bytes only; they do not enforce staging/temporary or physical-volume limits.
- **Backend and migration:** full backend checks, `alembic check`, and the populated migration regression passed. The previous PR #13 migration test still verifies the M11→M12 plus quota-size backfill; PR #15 adds no schema migration.
- **Runtime and browser:** all six strict Docker/broker runtime tests passed, including the total-quota probe; authenticated browser E2E passed its single synthetic-owner journey. These are ephemeral CI results, not production network/storage evidence or complete browser acceptance.
- **Scope boundary:** off-host coordinated backup/restore, public HTTPS, deployed VM/firewall enforcement, formal security review, held-out adjudication, and representative capacity remain unverified.

### PR #17 code-bearing main CI

GitHub Actions run [51615398012](https://github.com/arifxlab/forgestruct/actions/runs/51615398012) ran on main merge commit `41cf36bab1aca0cb0a47629414b3ba375dc59d05` and passed all seven jobs. This included backend, both frontend Node matrix jobs, Python dependency security, Dedicated Docker/broker acceptance, Authenticated browser E2E, and the coordinated database/file-storage restore drill.

- **Coordinated restore drill:** `tests/integration/test_database_backup_restore_integration.py` seeded an asset row, published storage intent, staging intent, and matching bytes in the two Compose volumes. The test created and verified a bundle, restored to a new `forgestruct_restore_*` database and separate directories, then verified the restored row, asset size/SHA-256/content, staging intent/file, and unchanged source database. JUnit evidence was retained in `coordinated-database-storage-backup-restore`; the run-scoped Compose volumes and validation token were cleaned up.
- **Scope boundary:** this proves the tested synthetic bundle/restore path only. It does not establish off-host encryption/retention, scheduled backups, external object-store recovery, public HTTPS, production cutover, or host-volume capacity. The M0–M12 milestone verdicts remain **7 PASS · 6 PARTIAL · 0 NOT VERIFIED**.

### Prior verified main CI after PR #18 documentation reconciliation

GitHub Actions run [51619736766](https://github.com/arifxlab/forgestruct/actions/runs/51619736766) ran on main merge commit `48275481` after PR #18 and passed all seven jobs. PR #18 changed the acceptance documentation only; the passing run re-executed the backend, frontend, security, Docker/broker, browser, and coordinated restore checks against the same application code baseline as PR #17.

This was the latest full main-branch CI evidence before PR #20; the backup/restore scope and its production/off-host limits are detailed under PR #17 above.

### Prior verified main CI (PR #20)

GitHub Actions run [51628923043](https://github.com/arifxlab/forgestruct/actions/runs/51628923043) ran on main commit `ab2342658cd7f02547ff0dfc5edbcefab53dfd5d` and passed all seven jobs. In addition to backend/frontend, parser/runtime, browser, and coordinated restore checks, it ran the retention tests for age ordering, minimum-keep protection, corrupt-set abort, and source-checkout refusal. The retention tool remains operator-invoked; scheduling, off-host encryption, and production restore are not established.

### Prior verified main CI (PR #22)

GitHub Actions run [51646714002](https://github.com/arifxlab/forgestruct/actions/runs/51646714002) ran on main merge commit `2f6eddfb8ef8b61c01398ed8880ba811c80cb023` and passed all seven jobs. The backend suite exercised concurrent staging reservations; the dedicated restore job passed with JUnit evidence; parser/runtime, browser, dependency-security, and backup-retention checks also passed. The 2 GiB staging cap is logical and does not limit multipart spooling, temporary files, or physical volume allocation.

### Prior verified main CI (PR #24)

GitHub Actions run [51669534443](https://github.com/arifxlab/forgestruct/actions/runs/51669534443) ran on main merge commit `a933b561f8282d163db3b67befc14544ac39faf0` and passed all seven jobs. The coordinated backup/restore job published a verified bundle to the run-scoped S3-compatible Silo emulator, downloaded it, and restored the database plus storage/staging objects into a disposable target; JUnit and artifacts were retained. This is emulator CI evidence only, not production S3, cloud IAM/KMS, object versioning/lifecycle, or off-host recovery certification.

### Prior verified main CI (PR #27)

GitHub Actions run [51683372130](https://github.com/arifxlab/forgestruct/actions/runs/51683372130) ran on main merge commit `927fca304d65858a6e9ea50a70382a963ffe74b1` and passed all seven jobs. The authenticated browser JUnit reports one passed journey including a second-owner request for the first owner's workspace and a nonexistent workspace; both returned 404. The run also passed backend/frontend checks, all six Docker/broker tests, S3-compatible restore, retention, and dependency scanning.

### Latest verified main CI (PR #42 documentation reconciliation)

GitHub Actions run [51843107365](https://github.com/arifxlab/forgestruct/actions/runs/51843107365) ran on PR #42 main merge `cde65dfba42624f5a5d370a3925ce7ad9c1eb777` and passed all seven jobs against unchanged PR #37 application runtime. The run reran viewer-role and purge browser acceptance, CSV Linux sandbox and PostgreSQL processing, backend/frontend checks, coordinated restore, staging quota, and dependency-security checks.

### Merged CI improvements and migration evidence

These records distinguish each merged change and its CI run. PR #37 remains the application-runtime baseline; PR #41 adds acceptance tests and PR #42 reconciles documentation. Each cited run remains evidence for its own commit and executed scope.

- **PR #2 — CI reports and Python dependency scan:** merged as `e0eb92a87a5b971b121846f3e562a948532e22da`; post-merge run [51035445394](https://github.com/arifxlab/forgestruct/actions/runs/51035445394) passed. It added backend JUnit/coverage artifacts, Node-version-specific frontend JUnit artifacts, and the recurring pinned OSV-Scanner lockfile job. The official v2.8.0 release checksum manifest and Linux binary are verified in the workflow. The separate recorded point-in-time audit at `2026-12-22 12:32:07.4853270 +05:00` covered all 78 locked package records (direct, transitive, development, optional, and platform-conditional entries) and reported zero applicable findings. No future or unknown-vulnerability guarantee follows from that clean result.
- **PR #3 — populated M11→M12 migration regression:** merged as `630d9d0ea9ee23d5439c5a7c19350e92e991d334`; post-merge run [51047771486](https://github.com/arifxlab/forgestruct/actions/runs/51047771486) passed, including execution of the new regression against CI's disposable PostgreSQL service. The test begins at verified M11 head `a9f11c72e6d4`, seeds synthetic M11 relational records, then upgrades through all six M12 revisions to `f0b64a179c32`. It asserts preservation and file identity/hash, report/plan lineage, expected processing-operation backfill, validated foreign keys, Alembic current/heads, and no pending Alembic operations; it drops its unique test database. The run reported **1,308 passed, 6 skipped**; those six were the Docker/broker checks, not migration skips. This is repeatable synthetic CI evidence, not production-scale data or physical-file recovery evidence.
- **PR #4 — CI skip accountability:** merged as `5aff1913ad198880930626520e7d09c6fcc00f79`; post-merge run [51068147342](https://github.com/arifxlab/forgestruct/actions/runs/51068147342) passed all four jobs. The JUnit checker requires the six known test outcomes and approved skip reasons and fails on unexpected/missing skips; that run's report confirms six infrastructure skips and zero unapproved skips. This historical result was superseded for test execution by the PR #6 dedicated acceptance job below.
- **PR #5 — initial acceptance-matrix reconciliation:** merged as `8be9cd83051bd201f9dfaa4183471e2f4a422f9b`; it published the documentation-only matrix record and retained the overall PARTIAL verdict. It is documentation provenance, not a new test execution or operational acceptance result.
- **PR #6 — dedicated Docker/broker acceptance:** merged as `25b11caac55780902a890537d0be61353f676970`; post-merge run [51107790603](https://github.com/arifxlab/forgestruct/actions/runs/51107790603) passed all five jobs. Its dedicated ephemeral-runner job executed the six test IDs listed above, and the retained JUnit records **6 passed, 0 skipped, 0 failed, 0 errors** under the strict acceptance gate. The five evidence artifacts were unexpired at verification. This closes the six tests' pending execution gap in CI only; it does not prove remote TLS, production VM/network isolation, or security certification.
- **PR #7 — matrix reconciliation after PR #6:** merged as `09b3d5cc62a413845d99905fdbd069432e61416b`; it incorporated PR #6's bounded Docker/broker CI evidence while retaining PARTIAL milestone verdicts and production-boundary limitations. This is documentation evidence, not a distinct runtime execution.
- **PR #8 — authenticated browser E2E:** merged as `c86a49d5d3f240c60014433f7b97cbfd768853ee`; post-merge run [51131907952](https://github.com/arifxlab/forgestruct/actions/runs/51131907952) passed all six jobs, including the browser and Docker/broker jobs. Browser JUnit records one passed authenticated journey and runtime JUnit records six passed tests, with no skips or failures. The narrow user journey and its limitations are detailed above; neither result establishes cross-account tenant isolation, behavior equivalence, or production certification.
- **PR #9 — matrix reconciliation after PR #8:** merged as `7c1dd716bb421d9618f682a3f0a9bfa70147da01`; it reconciled acceptance evidence without changing milestone verdicts.
- **PR #10 — Linux PDF parser isolation:** merged as `ae6449af3b9fd7981e075c44c79b47dcd2da23c3`; Linux parser enforcement evidence is detailed in `docs/M10_SECURITY_RELIABILITY_SCALE.md`.
- **PR #11 — DOCX/XLSX parser isolation:** merged as `82713fc299fb1903f541f018eee047ead07c5ff2`; Linux adversarial enforcement evidence is detailed in `docs/M10_SECURITY_RELIABILITY_SCALE.md`.
- **PR #12 — deterministic transformation-process isolation:** merged as `af913e88358bd6b13f41efe46965889a8677ded8`; the Linux sandbox CI evidence and scope limits are detailed in `docs/M10_SECURITY_RELIABILITY_SCALE.md`.
- **PR #13 — project storage quotas:** merged as `68d3af3a3bc01e27a131a92e114db233c1e3eb62`; post-merge run [51582953168](https://github.com/arifxlab/forgestruct/actions/runs/51582953168) passed all six jobs, including the populated quota migration regression, reconstruction storage accounting, dedicated runtime quota probe, browser E2E, and dependency-security job. The documented logical project quota does not establish aggregate-volume or production enforcement.
- **PR #14 — M0–M12 acceptance evidence reconciliation:** merged as `27b77408e77fe88820376d067febfc2ce678bec8`; it refreshed the M0–M12 matrix and M10 evidence for the PR #13 baseline without changing milestone verdicts or adding application code.
- **PR #15 — aggregate logical storage quota:** merged as `07119d1870be52f07ba2f14a537b4d56f98d0808`; post-merge run [51592731674](https://github.com/arifxlab/forgestruct/actions/runs/51592731674) passed all six jobs, including concurrent total-quota admission, the reconstruction aggregate-quota runtime probe, migration/backend checks, and browser E2E. It does not impose staging/temporary or physical-volume limits.
- **PR #16 — matrix refresh after aggregate quota:** merged as `2041c01cbf2d02a62989cd7ab1e507e270757779`; it reconciled acceptance documentation to the PR #15 main baseline without changing milestone verdicts.
- **PR #17 — coordinated database and file-storage backup/restore:** merged as `41cf36bab1aca0cb0a47629414b3ba375dc59d05`; post-merge run [51615398012](https://github.com/arifxlab/forgestruct/actions/runs/51615398012) passed all seven jobs, including the dedicated restore drill and its uploaded JUnit artifact.
- **PR #18 — acceptance matrix refresh after coordinated restore:** merged as `48275481`; it updated this matrix and M10 evidence without changing application code or milestone verdicts. Main run [51619736766](https://github.com/arifxlab/forgestruct/actions/runs/51619736766) passed all seven jobs.
- **PR #19 — README/Roadmap status reconciliation:** merged as `88fe609d4f0cc9ed95a0c532ce6b85cfe79cfffd`; it aligned project status with the acceptance matrix and explicitly kept M13 out of scope.
- **PR #20 — verified backup-set retention:** merged as `ab2342658cd7f02547ff0dfc5edbcefab53dfd5d`; run `51628923043` passed dry-run, minimum-keep, corrupt-set-abort, and source-checkout-refusal tests.
- **PR #21 — M0–M12 final documentation refresh:** merged as `afad44a91d6ad0102de80e2929d83eff243371f4`; it retained the 7 PASS / 6 PARTIAL verdicts and excluded M13 pending acceptance.
- **PR #22 — aggregate staging reservation quota:** merged as `2f6eddfb8ef8b61c01398ed8880ba811c80cb023`; main run `51646714002` passed concurrent staging reservations and all seven CI jobs.
- **PR #23 — staging-quota acceptance evidence reconciliation:** merged as `367dad840c49d9b5740effa08854e37185a2b703`; it refreshed the M0/M10 evidence while retaining PARTIAL verdicts and the distinction between logical caps and physical capacity.
- **PR #24 — S3-compatible backup-set transport:** merged as `a933b561f8282d163db3b67befc14544ac39faf0`; main run `51669534443` passed the S3-compatible Silo publish/download/restore drill and all seven CI jobs. This is emulator evidence, not proof of production bucket policy, KMS encryption, object lifecycle, or off-host recovery.
- **PR #25 — README/Roadmap status reconciliation:** merged as `873289a`; it aligned project status with the M0–M12 matrix. Main run `51674030804` passed all seven jobs against the PR #24 code baseline.
- **PR #26 — M0–M12 evidence refresh:** merged as `db3c15718d907102856073a10473edeb2f8368b8`; it reconciled acceptance evidence without application-code changes or verdict upgrades.
- **PR #27 — authenticated cross-workspace browser denial:** merged as `927fca304d65858a6e9ea50a70382a963ffe74b1`; main run `51683372130` passed all seven jobs and the second-owner workspace 404 probe.
- **PR #28 — matrix and Operations documentation refresh:** merged as `8197703`; it retained the 7 PASS / 6 PARTIAL verdicts and main run `51687424949` passed all seven jobs against unchanged PR #27 application code.
- **PR #29 — Operations and acceptance documentation reconciliation:** merged as `2b62507`; it retained the 7 PASS / 6 PARTIAL verdicts, and main run `51792515952` passed all seven jobs against unchanged PR #27 application code.
- **PR #30 — M7 worker recovery after process termination:** merged as `ede0f38e635b160e072d4e6b10c017c0a5615f5b`; main run `51794649239` passed all seven jobs, including the PostgreSQL process-kill/lease-expiry/restart integration test.
- **PR #31 — TXT parser-process isolation and M10 documentation reconciliation:** merged as `054e9bade5cb29c4951103e31452bb2b9d964af1`; main run `51802255526` passed all seven jobs, including the TXT Linux sandbox probes and worker recovery suite.
- **PR #33 — CSV parser-process isolation:** merged as `b2ceaedc7bff3487f9b25e5730f61e2dad90dbbd`; main run `51809299275` passed all seven jobs, including CSV Linux sandbox probes, PostgreSQL-backed CSV processing, and worker recovery.
- **PR #35 — resource-level cross-owner browser denial:** merged as `dde3658e7fd6f960ff705d6579646aba871bf217`; main run `51814626505` passed all seven jobs, including the expanded authenticated browser journey.
- **PR #37 — viewer authorization and revocation browser checks:** merged as `3356557b9ded82a36ea8381654aa44c2e4260291`; main run `51820786784` passed all seven jobs, including viewer read/write and post-removal outsider-denial checks.
- **PR #41 — viewer-role, revocation, and TXT purge browser acceptance:** merged as `62e5386b70bc9f5c46e9dab670f535cb175eff0b`; main run `51837245697` passed all seven jobs, including viewer read/write, post-revocation 404, and file-purge checks.

### Historical evidence (not a rerun at the current baseline)

- The prior acceptance-matrix audit covered baseline `3182714565cf7a0eef2293b72edaea070d9e5526` and GitHub Actions run [50919819150](https://github.com/arifxlab/forgestruct/actions/runs/50919819150). Its successful job conclusions remain evidence for that historical commit only; its statements that JUnit reports, current test counts, and recurring Python advisory scanning were unavailable are superseded by PR #2 and the current run above.
- `docs/M11_PRODUCTION_READINESS.md` §15 records an earlier disposable Compose exercise: production-mode API/workers/PostgreSQL/Redis/Nginx health, upload/transform, container recreation, custom-format database backup verification and restore to a new `forgestruct_restore_` target, migration chain and `alembic check`, backend **1,032 passed, 15 skipped**, frontend **115 passed**, and build/static/OpenAPI checks. The report says public HTTPS was not verified. These are documented historical results; they are not results from run `51068147342` or a rerun at this baseline.
- `docs/M6_TRANSFORMATION_ENGINE_CLOSEOUT.md` records an earlier Edge/browser journey. It is historical evidence from an older revision, not an exact-baseline authenticated browser acceptance run. The available evidence does not establish its exact baseline SHA.
- Other milestone closeout documents are useful design and historical test records, but are not substituted for current-baseline execution records.

### Supplemental evidence from prior Junie records (separate from exact-baseline CI)

These are separately reported point-in-time results and attempts. They are not represented as the current CI run or as production certification:

- **M11→M12 populated migration rehearsal — PASS for the exercised synthetic relational dataset, with qualifications.** Exact database, count, identity, lineage, and verification details are recorded under M12 below. The source was the prior Junie rehearsal report in conversation history; no separate artifact path was recorded.
- **Earlier local live Docker broker attempt — BLOCKED.** The shared Docker daemon had unrelated active workloads, so that attempt was unsafe; zero tests ran and no containers or resources were changed. This is not an implementation failure. The later PR #6 dedicated hosted-runner job successfully executed the six specified Docker/broker tests; the historical block remains true for the local attempt and does not imply the CI tests are still unexecuted.
- **Earlier authenticated browser E2E attempt — BLOCKED, later superseded for one journey by PR #8.** At the time, no isolated test stack or browser E2E framework was available and the available Docker context was shared; zero journeys completed. This historical blocker is not evidence of failed application behavior and does not contradict the later hosted-runner result.
- **Held-out reconstruction benchmark — BLOCKED.** Independent provenance, adjudication, and evaluation evidence are missing; no sample was selected or evaluated.
- **Validation executor security assessment — PARTIAL.** A read-only source/configuration review identified risks summarized under M12 below. That assessment did not perform a penetration test or live enforcement test; PR #6 and PR #8 provide bounded disposable-runner execution evidence but no production-boundary validation or container-escape certification.

## Milestone acceptance matrix

### M0 — Engineering Foundation — PARTIAL

- **Acceptance intent:** reproducible project setup, dependency locks, configuration, engineering documentation/tooling, and CI.
- **Implementation/configuration:** `pyproject.toml`, `uv.lock`, `apps/web/package-lock.json`, `.env.example`, `infrastructure/docker/`, and `.github/workflows/ci.yml`.
- **Test/evidence type:** CI setup, locked dependency installation, lint/format/type checks, migrations, backend tests, frontend tests/build, and API parity; no separate M0 product test suite.
- **Execution evidence:** PR #41 main run `51837245697` passed all seven jobs, including backend/frontend checks, parser/runtime acceptance, viewer-role and purge browser acceptance, coordinated restore, staging quota, and S3-compatible emulator verification. JUnit evidence and the distinction between broad-suite skips and targeted acceptance passes are detailed above.
- **Fresh-worktree setup rehearsal:** in a new PR #38-based Windows worktree without `.venv` or `node_modules`, `uv sync --locked --group dev` installed 76 packages and `npm ci` installed 198 packages with 0 advisories. Ruff, mypy, the full backend unit suite (**1,001 passed, 25 skipped**), frontend tests (**151 passed**), production build, and OpenAPI parity (**63 paths, 77 operations, 104 schemas, 241 references**) passed locally. The `esbuild` install-script approval warning was non-fatal and the frontend build succeeded.
- **Not covered / remaining:** this was a new worktree on the same Windows host, not an independently provisioned machine. The local shared Docker daemon was not used, so a clean-machine/operator Compose startup and service health rehearsal remains open. **Verdict rationale:** PARTIAL pending independent setup and runtime verification.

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
- **Not covered / remaining:** `test_authentication_roles_and_cross_tenant_resource_isolation` verifies backend API denial and same-404 behavior across separate workspaces/projects, file content, extraction, operations, AI resources, and viewer/member roles. PR #27 added a workspace-list denial; PR #35 added second-owner resource 404s; PR #41 adds viewer read/write checks, membership removal, TXT purge, and post-revocation 404s. Broader role-specific browser workflows, other resource families, scheduled cleanup, automated reconciliation, repair, alternate storage, physical-volume caps, controlled interruption beyond the processing-worker case, and other deletion/purge failure cases remain open. PRs #13, #15, and #22 add logical quota limits but do not close the full lifecycle. `docs/REQUIREMENTS.md` retains the corresponding partial requirements. **Verdict rationale:** PARTIAL.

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
- **Not covered / remaining:** TXT encoding support is limited; OCR and other spreadsheet formats are deferred. PR #33 verified CSV child-process isolation and its Linux sandbox; PR #31 verified TXT sandbox enforcement. PR #8/#13 browser journeys do not cover format-specific extraction acceptance.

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
- **Not covered / remaining:** PR #8/#22 browser journeys do not exercise all eight transformation pairs; no all-pairs browser run is evidenced. The Edge journey in `docs/M6_TRANSFORMATION_ENGINE_CLOSEOUT.md` is older historical evidence. HTML as a source and chaining are out of scope. Registered deterministic transformations now run in a Linux child-process sandbox under M10, but production isolation and container-escape resistance are not certified.

### M7 — Asynchronous Processing Infrastructure — PARTIAL

- **Acceptance intent:** durable operation state, claims, leases/renewal, retries, recovery, cancellation, fencing, concurrency, worker health, and operator visibility.
- **Implementation:** PostgreSQL-backed registration/processing operations and workers, claim/completion/failure services, write intents and purge worker, and worker-process registry. Relevant migrations: `6448b1dfa444`, `ab18cd27ef90`, and `7a34d9c2e501`.
- **Automated tests:** unit operation/lease/executor tests; PostgreSQL integration `tests/integration/test_processing_operation_admission_integration.py`, `test_processing_operation_claim_integration.py`, `test_processing_operation_completion_integration.py`, `test_processing_operation_failure_integration.py`, `test_processing_operation_lease_integration.py`, `test_processing_operation_worker_concurrency_integration.py`, `test_processing_operation_worker_failure_integration.py::test_worker_process_restart_reclaims_expired_lease`, `test_processing_worker_registry_integration.py`, and operator API tests.
- **Test types/evidence:** PR #41 main run `51837245697` passed the full backend suite, including the subprocess case that kills a worker after claim, waits for database lease expiry, and verifies a second process reclaims the operation and persists one PDF extraction.
- **Not covered / remaining:** production process supervision, alerting, and time-series export are deferred; production watchdog behavior remains unverified. **Verdict rationale:** durable core is evidenced; operational recovery remains partial.

### M8 — AI Intelligence Integration — PASS

- **Acceptance intent:** optional provider-independent structured analysis while deterministic file operations remain useful with AI disabled.
- **Implementation:** `backend/app/ai/` provider contracts/registry, mock and Gemini adapters, analysis APIs/models, bounded evidence/redaction, project-scoped quotas, and React AI panel; migration `c8d41e7f2a90`.
- **Automated tests:** `tests/unit/test_ai_provider.py` covers disabled/missing-key diagnostics and mocked Gemini response handling; `tests/integration/test_ai_analysis_integration.py` covers durable worker/persistence, authorization, redaction, and failure paths; frontend `ai-analysis-panel.test.tsx`.
- **Test types/evidence:** unit, PostgreSQL/worker integration, frontend Vitest; latest merged-baseline CI passed.
- **Not covered / remaining:** no live Gemini request or provider/account quota/data-handling verification. Per-project limits are not global cross-worker token/cost accounting. PR #8 does not exercise an authenticated browser AI workflow.

### M9 — Search and Retrieval — PASS

- **Acceptance intent:** authenticated, project-scoped lexical search over persisted PDF, DOCX, XLSX, CSV, and TXT extraction rows, with source references and bounded paging.
- **Implementation:** `backend/app/services/project_search.py`, search API/schemas, project search frontend, and PostgreSQL expression GIN indexes; migration `a9f11c72e6d4`.
- **Automated tests:** `tests/integration/test_project_search_service_integration.py` and `tests/integration/test_project_search_api_integration.py`, plus deletion/authorization/search unit tests. Coverage includes supported source formats, filename matching, phrases, deleted/failed exclusion, paging, authorization, and index eligibility.
- **Test types/evidence:** unit, PostgreSQL/API integration, frontend tests; latest merged-baseline backend/frontend CI and API parity passed.
- **Not covered / remaining:** lexical search only; PR #8 does not exercise browser search, and no production corpus/load/latency benchmark is available. These are limitations rather than evidence of a defect in the tested lexical scope.

### M10 — Security, Reliability and Scale — PARTIAL

- **Acceptance intent:** enforce request/upload/parser bounds, authorization, safe errors/logging, database-backed lifecycle reliability, and bounded operational metrics.
- **Implementation:** `RequestBodyLimitMiddleware`, authentication/role checks, API error/logging controls, Linux PDF/Office/TXT/CSV parser and transformation process isolation, project and aggregate logical persistent-storage quotas, parser/query bounds, health and metrics. PR #33 verified CSV Linux enforcement. Migration `b7e91f36c4ad` records persistent-object byte sizes.
- **Automated tests/evidence:** existing request/config/auth/health, PDF/Office/transformation adversarial, quota, restore, and retention checks have CI evidence. TXT/CSV child-process behavior passes Windows unit tests; CSV Linux sandbox and PostgreSQL-backed processing, TXT Linux probes, M7 restart recovery, and expanded viewer/purge browser checks passed PR #41 main CI run `51837245697`. The earlier local CSV database attempt was blocked before test bodies because PostgreSQL refused the connection (`WinError 1225`); PR #33 CI supplies execution evidence. Production enforcement remains unverified. Frontend `npm audit` passed on Node `22.12.0` and `24.x`; recurring Python lockfile scanning uses checksum-verified OSV-Scanner `v2.8.0`. CI remains distinct from production certification or future-vulnerability guarantees.
- **Not covered / remaining:** no formal penetration test or container-escape certification; logical quotas do not bound staging or physical host volume usage; malware scanning, global API rate limiting, and representative load/capacity benchmarking remain absent. **Verdict rationale:** PARTIAL.

### M11 — Production Readiness and Release — PARTIAL

- **Acceptance intent:** self-hosted Compose deployment, private service networking, health checks, non-root/read-only containers, migrations, backup/restore, storage reconciliation, and operator runbooks.
- **Implementation:** `infrastructure/docker/` Dockerfiles, Compose and Nginx configurations; `scripts/database_backup.py`; `scripts/storage_write_intent_inventory.py`; `docs/M11_PRODUCTION_READINESS.md`.
- **Tests/evidence:** `tests/unit/test_database_backup.py` covers overwrite/path safeguards and dry-run/minimum-keep retention. `tests/integration/test_database_backup_restore_integration.py` passed in PR #17 run `51615398012`, PR #22 run `51646714002`, and PR #24 main run `51669534443`, verifying restore into a disposable database/filesystem and the S3-compatible publish/download path. PR #20/#22 retention and staging-admission tests passed; run-scoped Compose volumes, MinIO, and token paths were cleaned.
- **Not covered / remaining:** the CI restore proves only the synthetic bundle and disposable restore path. Public DNS/TLS/firewall reachability, off-host encryption/retention, periodic schedules, repeated production restore/cutover, HA/release automation, and production performance certification remain unverified. **Verdict rationale:** deployment foundation and a coordinated restore drill are evidenced; production readiness remains environment- and operator-dependent.

### M12 — Reconstruction and Modernization — PARTIAL

- **Acceptance intent:** evidence-based analysis and planning; isolated validation; separate faithful-generation artifacts; validation-gated packaging and purge; bounded modernization analysis with explicit limitations.
- **Implementation:** APIs `backend/app/api/reconstruction.py` and `backend/app/api/modernization.py`; services for source/behavior analysis, planning, validation, generation, packaging, purge, and modernization; frontend under `apps/web/src/features/reconstruction/`.
- **Relevant migrations:** M11 reconstruction base `a82d10f44c6e` (down revision `a9f11c72e6d4`), then `c7f5a1d9e204`, `f4a2d8e617bc`, `d7b1c9a4f263`, `e9c2a3715f04`, and `f0b64a179c32`. The post-M12 project-quota extension is `b7e91f36c4ad`.
- **Automated tests:** database-backed `tests/integration/test_reconstruction_workflow_integration.py` covers workflow/API/purge paths. Unit tests include `tests/unit/test_reconstruction_migration.py`, `test_reconstruction_source_analysis.py`, `test_reconstruction_behavior_analysis.py`, `test_reconstruction_planning.py`, `test_reconstruction_generation.py`, `test_reconstruction_validation.py`, `test_modernization_analysis.py`, and `test_modernization_benchmark.py`. The populated regression is `tests/integration/test_m11_m12_migration_regression.py` and runs in the backend CI suite.
- **Populated migration regression — CI evidence:** PR #3 post-merge run `51047771486` passed the original M11→M12 regression; PR #13 main run `51582953168` passed the extended regression through quota revision `b7e91f36c4ad`. PR #22 main run `51646714002` passed backend/migration checks; PRs #15/#20/#22 add no further schema migration. The regression creates a unique disposable PostgreSQL database, upgrades to M11 head `a9f11c72e6d4`, seeds synthetic records, and advances through all six M12 revisions and the quota extension. Assertions cover preserved file identity/hash and report/plan lineage, expected `reconstruction_analysis` backfill, a known 4,096-byte active object, unknown-size tombstone/orphan intents, 86 validated foreign keys, rejected invalid foreign key, Alembic current/heads, and `alembic check`; the database is dropped in `finally`. This is synthetic relational CI evidence, not production-scale data or external physical-object recovery proof.
- **Supplemental M11→M12 rehearsal — PASS only for the exercised synthetic relational dataset, with qualifications:** The prior Junie rehearsal report (no separate artifact path recorded; not rerun for this matrix update) used disposable PostgreSQL database `forgestruct_m11_m12_rehearsal`, role `forgestruct_rehearsal`, PostgreSQL server ID `7722016630415863842`, at `127.0.0.1:25432`. Preserved relational counts were: users 2, workspaces 1, memberships 2, projects 1, batches 1, registrations 1, assets 1, storage intents 1, and processing operations 1 before / 2 after the expected `reconstruction_analysis` backfill. The recorded file identity was file ID `66666666-6666-4666-8666-666666666601`, SHA-256 `2b3a5e3b9937221ecb4a7f356a20dc9929432205dabe40273cb555e5d31f8dab`. Report revision 1 had SHA-256 `773817ff0c51d0ba30588cfea042916a3ba2e502eef991310ba8642c6c90d2d3`; plan revision 1 had SHA-256 `7b2048d284910cbad8e5676596c9fb7bf707cdc0ebb20f636dbf859ee4d039e6` and referenced report revision 1 with the matching report hash.

  The separately reported rehearsal chain was `a82d10f44c6e → c7f5a1d9e204 → f4a2d8e617bc → d7b1c9a4f263 → e9c2a3715f04 → f0b64a179c32`; Alembic current/head was `f0b64a179c32`, with one Alembic version row. Eighty-six public foreign keys were validated, `alembic check` reported no new operations, and 14 migration/reconstruction integration cases passed in 25.34 seconds. A SQLAlchemy cyclic-FK sorting warning was observed, so schema comparison is qualified; the live foreign-key validations passed. **Dataset limitation:** no physical file object was included; only relational file/storage metadata and the recorded identity/hash were exercised. This PASS applies only to the stated synthetic relational dataset and checks, not to production-scale data or physical-file availability.
- **Component and browser evidence:** `apps/web/src/features/reconstruction/reconstruction-page.test.tsx` uses Vitest/Testing Library and mocks project access; that test is not browser evidence. An earlier authenticated browser attempt was **BLOCKED** with zero journeys because no isolated stack or E2E framework was available and the local Docker context was shared; this historical attempt is superseded only for the one journey executed in PR #8.
- **Authenticated browser E2E — CI evidence:** PR #8 run `51131907952`, PR #13 run `51582953168`, PR #15 run `51592731674`, PR #17 run `51615398012`, PR #22 run `51646714002`, PR #27 run `51683372130`, PR #30 run `51794649239`, PR #31 run `51802255526`, PR #33 run `51809299275`, PR #35 run `51814626505`, and PR #41 main run `51837245697` passed `apps/web/e2e/authenticated-workflow.spec.ts` with Playwright `1.66.0` on ephemeral Ubuntu `24.04`/Node `22.12.0` against real web/API/worker services in a run-scoped Compose environment and disposable PostgreSQL. PR #41 verifies owner access, viewer reads, viewer write denial, owner membership removal, TXT purge, and outsider 404s for the removed member across the workspace, project files, registration, asset metadata/content, TXT extraction, and processing operation. The report artifact is `authenticated-browser-e2e`.
- **Browser acceptance limits:** PR #41 adds one synthetic viewer/outsider sequence and one TXT purge flow across selected file-processing resources, not exhaustive resource or role coverage. It does not cover all eight transformations, search/AI, other deletion/purge failure cases, or a full multi-user lifecycle. Manual/production acceptance remains unverified. A generated ZIP being non-empty and downloadable proves artifact retrieval only, not behavioral equivalence or reconstruction quality.
- **Validation runtime acceptance:** the ordinary backend suite retains skip-accountability for missing Docker/image/broker prerequisites. PR #6, #8, #13, #15, #17, #22, PR #27 run `51683372130`, PR #30 run `51794649239`, PR #31 run `51802255526`, and PR #33 run `51809299275` executed the six exact Docker/broker tests on ephemeral runners; the latest strict JUnit gate passed all six. An earlier local attempt remains historically **BLOCKED** because the shared daemon had unrelated workloads; no containers/resources were changed in that attempt. Hosted CI does not verify remote worker-to-broker TLS, production VM placement, external network rules, or container-escape resistance.
- **Generation and packaging:** focused tests include reproducible/multifile generation, inert source/build configuration, package integrity, and `test_standalone_html_upload_reconstruct_validate_and_download_package`. PR #15 main run `51592731674` verifies archive/manifest/package intent byte sizes and that their aggregate usage causes a later upload to be rejected at the configured total quota. These checks do not prove that generated sites preserve source behavior; dynamic/scripted pages may be preserved in an inert source-document frame, and benchmarks do not execute output pages.
- **Benchmark and modernization:** `test_development_corpus_measures_source_evidence_and_package_integrity` checks four synthetic M12.9 development cases and structural/package integrity using synthetic successful validation records. The held-out-labeled case is `pending_independent_review`; independent provenance, adjudication, and evaluation evidence are missing, so the held-out assessment is **BLOCKED** and no sample was selected or evaluated. Runtime behavior, comparative quality, and reconstruction behavior equivalence remain unverified. M12.7's synthetic modernization corpus also lacks held-out adjudication and comparative quality evidence. Modernization is bounded analysis, not verified automatic refactoring.
- **Validation executor security assessment — PARTIAL, read-only source/configuration review:** remaining risks include shared-host Docker socket authority at `infrastructure/docker/docker-compose.yml`/the broker runtime, token-file mode enforcement, startup cleanup ownership, bearer-capability exposure, total Docker volume quotas, and incomplete dependency/base-image/build provenance. PRs #10–#15 add Linux parser/transformation boundaries and logical project/aggregate accounting, but do not establish production enforcement, physical-volume limits, a penetration test, or container-escape certification. The separate security-remediation plan remains incomplete.
- **Verdict rationale:** analysis/planning and artifact integrity have substantial automated coverage; the synthetic populated migration regression has repeatable CI evidence; PR #41 main CI records the S3-compatible restore path, six passed Docker/broker cases, one authenticated browser journey, and viewer/outsider file-processing authorization plus TXT purge evidence. Reconstruction-specific multi-user resource coverage, deployed VM/TLS/network isolation, held-out adjudication, and behavior-preservation acceptance remain open. Therefore M12 remains PARTIAL.

## Cross-cutting acceptance and open criteria

| Area | Evidence in scope | Current finding |
|---|---|---|
| Project/workspace and file lifecycle | M2 registration, content, storage, authorization, deletion/purge APIs/services and integration tests; PR #8/#13/#15/#22/#27/#31/#33/#35/#37/#41 authenticated/runtime evidence | Project, aggregate persistent, and staging logical quotas and reconstruction storage accounting have CI evidence; PR #41 adds an owner TXT purge flow and viewer/outsider resource checks. Scheduled cleanup, reconciliation, controlled interruption recovery, other deletion/purge cases, physical-volume limits, and full multi-user browser coverage remain open. |
| Upload validation, storage, metadata, authorization | M2 tests and storage/auth integrations; request bounds and project/persistent-total/staging quotas under M10; PR #8/#13/#15/#22/#27/#31/#33/#35/#37/#41 browser/runtime runs | Logical admission is enforced and tested, but browser evidence remains one owner journey plus targeted viewer/outsider checks; no operational physical-storage reconciliation/repair or host-volume enforcement is evidenced. |
| Extraction and supported formats | M3–M5 format detection and PDF/DOCX/XLSX/CSV/TXT services/tests | TXT and CSV child isolation and Linux probes passed PR #31/#33 main CI. OCR, scanned PDFs, images, and additional spreadsheet formats remain unsupported. |
| Eight transformations | M6 adapters/engine/API/frontend and integration tests; pair list above | Automated backend/frontend CI passed; PR #8 does not exercise any all-pairs browser acceptance, which remains open. |
| Durable workflows, retry/recovery, cancellation, concurrency | M7 operations, lease, worker, failure, concurrency, and subprocess restart tests | PR #41 CI reran process-kill/restart recovery; production supervision and operational alerting remain open. |
| Search/retrieval | M9 search service/API, GIN indexes, project-scoped authorization tests | Lexical behavior has CI evidence; no browser search workflow or corpus-scale performance benchmark. |
| Authentication/authorization | `tests/unit/test_auth.py`, `tests/integration/test_auth_authorization_integration.py`, workspace-owner tests, PR #8/#13/#15/#22/#27/#31/#33/#35/#37/#41 browser runs | Backend integration covers owner/admin/viewer roles and cross-workspace file/content/extraction/operation/AI denial with indistinguishable 404s; PR #41 verifies viewer reads, viewer write denial, membership removal, and post-revocation 404s. Broader role/workflow coverage, self-registration/password reset/MFA/identity-provider flows, and production enforcement remain unverified. |
| API contracts and frontend integration | OpenAPI parity, frontend Vitest/build on Node 22/24, retained frontend JUnit, PR #8/#13/#15/#22/#27/#31/#33/#35/#37/#41 browser workflows | Main CI passed the frontend matrix and expanded browser journey; selected viewer/outsider denials pass, but the journey does not cover all user workflows or prove exhaustive tenant isolation. |
| Security/configuration/resource limits | M10 middleware/config/auth/parser/query tests, frontend `npm audit`, recurring OSV-Scanner, PR #10–#41 parser/transformation/quota/browser CI | Linux PDF/Office/TXT/CSV/transformation enforcement and logical project/persistent/staging quotas pass CI checks; PR #41 adds viewer-role and purge authorization coverage. The point-in-time lockfile scan remains a point-in-time result. Formal penetration testing, production-boundary enforcement, container-escape certification, physical storage limits, and capacity testing are open. |
| Docker deployment, health, backup, restore | Docker configs, M11 runbook, PR #17/#22 dedicated CI restore/S3-emulator jobs | Coordinated synthetic DB/storage/staging backup and disposable restore passed; public HTTPS, production S3/KMS/lifecycle, off-host retention, and production restore remain unverified. |
| Reconstruction analysis/planning/validation/generation/package/purge | M12 services, migration/workflow tests, synthetic rehearsal, PR #8/#13/#15/#22/#27/#31/#33/#35/#37/#41 runtime and browser JUnit | Six Docker/broker tests and one browser journey passed in ephemeral-runner CI; PR #15 verifies artifact accounting, PR #22 exercises staging capacity, and PR #41 covers viewer/outsider file-resource checks and one TXT purge. Deployed VM/TLS/network isolation, broader reconstruction-resource authorization, independent behavior-equivalence adjudication, and held-out review remain open. |
| Modernization | M12.7 static analysis and synthetic benchmark tests | Bounded analysis only; held-out assessment is BLOCKED by missing independent provenance/adjudication/evaluation; no verified automatic refactoring or comparative quality claim. |
| Frontend usability/authenticated workflows | Vitest/component tests, historical M6 Edge record, PR #8/#35/#37/#41 Playwright JUnit | One authenticated owner journey plus viewer-role, purge, and post-revocation resource-denial checks passed; complete M0–M12 browser coverage and manual/production acceptance remain open. |

## Known verification items (seven tracked)

1. **Dedicated Docker/broker test execution — PASS in CI; production boundary open:** PR #8 run `51131907952`, PR #13 run `51582953168`, PR #15 run `51592731674`, PR #17 run `51615398012`, PR #20 run `51628923043`, PR #22 run `51646714002`, PR #24 run `51669534443`, PR #27 run `51683372130`, PR #30 run `51794649239`, PR #31 run `51802255526`, PR #33 run `51809299275`, PR #35 run `51814626505`, PR #37 run `51820786784`, and PR #41 run `51837245697` executed the six named test cases on ephemeral Ubuntu 24.04 runners; the latest strict JUnit gate passed all six. They are not outstanding as unexecuted CI acceptance. The earlier local attempt remains **BLOCKED** because the shared daemon had unrelated active workloads; zero tests ran and no resources changed in that attempt. CI does not establish remote TLS, production VM/network isolation, or container-escape resistance.
2. **Authenticated browser E2E — PASS for owner/viewer/outsider checks on selected resources; broader acceptance open:** PR #8, #13, #15, #17, #20, #22, #24, #27, PR #30 run `51794649239`, PR #31 run `51802255526`, PR #33 run `51809299275`, PR #35 run `51814626505`, PR #37 run `51820786784`, and PR #41 main run `51837245697` passed the browser job. The owner journey covers login, upload/registration, TXT extraction, reconstruction status/report, package download, and logout; PR #41 adds viewer reads, viewer write denial, membership removal, TXT purge, and post-revocation 404s. All transformations, search/AI, other deletion/purge failure cases, full multi-user lifecycle, and manual/production acceptance remain open.
3. **M11→M12 plus quota migration regression:** the populated synthetic regression passed in PR #3 run `51047771486`; the extended M11→M12→`b7e91f36c4ad` backfill passed in PR #13 run `51582953168`. PR #15 run `51592731674`, PR #17 run `51615398012`, PR #20 run `51628923043`, PR #22 run `51646714002`, PR #24 run `51669534443`, PR #27 run `51683372130`, PR #30 run `51794649239`, PR #31 run `51802255526`, PR #33 run `51809299275`, PR #35 run `51814626505`, PR #37 run `51820786784`, and PR #41 run `51837245697` passed backend/migration checks; these later PRs add no further schema migration. The prior manual rehearsal had no physical file object and no separate artifact path; neither record proves production-scale upgrade or external-object recovery.
4. **Python dependency vulnerability scan — PASS for the recorded point-in-time results:** recurring checksum-verified OSV-Scanner `v2.8.0` scanning now runs against all packages in `uv.lock`; run `51068147342` scanned 78 package records and reported clean. This does not guarantee future or unknown dependency security.
5. **Held-out reconstruction benchmark adjudication — BLOCKED:** independent provenance, adjudication, and evaluation evidence are missing. Synthetic development checks do not establish reconstruction quality or behavior equivalence.
6. **Formal security certification — PARTIAL assessment only:** PRs #10–#37 and CI runs provide Linux sandbox (including TXT and CSV), persistent/staging logical quota, coordinated backup/restore, backup retention, S3-compatible emulator, and cross-owner viewer/outsider browser-denial evidence, but no penetration test, production-boundary enforcement, or container-escape certification occurred.
7. **Public HTTPS and off-host backup/restore:** PR #17/#22 verify a synthetic CI backup/restore to a disposable database/directories; PR #20 verifies local retention; PR #24 tests S3-compatible publish/download against an emulator; PR #27 adds a browser cross-workspace denial probe. Public TLS, production cloud credentials/KMS, off-host lifecycle, scheduled retention, and production recovery remain dependent on external infrastructure and operators.

## Additional gaps identified

- No representative throughput, latency, load, or capacity test.
- No scheduled staging retention or automated periodic storage reconciliation; operational repair and alternate storage backends are not present.
- CSV child-process isolation and Linux sandbox enforcement passed CI; production deployment evidence remains open.
- Production cloud encryption/replication, scheduled backup/retention, and production restore remain unverified. PR #20 adds a local dry-run-first prune command, and PR #24 tests S3-compatible transport against an emulator; neither configures a production scheduler or cloud bucket policy.
- The baseline has one authenticated owner journey plus PR #35/#37's targeted second-owner and viewer file-processing checks; broader multi-user tenant isolation, complete lifecycle, all-pairs transformations, and search/AI browser workflows are not demonstrated.
- A generated revision ZIP download verifies artifact retrieval, not reconstruction behavior equivalence or output quality.
- No account self-registration, password-reset, MFA, or identity-provider flow was established by the reviewed evidence.
- Modernization is bounded/static analysis, not automatic refactoring; held-out comparative-quality claims remain disabled.

## Prioritized verification sequence

Perform environment-dependent work only in disposable, isolated resources; never point commands at production or existing user data. Capture actual pass/fail/skip output rather than inferring execution from test presence.

1. **Verify the deployed validation boundary.** The six targeted Docker/broker tests passed in PR #6/#8/#13 ephemeral hosted-runner jobs; do not treat them as pending or repeat them against the shared daemon. In a separately authorized dedicated Linux VM, verify daemon/socket locality, private TLS and network boundaries, effective container policies, cleanup, and recovery. No production VM, remote worker-to-broker route, or container-escape claim is established by the hosted run.
2. **Extend authenticated browser acceptance beyond PR #35/#37's targeted resource and role checks.** The Playwright job proves one synthetic owner's login-to-logout path, viewer reads/writes, membership removal, and an outsider's 404s for selected file-processing resources against disposable services. Extend acceptance with broader owner/member/viewer workflows and cross-account denial; cover search, all eight transformations, deletion/purge, and remaining reconstruction lifecycle steps where supported. Preserve the existing run-scoped isolation and strict JUnit gate. Do not treat successful ZIP download as behavior-equivalence evidence; use independently sourced held-out cases and a documented rubric for that claim.
3. **Independently adjudicate held-out reconstruction and modernization cases.** Establish independent provenance and frozen blind splits; record reviewer, rubric, evidence, uncertainty, and acceptance thresholds. Do not infer this from synthetic development tests.
4. **Close remaining security and capacity gaps.** Preserve and monitor recurring Python lockfile scan artifacts, obtain formal penetration/container-boundary review, and perform representative load/resource tests before publishing capacity claims. The existing clean OSV result is point-in-time only.
5. **Close deployment operations in external infrastructure.** Configure real DNS/TLS/firewall and verify HTTPS externally; extend the PR #17 disposable restore drill to approved off-host storage, retention, and production-like data/object-store recovery. These cannot be established from Compose CI alone.
6. **Extend migration evidence only where acceptance requires it.** The automated and supplemental synthetic relational regressions passed their recorded scopes, but no physical file object was included in the manual rehearsal. If physical-file preservation or more representative production-scale data is part of the acceptance criterion, capture an auditable run artifact and rehearse that additional scope on a disposable database.

### Current CI evidence commands and outputs

The commands below are present in `.github/workflows/ci.yml`. Runs `51068147342`, `51107790603`, `51131907952`, `51582953168`, `51592731674`, `51615398012`, `51619736766`, `51628923043`, `51646714002`, `51669534443`, `51792515952`, `51794649239`, `51802255526`, `51809299275`, `51814626505`, `51820786784`, and `51823709797` are historical evidence; PR #41 main run `51837245697` is the latest full main CI run recorded here.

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
npm run typecheck:e2e --prefix apps/web
npm run test:e2e --prefix apps/web
osv-scanner scan source --lockfile=uv.lock --all-packages --format=json --output-file=artifacts/security/osv-results.json
```

The backend JUnit/coverage, per-Node frontend JUnit, Python security, dedicated runtime, browser E2E, and coordinated backup/restore JUnit outputs are uploaded as artifacts even when corresponding tests or scans fail. The default checker call enforces approved skip accountability for the ordinary backend suite; the dedicated validation job separately runs six selected tests and invokes `scripts/check_backend_junit_skips.py --require-all-passed` against its runtime JUnit. The backup/restore job separately requires its restore test to appear and pass with no skip/failure/error; it also exercises the S3-compatible emulator. These are CI execution checks, not proof of deployed infrastructure boundaries. The browser job retains Playwright JUnit/traces; its JUnit gate passed in runs `51131907952`, `51582953168`, `51615398012`, `51619736766`, `51628923043`, `51646714002`, `51669534443`, `51683372130`, `51794649239`, `51802255526`, `51809299275`, `51814626505`, `51820786784`, `51823709797`, and `51837245697`. The workflow's OSV job verifies scanner release checksums and fails closed on download, verification, scan, or advisory-service errors.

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

The reconstruction integration and synthetic benchmark commands below still require their documented disposable services. The authenticated browser suite is `npm run typecheck:e2e --prefix apps/web` followed by `npm run test:e2e --prefix apps/web`; PR #41 runs it against a disposable Compose stack, generated owner/viewer credentials, and isolated PostgreSQL, including viewer-role, revocation, and TXT-purge checks. Extend this suite for the multi-user and additional workflow gaps above; do not reuse shared databases or Docker daemons.

Run the following backend commands only with the required disposable database/Docker image and dedicated broker configured:

```powershell
uv run pytest -q tests/integration/test_reconstruction_workflow_integration.py
uv run pytest -q tests/unit/test_reconstruction_benchmark.py tests/unit/test_modernization_benchmark.py
uv run pytest -q tests/integration/test_validation_runtime_integration.py
$env:FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER = '<dedicated-test-broker-container>'
uv run pytest -q tests/integration/test_validation_compose_broker_integration.py
```

The benchmark command reruns synthetic development assertions; it does **not** adjudicate the held-out case. The Playwright journey verifies one synthetic owner/viewer/outsider sequence and a TXT purge, not exhaustive cross-account isolation, reconstruction equivalence, or formal penetration/container-escape certification. M11's documented isolated deployment and backup commands are in `docs/M11_PRODUCTION_READINESS.md` §§1, 7, and 15; use a unique Compose project and disposable data, and restore only to a new `forgestruct_restore_` target.

## Final acceptance statement (PR #37 runtime baseline, PR #41 acceptance run)

PR #41’s main run `51837245697` passed all seven jobs, including viewer-role, TXT purge, post-revocation browser authorization, CSV Linux sandbox, CSV PostgreSQL integration, and worker restart recovery, but it does not change the milestone verdicts or the production/independent-evidence gaps below.

At current application-runtime baseline `3356557b9ded82a36ea8381654aa44c2e4260291`, GitHub Actions run [51837245697](https://github.com/arifxlab/forgestruct/actions/runs/51837245697) passed all seven jobs, including viewer-role/post-revocation browser checks, TXT purge, CSV Linux sandbox and PostgreSQL integration, and worker process-restart recovery. The browser test does not establish full multi-user lifecycle coverage. The overall M0–M12 verdict remains **PARTIAL**: **7 PASS, 6 PARTIAL, 0 NOT VERIFIED milestones**. Public production S3/KMS/lifecycle, off-host recovery, physical storage capacity, deployed TLS/network isolation, independent reconstruction adjudication, and container-escape resistance remain unverified. M13 has not started.

**Historical note:** The next paragraph records the PR #24 acceptance summary; it is superseded by this PR #41 verification.

At current code-bearing baseline PR #24 (`a933b561f8282d163db3b67befc14544ac39faf0`), main CI run [51669534443](https://github.com/arifxlab/forgestruct/actions/runs/51669534443) passed all seven jobs, including the S3-compatible emulator backup/restore round trip. M0–M12 remains **PARTIAL** with **7 PASS, 6 PARTIAL, 0 NOT VERIFIED** milestones. Production S3/KMS/lifecycle, public HTTPS, off-host retention, physical storage capacity, independent reconstruction adjudication, cross-account browser acceptance, and production restore remain unverified; M13 has not started.

**Historical note:** The next paragraph is the original PR #20 final statement retained for audit history; it is superseded by this PR #24 summary.

The current code-bearing baseline is PR #20 commit `ab2342658cd7f02547ff0dfc5edbcefab53dfd5d`; PR #19 documentation alignment did not change application code. Main CI run [51628923043](https://github.com/arifxlab/forgestruct/actions/runs/51628923043) passed all seven jobs: backend, both frontend Node matrix jobs, Python dependency security, dedicated Docker/broker acceptance, authenticated browser E2E, and coordinated backup/restore/retention. The ordinary backend suite retains its approved skip-accountability gate; the backup drill verified a synthetic database row and matching storage/staging data, and retention tests protected the minimum set and aborted on corrupt bundles. The populated synthetic M11→M12 plus quota migration regression passed with the documented scope. Cross-account/object-level tenant isolation, broad workflow coverage, off-host/production restore, and behavior equivalence remain unverified. Project and aggregate logical quotas do not establish physical-volume limits. Held-out benchmark adjudication remains BLOCKED and the executor security assessment remains PARTIAL. The overall M0–M12 verdict remains **PARTIAL**: **7 PASS, 6 PARTIAL, 0 NOT VERIFIED milestones**. Hosted-runner results do **not** establish remote worker-to-broker TLS, production VM/network isolation, container-escape resistance, public HTTPS, off-host recovery, production certification, complete operational readiness, or reconstruction behavior equivalence.