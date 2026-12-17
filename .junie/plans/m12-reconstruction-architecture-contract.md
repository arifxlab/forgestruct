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

## M12.2 completed historical context

M12.2 was accepted in commit `21a8530e1d732a088440c36b392e631230acc2ba` on the M11-based branch. Its records, manifest, workflow, migration, and authorization contracts remain the foundation for this M12.3 work. Do not alter the accepted M12.2 worktree or original checkout.

# M12.3 Requirements

### Overview & Goals
Implement deterministic classification, multi-source inventory, static asset/reference and dependency-manifest analysis, and a versioned source analysis report for an existing M12.2 `ReconstructionJob`. Preserve the approved parent-workflow architecture, authorization boundaries, and immutable original-source guarantees.

### Scope
- **In scope:** classify supported standalone HTML, static web asset collections, and frontend source projects; inventory all registered assets and archive entries pinned in the immutable source manifest; deterministically inspect local asset references and dependency manifests without installation; persist report evidence against the manifest hash; expose it through existing authorized reconstruction analysis reads.
- **Out of scope:** behavior/UI interpretation and reconstruction planning (M12.4); AI/provider integration; dependency installation, uploaded-code execution, browser rendering, or sandboxing; generation, repair, output packages, frontend reconstruction UI, and unrelated changes to transformation or file-inventory behavior.
- M12.3 produces source evidence, not a reconstruction plan or a terminal reconstruction outcome. It must not mark an analysis-only job `succeeded`/`analysis_only`; that requires the later behavior-analysis and planning stages from M12.4.
- Never extract input archives to a shared or executable location, mutate or overwrite registered source assets, or infer application behavior solely from filenames.

### Acceptance Criteria
- A coordinator processes the complete one-or-more-asset manifest, preserves each registered identity/hash/role/path, and yields stable classifications, inventories, deterministic limitations, and a report tied to the exact manifest hash.
- Unsupported, ambiguous, malformed, conflicting, or over-limit inputs are explicitly represented as findings or typed stage failures; they are never silently reported as fully understood.
- Existing per-asset inventory safety and storage-copy behavior are reused; the reconstruction source set receives aggregate limits and collision checks.
- Reports are immutable/versioned, available through existing project-authorized read paths, and contain no generated project, validation, repair, package, AI interpretation, or executable output.

### Technical Design
- `backend/app/services/project_inventory.py` provides deterministic per-file/ZIP inventory and `project_inventory_admission.py::inventory_file_asset` safely copies a registered asset through the storage abstraction before scanning. Keep these semantics unchanged.
- Accepted M12.2 `ReconstructionJobSource` rows pin asset identities, hashes, sizes, roles, paths, and a canonical manifest hash. The existing report/plan API and workflow provide project authorization and immutable evidence contracts; add a narrow report-only persistence operation because M12.3 must leave `ReconstructionPlan` absent.
- **Selected boundary — reconstruction coordinator:** it validates and consumes the pinned source set, invokes existing per-asset inventory, aggregates deterministic findings, performs reconstruction-specific classification/reference/manifest inspection, and persists the report. It must not become another file parser, storage adapter, archive-safety implementation, queue, or worker.
- Retain the existing classification and asset/dependency checkpoint stages as the M12.3 workflow boundary. Do not claim automatic job execution; resolve invocation against existing durable processing before enabling dispatch, otherwise keep an explicit service boundary.
- Persist one immutable M12.3 `AnalysisReport` revision tied to `ReconstructionJob.manifest_sha256`; leave `ReconstructionPlan` absent. Classification is rule-based evidence, not a probabilistic score or behavior/UI analysis.

