---
sessionId: session-261218-102635-1h9d
---

# Requirements

### Overview & Goals
Implement M12.4 Step 3 as a deterministic, AI-independent planning stage that turns the exact immutable enriched `AnalysisReport` into a structured React + TypeScript + Vite reconstruction blueprint. The output is evidence-backed and actionable for a future generator, but does not generate source code or claim runtime correctness.

### Scope
- Produce architecture, routes/pages, component candidates and relationships, UI structure, observed behavior/state clues, asset/dependency mappings, unknowns/risks, and a normalized file-by-file implementation blueprint.
- Represent faithful and modernization strategies without changing source artifacts or executing a modernization.
- Preserve source evidence IDs/provenance and distinguish observed facts, inferences, unconfirmed candidates, and unknowns.
- Reuse the current immutable report/plan schema and persistence; do not add a migration or new API endpoint.
- Keep no-provider operation, no external transmission, no source execution/rendering, and no generation/preview/repair/packaging.

### Acceptance Criteria
- Equal pinned evidence/report revision, strategy, target configuration, planner version, and schema version yield the same canonical payload, deterministic plan/task identifiers, and plan content hash.
- Every evidence/task reference resolves to the exact report; malformed evidence links, duplicate IDs/paths, conflicting output assignments, unsafe paths, dangling task dependencies, cycles, and invalid ordering are rejected before persistence.
- Insufficient or conflicting evidence produces explicit limitations, risks, or user decisions; lexical/static evidence is never represented as runtime proof.
- Existing `report` and `plan` latest-revision semantics remain unchanged; `plan_report` continues to resolve the exact report linked by the plan.
- Planning is independently retryable and fenced; an unsuccessful/stale attempt cannot publish a plan or move the job pointer, and replay cannot create duplicate plan revisions.
- Analysis-only completion and existing owner/reader/unauthorized access behavior remain intact.

# Technical Design

### Current Implementation
- `backend/app/services/reconstruction_behavior_analysis.py` emits bounded, deterministic `behavior_ui.evidence` with stable evidence IDs, classifications, provenance, coverage, and explicit limitations; static signals are not runtime verification.
- `backend/app/services/reconstruction_source_analysis.py` orchestrates classification, asset/dependency analysis, and behavior/UI analysis as separate stages. Its `_validate_enriched_report` checks that behavior analysis completed and the enriched snapshot descends from the source report.
- `backend/app/services/reconstruction_workflow.py` already pins exact report ID/hash/manifest/strategy in `begin_reconstruction_stage`, validates the exact enriched revision through `get_analysis_report_revision`, fences retries/stale attempts, and atomically persists plan artifact, job pointer, and successful checkpoint in `persist_reconstruction_plan`.
- `backend/app/services/reconstruction_artifact_hashing.py` supplies canonical, versioned JSON hashing. `backend/app/api/reconstruction.py` validates plan/report hashes and returns latest `report`, latest `plan`, and the exact linked `plan_report`; `backend/app/schemas/reconstruction.py` exposes these persisted payloads.
- The approved contracts are in `docs/M12.4_BEHAVIOR_UI_ANALYSIS_AND_PLANNING.md` and `docs/M12_RECONSTRUCTION_ARCHITECTURE.md`; `.junie/plans/m12-reconstruction-architecture-contract.md` records Steps 1–2 and defers Step 3.

### Key Decisions
- Create a focused pure planner service; it accepts already-verified report evidence, selected strategy, and the approved React/TypeScript/Vite target configuration, and does not access the database. Keep exact input loading/verification, workflow authorization, stage attempt lifecycle, error recording, and persistence in the existing workflow boundary; do not add a planner repository/application-service layer.
- Include planner version, plan schema version, strategy, target configuration, exact report identity/revision/hash, and source manifest identity/hash in the canonical payload/hash domain. Use deterministic identifiers for plan decisions/tasks based on stable input identity and evidence, without assuming the ORM-generated artifact UUID is deterministic.
- Perform planning and structural validation outside the short persistence transaction. Use `persist_reconstruction_plan` as the sole finalization path so artifact, pointer, and checkpoint remain atomic.
- Use existing schema and persistence fields; no migration is proposed unless implementation proves a required field cannot be represented safely in the plan payload.

