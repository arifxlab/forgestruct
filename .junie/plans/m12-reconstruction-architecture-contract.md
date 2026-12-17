---
sessionId: session-261217-105104-1dt9
---

# Requirements

### Overview & Goals
Create a reviewable M12.1 architecture and product contract for reconstructing standalone HTML applications and existing frontend source projects into maintainable React + TypeScript + Vite projects. Define both faithful reconstruction and modernization strategies, plus analysis-only operation.

### Scope
- **In scope:** Product boundaries and non-goals; pipeline responsibilities and contracts; data ownership and lifecycle; security/isolation; quality criteria and outcome reporting; a sequenced roadmap for later M12 parts; diagrams and architectural trade-offs.
- **Out of scope:** Reconstruction runtime, generator, database migrations, endpoints, transformation behavior changes, frontend redesign, mandatory external AI services, and M12.2 or later implementation.
- Originals remain immutable; generated projects have separate artifacts and lifecycle. Analysis-only produces reports and plans without creating output.

### Deliverable
Add a standalone architecture document under `docs/`, following existing documentation style. Keep the existing application behavior and runtime code unchanged.

# Technical Design

### Current Implementation
ForgeStruct is a modular monolith. `backend/app/models/project.py` and `backend/app/models/file_asset.py` provide existing project/workspace ownership and registered file identity; `backend/app/storage/protocols.py` abstracts persistent object access. `backend/app/models/processing_operation.py`, `backend/app/services/processing_operation_worker.py`, and `backend/app/services/processing_operation_executor.py` implement durable, leased, recoverable processing. `backend/app/services/project_inventory.py` and `backend/app/models/project_inventory.py` already perform bounded, non-extracting source-project inventory, including archive path/type validation, hashing, and configured size/depth limits. `backend/app/services/transformation_engine.py` is a deterministic capability/plan/execute registry, but reconstruction is a stateful workflow rather than a byte-to-byte transformation. `backend/app/core/authorization.py` supplies workspace-role access checks. `docs/AI_POLICY.md` sets optional/provider-independent AI policy, but code search found no implemented AI provider abstraction. `infrastructure/docker/docker-compose.yml` currently provides internal PostgreSQL and Redis only; it does not establish an arbitrary-code sandbox. `apps/web` is already React/TypeScript/Vite.

### Proposed Architecture
Document a **parent workflow**: one durable reconstruction job records stage checkpoints and delegates work to focused services. Intake references an existing authorized `Project` and immutable source `FileAsset`; classification and deterministic inventory precede asset/dependency analysis. UI/behavior interpretation and reconstruction planning may use optional, policy-governed AI, while deterministic checks remain authoritative. Strategy-specific generation (faithful or modernization) produces separate generated artifacts. Build/browser validation runs only in an explicitly isolated, resource-bounded execution boundary—not in the API process or an assumed-safe existing worker. A bounded repair cycle consumes validation findings; packaging publishes a separate output artifact and report. Analysis-only terminates after report/plan and never enters generation.

```mermaid
graph LR
  API[Authorized intake] --> JOB[Durable parent job]
  JOB --> INV[Classify and inventory]
  INV --> ANALYZE[Source and UI analysis]
  ANALYZE --> PLAN[Reconstruction plan]
  PLAN --> MODE{Selected strategy}
  MODE --> FAITHFUL[Faithful generation]
  MODE --> MODERN[Modernization generation]
  PLAN --> REPORT[Analysis-only report]
  FAITHFUL --> VALIDATE[Isolated validation]
  MODERN --> VALIDATE
  VALIDATE --> REPAIR[Bounded repair]
  REPAIR --> VALIDATE
  VALIDATE --> PACKAGE[Package and report]
```

### Data Model & Lifecycle
Specify a `ReconstructionProject` as a reconstruction-specific session linked to the existing ForgeStruct `Project` (not a replacement ownership hierarchy). It references one or more original `FileAsset` records and has associated immutable `AnalysisReport` and `ReconstructionPlan` records, a durable `ReconstructionJob`, a separate `GeneratedProject` artifact record when generation is requested, and associated `ValidationRun`, bounded `RepairAttempt`, and `OutputPackage` records. Reuse existing file storage/identity for byte artifacts where compatible; document that generated outputs never overwrite source assets. Define relationships, strategy/mode, artifact provenance and hashes, report outcomes, and explicit terminal/failed/partial states. State the invariants: source hash and registered original remain unchanged; analysis-only creates no generated project or package; job transitions/checkpoints are traceable and recoverable; unsafe or unvalidated artifacts are not presented as successful outputs.

### Security & Quality Contract
Document untrusted archive/path validation, normalized unique paths, symlink/special-file rejection, file/count/expanded-size/depth limits, and safe handling of malicious HTML/JS/CSS. Define dependency installation as untrusted execution with pinned/allowlisted or offline policy decisions, no ambient credentials, restricted or disabled network, ephemeral least-privilege sandbox, resource/time limits, and cleanup. Treat AI output and generated code as untrusted; enforce authorization, original immutability, output scanning, and provenance deterministically. Define quality evidence for required behavior/interactions, appearance, asset retention, TypeScript/type checks, reproducible build, architecture/security checks, and repeatability. Success requires declared acceptance criteria and mandatory security/build gates; partial success identifies unmet criteria and retained limitations; unsafe or unusable output is failure. Explicitly disclaim guaranteed perfect reconstruction of arbitrary applications.