### Data Flow and Security
- Revalidate each selected asset’s availability, parent-project ownership, and pinned size/hash. Preserve manifest `source_path` and `role` when mapping archive entries into a shared logical namespace.
- Apply deterministic path normalization and cross-source collision detection; enforce aggregate source-count, file-count, byte, depth, parser-input, and time bounds in addition to existing per-asset/archive bounds.
- Classify via documented content/structure signals. Parse bounded HTML/CSS references and recognized JSON dependency manifests as data only; report unresolved local references and declared dependencies without resolving/installing packages or executing scripts.
- Reject unsafe/ambiguous paths, special files, malformed manifests, unsupported archive structures, and aggregate-limit violations as attributable findings or typed failures. Never extract or render uploaded content; make no network requests.
- The versioned canonical report records analyzer/schema version, manifest hash, ordered source and entry inventory, classification signals/limitations, references/dependency declarations, and typed findings. Keep detailed evidence out of checkpoint JSON; checkpoints contain only compact summaries/references.
- M12.2 has no reconstruction dispatcher. Do not add a queue/worker; keep the job nonterminal for M12.4 and preserve the unset plan pointer.

### Validation Strategy
- Add unit tests for deterministic classification, source-set aggregation, normalized path/reference collisions, manifest parsing, report payload versioning, and stable canonical serialization.
- Add integration tests for multiple registered assets, archive-plus-supporting-file inputs, project ownership/authorization, manifest hash mismatch, report persistence/readback, retries/recovery, and unchanged original hashes.
- Exercise malformed/hostile archives, oversized/deep projects, unsupported/ambiguous formats, invalid manifests, duplicate paths, and aggregate limits. Assert no extraction, install, execution, rendering, or outbound network behavior.
- Run existing project-inventory unit/integration suites and M12.2 reconstruction workflow/migration tests, relevant Ruff/mypy, migration-head/upgrade checks, and `git diff --check`; no unrelated full-backend audit is required.

### Success Conditions
- Supported fixtures produce stable source-manifest-bound reports; unsupported and ambiguous fixtures produce explicit findings; unsafe or over-limit fixtures fail safely.
- M12.2 lifecycle, immutable evidence, authorization, migration head, and existing single-file inventory behavior remain intact. Analysis-only is not terminally completed by M12.3 and no reconstruction output artifact is created.

## M12.3 Delivery Steps

### ✓ Step 8: Build multi-source deterministic inventory coordination
The reconstruction coordinator inventories the complete pinned source set through existing safe per-asset inventory without changing the registered originals.

- Add a reconstruction-specific coordinator under `backend/app/services/` that consumes `ReconstructionJob` and its immutable source entries; keep orchestration separate from scanning and storage access.
- Reuse `inventory_file_asset`/`build_project_inventory` for registered assets and ZIPs; verify pinned hashes, project ownership, roles, and normalized source paths.
- Aggregate entries deterministically and enforce cross-source path collision detection plus source-set-wide file, byte, depth, and time bounds.
- Add fixture tests for one/multiple assets, archive plus supporting assets, corrupt/mutated inputs, collisions, limits, and source-hash preservation.

### ✓ Step 9: Add deterministic classification and source evidence reporting
M12.3 classifies supported source families and persists a versioned report of deterministic inventory, references, dependencies, and limitations.

- Implement documented rule-based classification for standalone HTML, static web collections, frontend source projects, ambiguous inputs, and unsupported inputs.
- Inspect bounded HTML/CSS local references and recognized dependency manifests as data; report unresolved/external declarations without installing dependencies or executing content.
- Define the versioned report payload and add a narrow immutable report-only persistence path using M12.2 `AnalysisReport` and `source_manifest_sha256`; do not create a reconstruction plan or new output entity.
- Test canonical determinism, manifest provenance, report revisions/readback, typed findings, malformed manifests, and zero-install/zero-execution behavior.

### ✓ Step 10: Integrate authorized workflow stages and verify M12.2 compatibility
The deterministic report is connected to the M12.2 job/checkpoint and authorized read contracts without adding another queue or worker.

- Integrate classification and asset/dependency analysis with M12.2 stage ordering, retries, and recovery; define the invocation boundary against existing processing infrastructure before enabling automatic dispatch.
- Preserve project-scoped authorization for source reads and report retrieval; test cross-project references and unauthorized reads/writes.
- Verify the job remains nonterminal with no plan until M12.4, and that no generated project, validation run, repair attempt, or package can be produced.
- Run focused reconstruction and inventory tests, migration compatibility/head checks, Ruff, mypy, and `git diff --check`; confirm existing transformation and single-file inventory contracts are unchanged.