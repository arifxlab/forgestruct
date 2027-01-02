# M12 Exit Criteria — Software Reconstruction Engine

## Definition

M12 turns an uploaded web project into a separate React, TypeScript, and Vite project that the recipient can build and edit, keeps the source unchanged, and says what was not reproduced. [`M12_RECONSTRUCTION_ARCHITECTURE.md`](M12_RECONSTRUCTION_ARCHITECTURE.md) is the authority: the criteria below are the acceptance criteria of its milestones M12.2 to M12.9.

### Scope boundary

| In M12 | Outside M12 |
|---|---|
| Sources made of HTML, CSS, JavaScript, TypeScript, and React | Rebuilding backends, other frameworks, or applications that need other npm packages |
| Reproducing pages, and running the page's own scripts unmodified in the result | Rewriting arbitrary scripts into React state |
| Modernization by evidence: shared components and pages loaded on demand | Automatic refactoring of application logic |
| Isolated gates on one Docker host | A container-escape review, a penetration test, and TLS between hosts (M10 criterion 13, M11) |
| Synthetic benchmark projects | Claims about customer projects |

## Verdict rule

- **PASS** means that the requirement is implemented and every listed test passes in CI on the commit under review. A skipped, missing, or failing test removes the PASS.
- **PARTIAL** means that a named part has no evidence.
- **NOT VERIFIED** means that nobody has carried out the check.
- The verdicts are those of the implementer. Nobody has reviewed them independently yet.
- M12 stays **PARTIAL** until the change is reviewed independently and merged, CI passes on the merge commit, and the owner accepts the milestone, including criteria 14 and 15.

## Criteria

Services are in `backend/app/services/` and tests in `tests/`. *Workflow tests* means `integration/test_reconstruction_workflow_integration.py`, and *runtime tests* means `integration/test_validation_runtime_integration.py`, which use real Docker containers.