### Proposed Changes
- Add a pure planning module that converts report evidence into the documented strategy-aware blueprint. Keep output ordering canonical and mappings traceable to evidence IDs and provenance. Make absent target details, missing/unresolved assets, unsupported constructs, ambiguous behavior, and uncertain component boundaries explicit.
- Validate the blueprint before persistence: strict relative POSIX-style output paths; reject absolute/traversal paths, normalized duplicates and conflicting assignments; validate evidence references and task IDs/dependencies; reject missing dependency references and cycles; produce deterministic topological ordering. Bound input evidence and output size, reporting controlled limitations or a documented planning error instead of unbounded work.
- Add an independently retryable planning operation at the existing workflow boundary. Capture the stage’s pinned report ID/hash, source manifest hash, strategy, and attempt; retrieve and verify that exact report once; call the pure planner with the verified snapshot; persist only through the existing immutable plan API. Route failures through existing stage failure tracking and do not rerun behavior analysis on planning retry.
- Preserve existing API schemas and response semantics unless the verified implementation contract demonstrates a required additive payload field is missing. Do not change project-reader authorization or add routes.

### Data Models / Contracts
The persisted plan payload should contain versioned metadata and sections for:
- Input lineage: job/source-manifest identity and hash; exact enriched report ID, revision, and content hash; selected strategy; approved target configuration.
- Architecture and mappings: entry point, page/route hierarchy, shared infrastructure, component candidates and parent/child links, layout/style responsibilities, forms/interactions, state candidates, dependencies/integrations, and asset destinations/status.
- Evidence-backed decisions: stable IDs, observed/inferred/unresolved status, evidence ID references, provenance, rationale, and confidence/limitations where supported.
- File blueprint: safe relative output path, category, responsibility, planned contents, file dependencies, evidence references, and required/optional/inferred status.
- Actionable task graph: stable task IDs, goals, implementation area, dependencies, linked evidence, rationale, proposed acceptance checks, risks, uncertainty, and strategy trade-offs. Dependencies refer only to tasks in the same plan.
- Unknowns/risks and required-behavior coverage; no runtime/build/browser check may be marked passed by planning.

Canonical hashing uses the existing `canonical_artifact_sha256` envelope; planner/schema versions, strategy, target config, and lineage are included in the hash preimage via the payload so version/config changes affect the result.

### Risks
- Static HTML/JS/CSS evidence can suggest structure or interaction but cannot prove runtime behavior; preserve its source classification and retain unknowns.
- A modernization proposal must justify each structural deviation, its expected benefit/trade-off, and behavior coverage; it cannot silently drop required content or behavior.
- Resource bounds and safe path validation must be applied before persistence; unsafe or contradictory artifacts must fail closed rather than be repaired speculatively.

# Testing

### Validation Approach
Add focused unit tests for the pure planning service and PostgreSQL-backed integration coverage for the existing workflow and immutable artifact path. Run existing reconstruction and project-inventory regressions without weakening assertions.

### Key Scenarios
- Identical evidence and strategy/configuration produce byte-stable canonical payloads, stable internal IDs, and equal hashes; planner/schema version changes alter the canonical domain.
- Faithful planning favors minimal evidence-backed preservation; modernization planning explains every justified deviation and maintains declared behavior coverage.
- Components, routes, state candidates, assets, dependencies, and output files cite evidence or are explicitly marked inferred/unresolved; unsupported/missing/contradictory inputs remain visible as limitations.
- Exact enriched report ID/hash/manifest/strategy flow from the planning checkpoint through the plan row and `plan_report` response.
- Planning retry reuses the originally pinned report; replay is idempotent; stale attempts and failed planning cannot publish partial plans or update pointers/checkpoints.
- Existing owner, reader, unauthorized-user, analysis-only completion, API latest-report/latest-plan, and plan-linked-report semantics remain intact.

### Edge Cases
Cover empty/insufficient evidence, oversized input/output bounds, malformed evidence references, path traversal/absolute paths, normalized duplicate or conflicting output paths, invalid task references, cyclic dependencies, non-deterministic ordering, missing/mismatched report hashes, unavailable pinned revisions, and conflicting replays.

