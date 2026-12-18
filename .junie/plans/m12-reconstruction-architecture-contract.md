---
sessionId: session-261217-105104-1dt9
---

# Requirements

### Overview & Goals
Implement M12.4 Step 3: deterministic, AI-independent reconstruction planning in the isolated implementation worktree, continuing from Step 2 commit `d2957c1e16d38a86fcfa58d351e303fc7eafe94f`. Preserve the accepted architecture, M12.3 evidence, and immutable enriched-report lineage delivered in Steps 1–2. Planning consumes the exact enriched report and produces an evidence-backed React + TypeScript + Vite blueprint without generating source code or claiming runtime correctness.

### Scope
- Build and validate a versioned plan payload covering architecture, routes/pages, component candidates, UI and behavior/state clues, assets/dependencies/integrations, explicit unknowns, file blueprint, and ordered implementation tasks.
- Preserve source evidence IDs and provenance; distinguish source-observed facts, inferences, unconfirmed candidates, and unknowns. Keep faithful and modernization strategies distinct and explain modernization deviations.
- Include planner/schema versions, target configuration, selected strategy, and exact report/job/source-manifest lineage in the canonical hash domain; derive stable internal plan/task IDs.
- Validate safe normalized output paths, evidence/task references, file assignments/dependencies, deterministic task order, and resource bounds before persistence.
- Integrate through the existing planning checkpoint and immutable plan persistence; retain retries, replay idempotency, stale-attempt fencing, analysis-only behavior, and existing API semantics.

### Exclusions
- No AI provider, source execution/rendering, dependency installation, generated-project execution, sandbox, generation, repair, preview, or package publication.
- No new API endpoint or database migration; reuse existing plan/report schema and persistence.
- No changes to general project-inventory defaults, original uploads, existing transformation behavior, or unrelated infrastructure.
- Keep the original checkout and other worktrees untouched; do not push or alter previous commits.

### Acceptance Criteria
- Identical pinned report revision, strategy, target configuration, planner version, and schema version produce the same canonical payload, plan/task IDs, and content hash.
- Every evidence/task reference resolves to the exact report; malformed links, unsafe/duplicate/conflicting paths, dangling dependencies, cycles, and invalid ordering fail before persistence.
- Insufficient or conflicting evidence remains explicit; static source clues never become runtime proof or user-confirmed requirements.
- Planning is independently retryable and fenced; failures do not publish partial plans, replay does not add duplicate revisions, and retries reuse the pinned enriched report.
- Latest `report`/`plan`, exact `plan_report`, analysis-only completion, and owner/reader/unauthorized behavior remain unchanged; no migration or API endpoint is added.
- PostgreSQL integration and unit tests cover plan lineage, retries/replay/fencing, strategy differences, determinism, provenance, uncertainty, graph/path validation, and bounds.

# Technical Design

### Decisions and Constraints
- Steps 1–2 are complete and committed through `d2957c1e16d38a86fcfa58d351e303fc7eafe94f`; preserve their immutable report, analyzer, and source-manifest contracts.
- Use a focused pure planner for construction, validation, canonical payloads, deterministic identifiers/hashes, and strategy-aware decisions. Keep pinned input loading, authorization, checkpoint lifecycle, attempt fencing, and atomic persistence in the existing workflow service; add no planner repository layer.
- Perform planning and structural validation outside the short persistence transaction; `persist_reconstruction_plan` remains the only finalization path.
- Use the existing schema, persistence fields, and API route; Step 3 requires no migration. Do not execute/render source, install packages, call a provider, or run generated-project checks.

### Testing
- Use a disposable PostgreSQL instance only; never reuse developer, production, or shared test databases.
- Run focused planner unit and PostgreSQL workflow integration tests plus source-analysis, inventory, and project-inventory regressions; run Ruff check/format, backend Mypy, Alembic single-head/applicable consistency checks, and `git diff --check`.
- Review and stage only Step 3 files, verify the expected parent and worktree boundaries, and create the single authorized commit; do not push or alter previous commits.
- Do not weaken assertions, source limits, authorization, workflow fencing, or database immutability safeguards to obtain passing results.

# Delivery Steps

### ✓ Step 1: Immutable report revision foundation
Completed and committed as `15f551a6cc2504cc34c7b0ae0d3a245a23df531f`: versioned report/plan artifact hashing, lineage migration, immutable enriched-report persistence, API lineage read contract, and independent workflow checkpoint foundations.

### ✓ Step 2: Deterministic behavior/UI evidence analysis
Implemented bounded deterministic static analysis and integrated its complete evidence snapshot with the committed immutable report-revision foundation.

- Added opt-in reconstruction-only JS/TS text capture within existing file, aggregate, reference, and deadline limits; general inventory defaults are unchanged.
- Added deterministic HTML, CSS, and conservative JS/TS source-signal extraction with schema/analyzer versions, provenance, locators, and explicit unknown/limitation findings.
- Preserved M12.3 report evidence and finalized the enriched report through immutable lineage, atomic checkpoint persistence, idempotency, and stale-attempt fencing.
- Added unit and PostgreSQL regression coverage for determinism, source provenance, supported/unsupported syntax, limits, snapshot lineage, retries, stale attempts, source-report replay, and unchanged originals.
- Verification: 42 focused unit tests and 38 PostgreSQL-backed integration tests passed; Ruff, changed-file formatting, Mypy (163 files), Alembic single-head (`c7f5a1d9e204`), and `git diff --check` passed. Disposable PostgreSQL storage was removed. No source was executed or rendered, and planning remains unimplemented.

### ✓ Step 3: Deterministic reconstruction planning
Implemented the pure planner and pinned-report workflow integration. The payload records architecture, page/route and component candidates, behavior/state clues, assets/dependencies/integrations, unknowns/risks, safe file assignments, and deterministic topologically ordered tasks. Faithful plans preserve evidence-backed structure with minimal changes; modernization proposes only justified repeated-region reuse and preserves the same unconfirmed behavior coverage.

- Planner and plan-schema versions, target configuration, strategy, and exact enriched report/source-manifest lineage are included in deterministic IDs and the canonical hash domain. Report evidence IDs and provenance are preserved; inventory-only facts use report pointers rather than invented evidence IDs.
- Planning verifies the checkpoint-pinned report ID/hash/revision/manifest, calls the pure planner outside the persistence transaction, and finalizes only through the existing atomic persistence API. Retry/replay and stale-attempt fencing are covered; no migration or endpoint was added.
- Verification: 90 focused planner, source-analysis, inventory, reconstruction workflow, and project-inventory tests passed on disposable PostgreSQL. Ruff check/format and backend Mypy (165 files) passed; Alembic upgrade and single-head verification passed at `c7f5a1d9e204`. `alembic check` reports the existing `ReconstructionPlan.strategy` non-native Enum/`VARCHAR(32)` metadata comparison only; no Step 3 migration was added. Final `git diff --check` and commit boundaries are verified before submission.
- M12.5 isolated validation execution is implemented and tracked in `m12-5-isolated-validation-boundary.md`. M12.6/M12.7 generation, repair, preview, packaging, and frontend milestones remain pending.