| # | Requirement | Verdict | Implementation | Tests |
|---|---|---|---|---|
| 1 | **Intake and source preservation.** A run pins one or more registered files by identity and hash. Sources are never changed, and a changed source stops the run. | PASS | `reconstruction_workflow.py`, `reconstruction_inventory.py` | `test_multi_source_manifest_pins_hashes_and_rejects_cross_project_assets`, `test_source_manifest_snapshots_reject_direct_database_mutation`, `test_reconstruction_inventory_checks_source_manifest_and_storage_hashes` in the workflow tests |
| 2 | **Untrusted archives.** Path traversal, links, duplicate paths, and archives beyond the limits for files, size, and depth are refused before content is used. | PASS | `project_inventory.py`, `reconstruction_inventory.py` | `unit/test_project_inventory.py`, `unit/test_reconstruction_inventory.py`; `test_reconstruction_inventory_*` in the workflow tests |
| 3 | **Analysis-only.** Such a run ends as `succeeded` with outcome `analysis_only`. The database refuses generated projects, validation, repairs, and packages for it. | PASS | `reconstruction_workflow.py`, constraints on the M12 tables | `test_analysis_only_*` and `test_mode_and_outcome_constraints_apply_in_both_directions` in the workflow tests |
| 4 | **Source report and plan.** Deterministic analysis of HTML, CSS, JavaScript, assets, and dependencies, with evidence and named unknowns. It works without AI. | PASS | `reconstruction_source_analysis.py`, `reconstruction_behavior_analysis.py`, `reconstruction_planning.py` | `unit/test_reconstruction_source_analysis.py`, `unit/test_reconstruction_behavior_analysis.py`, `unit/test_reconstruction_planning.py` |
| 5 | **Faithful generation.** Pages become typed React components, React sources are built directly, and a page that cannot be reproduced is framed and named. Output is reproducible byte for byte. | PASS for the supported sources | `reconstruction_page_rendering.py`, `reconstruction_generation.py` | `unit/test_reconstruction_page_rendering.py`, `unit/test_reconstruction_generation.py`, `unit/test_reconstruction_publication.py`; criterion 7 and 13 |
| 6 | **Modernization is separate.** It has its own plan and lists each change with its reason. The same comparison must find no difference. Faithful output is unaffected. | PASS for shared regions and pages loaded on demand | `reconstruction_generation.py` | `unit/test_reconstruction_generation.py`; criterion 13 runs both strategies |
| 7 | **Isolated gates.** Security, type check, and build run in a container without network, credentials, or privileges, with limits on time, memory, CPU, processes, and output. No gate can be skipped. | PASS on one Docker host | `backend/app/validation/`, `reconstruction_validation.py` | All runtime tests, among them `test_real_docker_runtime_accepts_reconstructions_and_a_framed_repair`, which takes every development project through the gates |
| 8 | **Bounded repair.** At most three repairs, each recorded as a new revision and judged again by all gates. AI is optional, off by default, and limited to one attempt under a fixed policy. | PASS. No live provider was used. | `reconstruction_repair.py`, migration `c9d4e7f1a820` | `integration/test_reconstruction_repair_integration.py`, `unit/test_reconstruction_repair.py` |
| 9 | **Cancellation, retry, and recovery.** A person can cancel a run or start it again with the same inputs. A killed or paused worker neither loses a run nor publishes after another worker took over. | PASS | `reconstruction_workflow.py`, `reconstruction_generation_service.py`; M7 leases and fencing unchanged | `integration/test_reconstruction_job_control_api_integration.py`, `integration/test_paused_worker_fencing_integration.py`; `test_a_paused_worker_cannot_publish_a_repair_after_a_takeover` and `test_recovery_continues_from_the_repaired_revision` |
| 10 | **Persistence.** Revisions, results, repairs, and packages are immutable, belong to one run, and are purged with the project. Migrations run forwards and backwards. | PASS | Migrations up to `c9d4e7f1a820`, `project_deletion` services | Workflow tests, `integration/test_project_deletion_integration.py`, `integration/test_m11_m12_migration_regression.py` |
| 11 | **Package.** Only a revision that passed every gate is packaged. The ZIP holds a project that installs and builds on its own, a README, and the evidence, without a claim of production readiness. | PASS. Opening it in a JetBrains IDE was not tested. | `reconstruction_generation.py`, `reconstruction_generation_service.py` | `test_standalone_html_upload_reconstruct_validate_and_download_package` in the runtime tests, `unit/test_reconstruction_benchmark.py`, criterion 13 |
| 12 | **User interface.** A person chooses sources, mode, strategy, and AI-assisted repair, follows, cancels, and retries a run, and sees checks, repairs, and partial results. Generated code never runs in the ForgeStruct origin. | PASS | `apps/web/src/features/reconstruction/` | `reconstruction-page.test.tsx`; the authenticated browser journey covers a reconstruction run up to the download |
| 13 | **Behavior of the result.** The rebuilt project builds on its own and behaves like its source in a browser, for standalone HTML, static sites, and React projects. | PASS for the development projects | `scripts/reconstruction_behavior_benchmark.py`, `apps/web/benchmarks/reconstruction-compare.mjs` | CI job `Reconstruction behavior benchmark`, which also opens [production previews](M12.9_RECONSTRUCTION_BENCHMARK.md#production-preview-check). [`M12.9_RECONSTRUCTION_BENCHMARK.md`](M12.9_RECONSTRUCTION_BENCHMARK.md) has the method, results, and limits. |
| 14 | **Held-out benchmark.** Cases that the implementer did not use are evaluated by somebody else. | PARTIAL | The same benchmark with `--split held_out` | The implementer ran the one held-out project: 0 differences, but the first run failed its own control. [The record](M12.9_RECONSTRUCTION_BENCHMARK.md#held-out-run) has both runs. Nobody independent has evaluated it. | |
| 15 | **Release approval.** The owner approves the thresholds and release readiness, after an independent security review. | NOT VERIFIED | [Operations guide](OPERATIONS.md#releasing-disabling-and-rolling-back-reconstruction) for release, disable, and rollback | The owner has to decide. |

## The PostgreSQL evidence discrepancy

The M12.6 documentation said that the persistence tests could not run because PostgreSQL rejected the `test` role, and later reports counted them as passed.

- **Reproduced:** the commit that wrote this (`9a1cd45`) was run against a new PostgreSQL 17. With `DATABASE_URL` set to the login `test:test`, the project-deletion persistence test stops with `password authentication failed for user "test"`. With a valid login the same test of the same commit passes.
- **Cause:** an environment without a valid database login. The persistence tests read their address from `DATABASE_URL`, and the role `test` did not exist on that server. It was neither a defect of the implementation nor of the tests. An earlier version of this section blamed a login that was hardcoded in these tests. That was wrong: the literal `test:test` is in unit tests and in `test_ai_analysis_integration.py`, which never connect with it, and it is still there. The tests later got their own disposable database (`a1ed2ac`, `f6a4e49`), which removed the dependency on the environment.
- **Now:** the statement is corrected. Any machine with Docker reproduces the evidence:

```powershell
uv run python -m scripts.run_backend_tests tests/integration/test_reconstruction_workflow_integration.py tests/integration/test_reconstruction_repair_integration.py tests/integration/test_reconstruction_job_control_api_integration.py tests/integration/test_project_deletion_integration.py tests/integration/test_paused_worker_fencing_integration.py tests/integration/test_m11_m12_migration_regression.py
```

## Design decisions

- **The page's scripts stay as they are.** Translating arbitrary scripts into React state would change behavior without any way to prove it. React renders the page, and the original scripts run on it. The recipient can replace them step by step.
- **An honest frame instead of a guess.** A page that cannot be reproduced exactly is shown by an inert frame, is named in the manifest, and makes the result `partial`.
- **A repair is a new revision.** The failed revision and its findings stay readable, and no repair can weaken a gate.
- **The deterministic repair needs no AI.** AI may save a page from being framed, but no run depends on it.
- **A retry is a new run.** Finished runs are evidence and do not change.

## Known limits

- Scripts of the source run unmodified in the delivered project. That project is as trustworthy as its source, and the recipient should review it before running it. ForgeStruct itself never runs them.
- Framed pages do not work interactively. Common causes are `document.write`, unclosed or misnested markup, and npm packages other than React.
- The gates prove that a project is safe to package, type-correct, and buildable. They do not prove for an individual upload that it behaves like its source. Only the benchmark projects are compared in a browser.
- A React application that needs other npm packages, for example a router, is refused with a clear message.
- A generated project has at most 256 files, 4 MiB in one file, and 16 MiB in total.
- Redaction of secrets uses patterns and can miss one. Code that needs a redacted value does not work.
- All benchmark projects are small and written for this repository.
- The AI-assisted repair was tested with simulated providers, not with a live one.
- The validation broker controls the Docker socket of its host. The boundary was not tested against container escape.