### Test Changes
- Add `tests/unit/test_reconstruction_planning.py` for deterministic planning, version sensitivity, strategy differences, decomposition, evidence/provenance, uncertainty, resource limits, path safety, duplicate/conflict detection, and task graph validation.
- Extend `tests/integration/test_reconstruction_workflow_integration.py` for pinned report lineage, immutable persistence, independent revisions, retry/replay/fencing, atomic finalization, API response semantics, access control, and invalid pinned evidence.
- Run relevant existing `tests/unit/test_reconstruction_source_analysis.py`, `tests/unit/test_reconstruction_inventory.py`, `tests/integration/test_project_inventory_integration.py`, and reconstruction workflow tests.

# Delivery Steps

### ✓ Step 1: Build the deterministic strategy-aware planning service
A pure planner produces a validated, versioned evidence-backed reconstruction blueprint with deterministic internal identifiers.
- Add `backend/app/services/reconstruction_planning.py` following the pure deterministic style of `reconstruction_behavior_analysis.py` and the canonical artifact helper in `reconstruction_artifact_hashing.py`.
- Define the plan payload for architecture, pages/routes, component candidates, behavior/state clues, integrations/dependencies, assets, explicit unknowns, file blueprint, and ordered implementation tasks.
- Implement distinct faithful and modernization decisions against the approved React + TypeScript + Vite target, preserving required behavior coverage and identifying unsupported runtime assumptions.
- Add safe output-path normalization, duplicate/conflict checks, evidence/task reference validation, acyclic dependency validation, canonical ordering, and bounded handling of insufficient or oversized evidence.
- Add `tests/unit/test_reconstruction_planning.py` for repeatability, stable identifiers/hashes, version sensitivity, strategy differences, provenance, unknowns, validation failures, and bounds.

### ✓ Step 2: Integrate planning with the pinned-report workflow
The PLANNING stage calls the pure planner using its exact verified enriched report and commits only through existing atomic persistence.
- Extend `backend/app/services/reconstruction_workflow.py` to load and verify the report ID/hash pinned by the planning checkpoint, with manifest and strategy matching; never replace an invalid/missing input with a newer report.
- Call the pure planner outside the persistence transaction and pass its validated canonical payload to `persist_reconstruction_plan`.
- Reuse `begin_reconstruction_stage`, `fail_reconstruction_stage`, and existing fencing/idempotency checks so failed attempts leave the enriched report intact and retries use the original pinned revision.
- Keep `backend/app/api/reconstruction.py` response fields, authorization, and latest artifact semantics unchanged; assert that `plan_report` remains the exact report consumed.
- Extend `tests/integration/test_reconstruction_workflow_integration.py` with PostgreSQL coverage for persistence lineage, immutable revisions, replay, retry, stale attempts, atomic checkpoint/pointer/artifact finalization, analysis-only completion, access control, and invalid pinned evidence.

### ✓ Step 3: Record the milestone and complete verification
The worktree-local plan and approved M12.4 documents describe the delivered planning contract and verification without altering earlier milestones.
- Update `.junie/plans/m12-reconstruction-architecture-contract.md` to mark Steps 1–2 and Step 3 status accurately, record planner behavior and verification, and leave later milestones pending. M12.5 isolated validation status is tracked separately in `.junie/plans/m12-5-isolated-validation-boundary.md`; M12.6+ remain pending.
- Update `docs/M12.4_BEHAVIOR_UI_ANALYSIS_AND_PLANNING.md` and `docs/M12_RECONSTRUCTION_ARCHITECTURE.md` only where needed to document the implemented payload/hash contract and stage integration.
- Run focused planner unit and PostgreSQL reconstruction integration tests plus relevant source-analysis, inventory, and project-inventory regressions.
- Run Ruff check/format on changed files, backend Mypy, Alembic single-head and applicable migration checks, and `git diff --check`; confirm no migration is needed and the original checkout remains untouched.
- Review and stage only Step 3 files, verify the expected parent and clean worktree boundaries, then create the single authorized commit with message `feat: implement deterministic reconstruction planning`; do not push or alter previous commits.