---
sessionId: session-261217-105104-1dt9
---

# Requirements

### Overview & Goals
Implement M12.4 Step 2: deterministic behavior/UI evidence analysis in the isolated implementation worktree, continuing from Step 1 commit `15f551a6cc2504cc34c7b0ae0d3a245a23df531f`. Preserve the accepted architecture, M12.3 evidence, and Step 1 immutable report/lineage foundation. Reconstruction planning remains a separate future stage and is not implemented here.

### Scope
- Add deterministic, versioned evidence extractors for supported HTML structure and controls, CSS selectors/layout/style signals, static JavaScript/TypeScript behavior clues, asset references, links, and cross-file dependencies.
- Extend only the reconstruction inventory caller with opt-in bounded JavaScript/TypeScript text capture; preserve general project-inventory defaults and safe per-asset storage/inventory ownership.
- Enrich the complete M12.3 source report snapshot and persist it using the Step 1 immutable revision, exact parent/hash lineage, content hashing, independent behavior checkpoint, retry, and stale-attempt fencing contracts.
- Emit provenance, evidence locators, explicit unsupported/unknown limitations, and deterministic output for identical pinned inputs and analyzer versions. Never execute source code.
- Preserve existing M12.2/M12.3 authorization, transaction preconditions, source-manifest integrity, and analysis-only restrictions.

### Exclusions
- No reconstruction planning logic or plan persistence during this step; planning remains a separate future workflow stage.
- No AI provider, frontend change, generated-project execution, sandbox, generation, repair, preview, or package publication.
- No changes to general project-inventory defaults, original uploads, existing transformation behavior, or unrelated infrastructure.
- Do not modify the original checkout or existing worktrees; do not commit or push.

### Acceptance Criteria
- M12.3 report revision 1 remains unchanged. The enriched immutable report contains the complete source snapshot plus deterministic behavior/UI evidence and exact parent revision/hash and manifest lineage.
- Analyzer/evidence schema versions are explicit; evidence has deterministic IDs, source asset/path/hash provenance, useful locators where available, source-observed versus inferred/unknown classification, and limitations for unsupported syntax or bounded omissions.
- HTML/CSS/JS/TS analysis is bounded, deterministic, non-executing, and attached to the existing behavior-analysis checkpoint; failures record meaningful checkpoint evidence and can be retried without stale attempts persisting.
- Existing asset/dependency findings are preserved; opt-in text capture does not alter non-reconstruction project-inventory defaults or storage safety.
- PostgreSQL-backed tests cover enriched report persistence and lineage, workflow retry/fencing, authorization/analysis-only compatibility, and the M12.3 source report contract; unit tests cover deterministic extraction and malformed/unsupported/limit cases.

# Technical Design

### Decisions and Constraints
- Step 1 is complete and committed as `15f551a6cc2504cc34c7b0ae0d3a245a23df531f`; preserve its report lineage, hashing, schema, and migration implementation.
- Reuse the reconstruction coordinator and storage-safe per-asset inventory. The coordinator orchestrates and aggregates; it is not a new parser, archive extractor, or storage reader.
- Implement deterministic static extractors only. Do not evaluate JavaScript, install dependencies, render HTML, make outbound requests, or invoke a provider.
- Keep report revision 1 immutable; enriched revisions are complete snapshots with exact parent lineage and deterministic evidence schema/analyzer versions.
- Preserve a separate planning checkpoint as a future stage; do not begin it or create plans in this step.

### Testing
- Use a disposable PostgreSQL instance only; never reuse developer, production, or shared test databases.
- Run focused analyzer/inventory unit tests and PostgreSQL-backed workflow/report integration tests, plus relevant M12.3 regression tests, Ruff, Mypy, changed-file formatting, Alembic head checks, and `git diff --check`.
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

###   Step 3: Separate reconstruction planning stage (future; not authorized here)
Planning consumes the exact enriched report in its own checkpoint and persists an immutable strategy-aware plan. This remains a separate future implementation step and must not be started as part of Step 2.