### Documentation Location
Create `docs/M12_RECONSTRUCTION_ARCHITECTURE.md` as the single M12.1 contract, avoiding duplicated edits to broad architecture/policy documents. Include key decisions and trade-offs, component interfaces/data ownership, product scope, lifecycle, two strategy definitions, quality rubric, and later-part roadmap. For every follow-on part, state scope, dependencies, acceptance criteria, AI-checkable testing requirements, security considerations, and completion conditions.

# Validation

### Documentation Verification
- Check the new contract against the existing architecture, AI policy, security, storage, authorization, project inventory, and processing-operation patterns named in the Technical Design.
- Verify the architecture diagram and lifecycle definitions agree; explicitly distinguish implemented infrastructure from proposed M12 capabilities.
- Ensure each later M12 part has scope, dependencies, acceptance criteria, test requirements, security considerations, and completion conditions.
- Confirm the change is documentation-only: no migrations, runtime code, API contracts, transformation behavior, or frontend behavior are included.

# Delivery Steps

### ✓ Step 1: Define product contract and reconstruction workflow
The new M12.1 document states the product boundaries and checkpointed parent-workflow architecture.

- Add `docs/M12_RECONSTRUCTION_ARCHITECTURE.md` using the existing `docs/` conventions.
- Define supported input families, React/TypeScript/Vite target, faithful and modernization strategies, analysis-only mode, and explicit non-goals.
- Describe each requested pipeline responsibility, stage interfaces/ownership, optional AI use, and durable job interaction using the selected parent-workflow pattern.
- Add a focused Mermaid diagram and distinguish existing M11 infrastructure from proposed future components.

### ✓ Step 2: Specify lifecycle, security, and quality contract
The architecture document defines data relationships, lifecycle invariants, isolation boundaries, and measurable reconstruction outcomes.

- Define reconstruction-specific records linked to existing `Project` and `FileAsset` concepts, with durable job, analysis/plan, generated artifact, validation, repair, and package relationships.
- Specify source immutability, separate generated-output lifecycle, analysis-only termination, recoverability, and partial/failure states.
- Document archive, path, size/depth, dependency, network, sandbox, resource, and generated-code security controls; call out the absence of an existing arbitrary-code sandbox.
- Define functional, visual, interaction, asset, TypeScript/build, architecture, security, and reproducibility evidence plus success/partial/failure reporting.

### ✓ Step 3: Lay out incremental M12 roadmap and verify documentation
The contract provides independently implementable follow-on milestones and is checked for consistency with the existing architecture.

- Sequence later M12 parts into bounded deliverables with scope, dependencies, acceptance criteria, agent-checkable tests, security considerations, and completion conditions.
- Record key decisions and trade-offs, including reuse of existing project/file/job/storage concepts, optional AI, and isolated execution.
- Cross-check terminology and claims against `docs/ARCHITECTURE.md`, `docs/AI_POLICY.md`, `docs/SECURITY.md`, and the relevant existing models/services.
- Verify diagram/section consistency and confirm the planned diff is documentation-only; no runtime behavior or infrastructure is changed.

## M12.2 remediation requirements (current task)

The completed M12.1 work above remains historical context. The current task supersedes its earlier M12.2 exclusion and requires porting the existing M12.2 implementation onto the completed M11 commit in a new isolated worktree. Preserve both existing worktrees and the original checkout; modify only intended M12.1/M12.2 deliverables and necessary fixes. Do not start M12.3 or later.

- Reconcile the M12.2 Alembic revision onto M11 head `a9f11c72e6d4`; retain one head and verify clean upgrade/downgrade.
- Fix ordered stage transitions, analysis-only prohibitions, active-checkpoint terminal closure, database reference/mode-outcome integrity, and retry error history.
- Correct the invalid deleted-asset test fixture, investigate the five unexplained test differences with clean disposable databases, and run scoped regression/quality checks.
- Keep generated-project/package persistence, sandbox, AI, generation, repair, packaging, and frontend reconstruction UI out of scope.

### ✓ Step 4: Port M12 deliverables and reconcile M11 migration lineage
Create the new M11-based worktree, transfer only the intended M12.1/M12.2 files, verify the M11 ancestry, preserve M12.1 content while checking its final newline, and revise the reconstruction migration to descend from the M11 head without creating a second head.

- Keep the original checkout and existing M12.2 source worktree untouched.
- Copy the completed M12.1 plan into this isolated worktree and track M12.2 status here only.
- Port the 13 intended M12.1/M12.2 deliverables; do not transfer unrelated changes.
- Reconcile migration dependencies and verify lineage before exercising schema changes.

### ✓ Step 5: Correct workflow state machine and persistence integrity
Enforce ordered, mode-aware checkpoint transitions; close active checkpoints on terminal job transitions; enforce report/plan ownership and valid mode/outcome pairs in the database; preserve per-attempt failure evidence.

- Add focused regression tests for each identified transition and integrity defect.
- Preserve transaction boundaries, locking/concurrency behavior, and safe migration downgrade.

### ✓ Step 6: Compare and run focused regression tests
Use separate clean disposable databases for M11-base comparison and M12.2 verification; investigate all five previously unclassified failures and correct the deleted-file fixture.

- Run reconstruction workflow/migration tests and relevant processing/transformation regressions.
- Install frontend dependencies with `npm ci` only in the isolated worktree if needed for Vite verification.
- Distinguish reproducible baseline failures from M12.2 regressions with test names and evidence.

### ✓ Step 7: Complete final verification and report
Run requested migration, Alembic, Ruff, mypy, diff, backend, and frontend checks as applicable; report the exact worktree/branch, changed files, results, and remaining gaps. Do not commit or push.