# M12.1 Software Reconstruction Architecture & Product Contract

## Purpose

This document defines the product and architecture contract for ForgeStruct's proposed software reconstruction capability. M12.1 is a design deliverable only: it does not add runtime behavior, database objects, API endpoints, infrastructure, or frontend changes. Later M12 parts may implement the capabilities described here after this contract is reviewed.

The capability will turn eligible standalone web applications and frontend source projects into maintainable React + TypeScript + Vite projects. Reconstruction is an evidence-driven process, not a promise of lossless or perfect conversion for arbitrary applications.

## Product scope

### Supported input families

- A standalone HTML application, including a self-contained HTML artifact produced by a generative tool.
- A collection of HTML, CSS, JavaScript, and related static assets forming a small web application.
- An existing frontend source project with its source files, assets, and recognizable project metadata or dependency manifests.

Inputs may arrive as registered files or as a project archive handled through ForgeStruct's existing project-intake and inventory concepts. Classification must report unsupported, ambiguous, or incomplete inputs rather than silently treating them as fully understood.

### Target and user-selected outcome

- **Target:** a separately generated React + TypeScript + Vite project.
- **Faithful reconstruction:** restructure the implementation while preserving declared behavior, functionality, appearance, interactions, and content as closely as technically possible. Known deviations and uncertainty remain visible in the report.
- **Modernization:** improve structure and engineering quality while preserving the application's declared required functionality. Modernization is not permission to remove behavior or content without recording the change and its rationale.
- **Analysis-only:** inventory and analyze the source and produce an `AnalysisReport` and `ReconstructionPlan`. The job finishes successfully with operational status `succeeded` and business outcome `analysis_only`; it never creates a `GeneratedProject`, `ValidationRun`, `RepairAttempt`, or `OutputPackage` and never enters generation.

The requested strategy and mode are explicit job inputs. Defaults must not silently turn an analysis request into generation or reinterpret faithful reconstruction as modernization.

### Non-goals and boundaries

- Perfect or fully automated reconstruction of every arbitrary application is not guaranteed.
- M12.1 does not implement a generator, reconstruction runtime, migration, endpoint, deployment sandbox, or user-interface redesign.
- The existing transformation registry and behavior remain unchanged; reconstruction is a multi-stage workflow, not a byte-to-byte transformation capability.
- No paid service or external AI provider is mandatory. The product must remain useful for deterministic inventory, checks, and reporting without AI.
- Uploaded or generated code is never executed in the API process. Build and browser execution require a separately designed, explicitly isolated boundary.
- The original registered source is evidence and input, never a destination for generated changes.

## Architecture principles

1. Keep the product within ForgeStruct's modular-monolith architecture; introduce focused services and persisted reconstruction state rather than premature microservices.
2. Keep intake, deterministic inventory, interpretation, planning, generation, validation, repair, and packaging as distinct responsibilities with explicit artifacts between them.
3. Use deterministic tools as the authority for facts that can be measured or checked. Optional AI may assist with interpretation, planning, or generation but cannot waive deterministic security or build gates.
4. Make a single durable parent workflow responsible for ordering stages, recording checkpoints, and deciding whether to continue, retry, branch to analysis-only completion, or terminate.
5. Treat source bytes, AI responses, dependencies, and generated code as untrusted. Never infer that the current API or worker deployment is a safe execution sandbox.
6. Preserve traceable links from source evidence to analysis findings, plan decisions, generated files, and validation results.

## Proposed parent workflow

One durable reconstruction job coordinates focused stage services. It accepts an authorized reference to an existing ForgeStruct project and one or more registered source assets, together with the explicit strategy and mode. Each service consumes bounded inputs and returns a result artifact or findings; the parent job records the result reference and checkpoint before scheduling the next stage. Stage handlers do not independently redefine the overall lifecycle.

| Stage | Responsibility and contract |
| --- | --- |
| Authorized intake | Verify access to the existing project and source asset references; validate requested strategy and mode; enqueue the durable parent job. Intake does not copy generated files over originals. |
| Classification and inventory | Identify the input family and enumerate files, paths, hashes, types, and project structure using bounded deterministic inspection. Return an inventory and explicit classification limitations. |
| Asset and dependency analysis | Map local assets and references; inspect project manifests and dependency declarations without installing or executing packages. Report unresolved, external, unsupported, or risky dependencies. |
| Behavior and UI analysis | Extract observable source-level structure, routes, controls, interactions, styles, and content evidence. Deterministic parsers/checks are preferred; optional policy-governed AI may interpret ambiguous intent and must retain provenance and uncertainty. |
| Reconstruction planning | Convert evidence and user-selected strategy into a versioned plan: target structure, feature-to-implementation mapping, asset handling, acceptance criteria, risks, and unresolved questions. Analysis-only completes after the report and plan are persisted. |
| Strategy-specific generation | Generate a distinct project artifact according to exactly one selected strategy. Keep faithful preservation decisions separate from modernization choices and link generated files to source evidence and plan items. |
| Isolated validation | Run required static, build, and (where designed) browser/interaction checks in a future isolated, resource-bounded execution boundary. Return structured findings and gate outcomes; do not run untrusted code in the API process. |
| Bounded repair | Optionally apply a limited number of targeted changes based on validation findings, preserving each attempt and its inputs. Re-run validation after a repair; stop when the configured budget is exhausted or a mandatory security gate fails. |
| Packaging and reporting | Publish a separate output package only for an eligible terminal outcome, with provenance, validation evidence, known limitations, and an outcome summary. Analysis-only produces its report without entering this stage. |

The job follows the durable-operation principles already used by ForgeStruct: observable state, leases/recovery where applicable, explicit stage checkpoints, and retryable boundaries. Retry behavior must not duplicate or overwrite source artifacts. A future implementation must decide its concrete persistence and scheduling integration without assuming the existing generic worker is an arbitrary-code runner.

```mermaid
graph LR
  API[Authorized intake] --> JOB[Durable parent job]
  JOB --> CLASSIFY[Classify and inventory]
  CLASSIFY --> ASSETS[Asset and dependency analysis]
  ASSETS --> ANALYZE[Behavior and UI analysis]
  ANALYZE --> PLAN[Reconstruction plan]
  PLAN --> MODE{Requested mode and strategy}
  MODE -->|analysis only| REPORT["Persist AnalysisReport + ReconstructionPlan<br/>status=succeeded; outcome=analysis_only<br/>no GeneratedProject, ValidationRun, RepairAttempt, or OutputPackage"]
  MODE -->|faithful| FAITHFUL[Faithful generation]
  MODE -->|modernization| MODERN[Modernization generation]
  FAITHFUL --> VALIDATE[Isolated validation]
  MODERN --> VALIDATE
  VALIDATE -->|bounded repair| REPAIR[Repair attempt]
  REPAIR --> VALIDATE
  VALIDATE -->|terminal eligible outcome| PACKAGE[Package and report]
```

## Existing M11 foundation and proposed M12 capabilities

The following are existing platform capabilities identified for reuse; they are not themselves a reconstruction implementation:

| Existing capability | Relevance and limit |
| --- | --- |
| `Project`, workspace ownership, and authorization | Reuse existing project ownership and access checks rather than creating a parallel user/workspace hierarchy. |
| `FileAsset` registration and storage protocols | Reuse registered file identity and storage abstractions for source references and, where compatible, future output artifacts. These do not imply that generated output may overwrite an original. |
| Processing operations, worker, and executor | Reuse durable processing patterns such as leasing, retries, and recovery for the parent workflow. The current worker is not an arbitrary-code sandbox. |
| Project inventory | Reuse bounded, deterministic, non-extracting source inventory and its archive/path/type checks as an intake foundation; reconstruction-specific analysis and lifecycle remain proposed. |
| Transformation engine | Reuse deterministic capability/plan/execute ideas where useful, but do not model the stateful reconstruction workflow as a simple transformation registry entry. |
| AI policy and web application stack | `docs/AI_POLICY.md` provides provider-independent optional-AI policy; an implemented AI-provider abstraction was not identified. `apps/web` already uses React, TypeScript, and Vite, but that does not constitute a reconstruction generator. |
| Deployment boundary | The current Compose configuration provides internal PostgreSQL and Redis. It does not establish a safe arbitrary-code execution boundary. |

M12 must add the reconstruction-specific orchestration, reports/plans, separate generated-project lifecycle, strategy-aware generation, and isolated validation capability through later reviewed implementation parts. Any new execution boundary, provider integration, or persistence model is proposed work and must be designed and security-reviewed before use.

## Proposed optional AI service boundary

No implemented AI-provider abstraction has been identified in the current platform. The following is a proposed, provider-independent service boundary for later M12 work, not a description of existing infrastructure. Reconstruction stages request a named capability from an application-level AI service; they do not call a vendor SDK directly. The service applies policy and task configuration to select an enabled provider/adapter, sends only the minimum authorized and redacted context, and returns a versioned structured result with provider/model and request provenance where policy permits.

- **Provider selection:** choose only from explicitly configured, policy-approved adapters based on the requested capability, availability, data-handling constraints, and operator/user policy. No provider is mandatory. If none is eligible or configured, use deterministic behavior rather than silently selecting an unapproved provider.
- **Structured output:** define a schema per task (for example, behavior hypotheses or plan suggestions); validate response shape, size, allowed fields, and references to supplied evidence before any consumer uses it. Invalid or unsupported output is rejected and recorded as unavailable, not accepted as facts. Deterministic security, authorization, source-integrity, and build gates remain authoritative.
- **Timeouts and retries:** apply bounded per-call timeouts and an overall stage budget. Retry only transient provider failures with a small configured limit and backoff; do not retry policy denials, invalid structured output, or other permanent errors. Calls must be idempotent from the workflow's perspective, and retries must be recorded to avoid duplicate stage effects.
- **Provider failure and fallback:** on timeout, outage, quota/policy rejection, invalid output, or exhausted retries, record a typed failure and continue only where deterministic fallback supports the stage. Otherwise mark the relevant finding or plan item as unresolved and lower coverage/confidence; never fabricate a result or treat provider failure as successful validation.
- **AI-independent value:** without AI, the product can still perform bounded classification and inventory, path/hash/type checks, asset and dependency-reference mapping, manifest inspection without installation, deterministic extraction of source-visible structure and content, report generation, evidence-linked plans for supported patterns, and deterministic security/build validation in the future isolated boundary. Rule/template-driven generation may support explicitly bounded cases if later implemented and tested.
- **Potentially degraded capabilities:** interpreting ambiguous intent, inferring behavior not explicit in source, mapping complex interactions, proposing broader architecture, and AI-assisted generation or repair may be less complete or unavailable. The report must expose these limitations and unsupported cases; disabling AI must not disable deterministic analysis, analysis-only reporting, or mandatory security controls.

The boundary, adapter selection policy, schemas, privacy controls, and fallback behavior all require implementation review. Existing `docs/AI_POLICY.md` is policy guidance, not evidence that this service or any provider adapter already exists.

## Proposed data model and lifecycle

Reconstruction adds a workflow-specific session and artifact lineage, not a second ForgeStruct ownership hierarchy. Existing `Project` and `FileAsset` remain the authority for project/workspace ownership and registered source identity. The entities below are proposed concepts; their eventual persistence mapping is deferred to later M12 design and implementation.

| Record | Relationship and owned data |
| --- | --- |
| `ReconstructionProject` | Reconstruction session linked to one existing ForgeStruct `Project`. Groups source references and one or more reconstruction runs; it does not replace `Project` or workspace membership. |
| Original source artifact | One or more existing `FileAsset` references selected for a run, with their registered identity and source hashes. The reconstruction records references, not mutable copies that can supersede the originals. |
| `ReconstructionJob` | Durable parent workflow for one run. Captures selected strategy and mode, pinned source references/hashes, stage checkpoints, retry/recovery state, and final outcome. Reuse existing durable processing primitives where compatible rather than duplicating generic queue/lease machinery. |
| `AnalysisReport` | Immutable, versioned findings from classification, inventory, asset/dependency analysis, and behavior/UI analysis; records evidence, coverage, uncertainty, and limitations. |
| `ReconstructionPlan` | Immutable, versioned plan tied to the report and user-selected strategy. Maps required features and assets to intended target work and declared acceptance criteria. Revisions create new versions rather than rewriting the evidence used by a completed run. |
| `GeneratedProject` | Separate generated-project artifact record created only when generation is requested. Owns or references generated files, manifest/toolchain details, content hashes, and provenance back to source, plan, and job. It is not the original `Project` and never replaces an original `FileAsset`. |
| `ValidationRun` | One isolated validation execution for a generated-project revision, retaining the sandbox/toolchain identity, checks, evidence, and pass/fail findings. A repair is followed by a new validation run, not an edit to old evidence. |
| `RepairAttempt` | Bounded, ordered record of a proposed change, its triggering findings, changed generated artifact revision, and result. It cannot change source references or bypass mandatory gates. |
| `OutputPackage` | Separate packaged artifact for an eligible terminal generated-project outcome, linked to the job and final validation/report. It includes provenance and an explicit success/partial label; analysis-only runs have none. |

Relationship summary: an existing ForgeStruct `Project` can have multiple `ReconstructionProject` sessions; a session references one or more original `FileAsset` records and can contain multiple `ReconstructionJob` runs. Each job has report and plan revisions, zero or one generated-project result, zero or more validation runs and repair attempts (bounded by policy), and zero or one final package. A new job is used for a deliberate rerun or changed strategy rather than mutating the source evidence of an earlier run.

### Job and outcome lifecycle

Keep operational job status distinct from the business outcome. The operational status describes execution and is one of `queued`, `running`, `succeeded`, `failed`, or `canceled`; while running, the current stage, checkpoint, and per-stage pending/running/succeeded/failed/skipped result and retry history are observable. The terminal business outcome describes what the run delivered: `analysis_only`, `success`, `partial`, `failure`, or `canceled`. A successful operational status does not by itself mean a reconstructed project was produced. Stage execution should be idempotent or use immutable output revisions so recovery from a lost worker does not create ambiguous duplicate outputs.

- **Analysis-only:** classification, inventory, analysis, and planning persist an `AnalysisReport` and `ReconstructionPlan`, then end with operational status `succeeded` and outcome `analysis_only`. No `GeneratedProject`, `ValidationRun`, `RepairAttempt`, or `OutputPackage` is created; generation and packaging are not entered.
- **Completed reconstruction:** operational status `succeeded`, outcome `success`; generation produces a usable project, all declared required criteria and mandatory security/build gates pass, evidence is retained, and an eligible package is published.
- **Partial reconstruction:** operational status `succeeded`, outcome `partial`; a usable, safe project satisfies all mandatory security and build gates, but named non-mandatory acceptance criteria remain unmet. The package and report identify missing behavior, visual differences, retained limitations, and evidence coverage; it is not labeled complete.
- **Failure:** operational status `failed`, outcome `failure`; source integrity cannot be established, required work cannot produce a usable result, a mandatory security/build gate fails, or the repair budget is exhausted without an eligible outcome. Unsafe or unusable output is not presented as a successful package.
- **Cancellation:** operational status `canceled`, outcome `canceled`; an authorized caller or system policy stops the run, completed evidence is retained, and no misleading success package is published.

### Lifecycle invariants

1. The registered original and its recorded source hash remain unchanged; generated files are stored under distinct artifact identities and provenance.
2. Authorization is checked against the existing project/workspace for intake, report access, generated artifact access, and package retrieval.
3. Job configuration, stage transitions, retries, source hashes, tool versions, and artifact relationships are traceable and recoverable from persisted checkpoints.
4. Analysis-only succeeds as a completed job with outcome `analysis_only` after persisting an `AnalysisReport` and `ReconstructionPlan`; it never creates a `GeneratedProject`, `ValidationRun`, `RepairAttempt`, or `OutputPackage`, regardless of partial analysis findings.
5. Reports, plans, validation runs, repair attempts, and published package provenance are immutable records; a new attempt produces a new revision or run.
6. A generated artifact is not represented as a successful output until mandatory gates pass. A partial package must be clearly labeled and must still satisfy the mandatory safety and usability gates.

## Security and isolation contract

All source inputs, archives, project manifests, dependency declarations, HTML/CSS/JavaScript, AI responses, and generated files are untrusted. Security controls apply before, during, and after reconstruction. Existing inventory checks are a foundation, not a substitute for safe execution or output review.

### Intake and archive handling

- Inspect archives without extraction where possible. If a later stage must materialize files, validate each normalized destination path before writing and reject absolute paths, traversal (`..`), drive/UNC paths, NUL/control characters, ambiguous normalized duplicates, and paths that escape the staging root.
- Reject symlinks, hardlinks, device nodes, and all other special files. Never follow an input link while extracting or scanning.
- Enforce configured maximums for source file count, individual and aggregate compressed/expanded bytes, archive expansion ratio, nested archive depth, directory depth, path length, and processing time. Apply limits while streaming as well as during preflight to prevent size claims from being trusted.
- Use content/type inspection in addition to filenames and extensions. Record rejected, skipped, and unsupported entries in the report rather than silently omitting them.
- Stage materialized source data in a per-job temporary area with restrictive permissions and deterministic cleanup; do not make it an application executable or a shared mutable source directory.

### Active content, dependencies, and execution boundary

- Parse HTML, CSS, JavaScript, and manifests as untrusted data. Do not execute uploaded scripts in the API, trusted frontend origin, or current generic processing worker. Any future preview or browser inspection must use a separately isolated origin/session with no ForgeStruct credentials, cookies, or privileged storage.
- Dependency installation is untrusted code execution because package lifecycle hooks and build tools can execute arbitrary code. Do not install dependencies during deterministic inventory. A later implementation must use pinned/locked inputs and a reviewed package-source policy; prefer offline or allowlisted acquisition, and disable install scripts unless specifically reviewed and required.
- Build, test, browser, and repair execution must run only in a purpose-designed ephemeral sandbox, not the API process and not an assumed-safe existing worker. The sandbox must use least privilege, non-root execution, no ambient credentials or host secrets, no sensitive host mounts, and no access to internal ForgeStruct services.
- Deny network egress by default. If dependency retrieval is necessary, route only through an explicitly controlled allowlist/proxy with no general outbound access; never expose cloud metadata or internal networks.
- Apply hard CPU, memory, process, disk, output-size, and wall-clock limits. Use isolated temporary storage, a read-only base where feasible, and guaranteed cleanup of containers, processes, workspaces, and credentials after success, timeout, cancellation, or failure.
- The current deployment configuration supplies PostgreSQL and Redis only; it does not meet this sandbox contract. Isolated execution is a prerequisite for implementing build/browser validation, not an implied property of M11 infrastructure.

### AI and generated output

- AI use remains optional and provider-independent in policy. Limit submitted source material to what a task needs, do not send credentials or secrets, and preserve provider/model/prompt provenance where policy permits. Treat AI output as untrusted suggestions, not executable authority or validation evidence.
- Generated files and dependency manifests undergo deterministic path, type, size, secret, and policy checks before publication. Verify output provenance and hashes and ensure no generated path resolves to or overwrites an original artifact.
- Enforce the caller's existing project authorization for all source and output operations. Never let generated code acquire authorization, service credentials, or access to ForgeStruct internals.
- A failed security gate cannot be converted to success by an AI judgement, a user-selected strategy, or exhausting the repair budget.

## Reconstruction quality and outcome rubric

Before generation, the plan records user-confirmed required behaviors and the evidence available to assess them. Results distinguish measured checks from heuristic or manual review and identify gaps rather than claiming unsupported fidelity.

| Quality dimension | Required evidence |
| --- | --- |
| Functional preservation | Trace each declared required capability to source evidence, planned target implementation, and an executable or reviewable acceptance check. List unverified and unsupported behavior. |
| Appearance | Compare agreed pages and representative viewports using retained screenshots or equivalent evidence; report meaningful layout/style differences and any heuristic similarity score with its method and limitations. |
| Interactions | Exercise required navigation, controls, forms, and state transitions with reproducible steps or browser checks; identify interactions that could not be tested. |
| Asset preservation | Record source and output asset inventories, hashes where byte identity is expected, reference resolution, and justified conversions or omissions. |
| TypeScript and build | Run the target project's type-check and a clean, reproducible production build in the isolated boundary using the recorded toolchain and lockfile. A build/type-check failure is a mandatory gate failure. |
| Architecture and maintainability | Check target conventions, module boundaries, understandable component responsibilities, dependency choices, and documented deviations from the reconstruction plan. Provide concrete findings rather than an unqualified subjective score. |
| Security | Require passing input/output policy checks, dependency policy, secret/path checks, and sandbox boundary checks. Security findings and gate results are deterministic and cannot be waived by similarity or feature scores. |
| Reproducibility | Retain toolchain versions, dependency lock, generation settings, validation commands, and artifact hashes; repeat required deterministic checks and report divergent results. |

### Outcome rules

- **Success** requires all declared required acceptance criteria to pass, a usable React + TypeScript + Vite result, successful mandatory type/build and security gates, and retained provenance and validation evidence.
- **Partial success** is permitted only for a usable artifact that passes every mandatory security and build gate but misses explicitly identified non-mandatory criteria. The report names each unmet item, its impact, and known limitations; the package is labeled partial.
- **Failure** is required when the result is unsafe, unusable, source integrity is uncertain, a mandatory security/build gate fails, or required criteria cannot be met within the bounded workflow. Do not publish it as a successful output.
- **Analysis-only** reports analysis/plan completion and uncertainty, not a reconstruction success; it creates no generated artifact or package.

No numerical visual or functional score alone can establish success. Acceptance thresholds must be declared per job or product policy before execution, and the report must state which findings are deterministic, heuristic, or manually reviewed.

## Incremental M12 implementation roadmap

Each milestone below is a bounded implementation proposal and requires its own review before work begins. The sequence deliberately establishes authorization and deterministic evidence first, then analysis/planning, a real execution boundary, and only then generation; frontend integration follows the backend contracts and isolated execution, and end-to-end release readiness is last. M12.1 itself completes with this contract; none of the milestones below is implemented by this document.

### M12.2 — Reconstruction records and durable workflow shell

- **Scope:** Resolve the workflow/job and artifact-identity decision gates in this contract, then define and implement the reconstruction session, parent-job state/checkpoints, multi-source references, strategy/mode, authorization, and report/plan persistence boundaries. Reuse existing project/workspace authorization and durable processing primitives where compatible. Keep workflow identity distinct from generic file operations where a reconstruction spans multiple assets.
- **Dependencies:** Approved M12.1 contract; existing `Project`, `FileAsset`, authorization, storage, and processing-operation patterns.
- **Acceptance criteria:** The selected ProcessingOperation integration and generated-artifact identity/lifecycle are documented before their persistence schemas are finalized; authorized users can start and inspect a run tied to one or more registered source assets; unauthorized access is denied; stage transitions and retries are durable and recoverable; analysis-only ends with status `succeeded` and outcome `analysis_only`, has report/plan references, and cannot create generated-project, validation, repair, or package records; source asset identity and hash remain unchanged.
- **AI-checkable tests:** Model/schema constraints and migration checks; role-based API/service tests; valid/invalid status/outcome transition tests; worker-restart/checkpoint-resume tests; multi-source membership and analysis-only artifact-invariant tests; source-hash-before/after checks.
- **Security considerations:** Recheck authorization on every read/write; use least-privilege storage references; prevent cross-project asset references; make retry/idempotency and audit records deterministic; do not execute input code.
- **Completion conditions:** Reviewed schema and ownership mapping; decision gates below resolved and recorded; documented state machine; migrations and service/API contracts accepted; CI covers authorization, recovery, invariants, and compatibility without changing existing transformation behavior.

### M12.3 — Deterministic classification, inventory, and source report

- **Scope:** Extend existing bounded project inventory into reconstruction-specific input classification, asset/reference inventory, static dependency-manifest analysis, and a versioned analysis report. Do not install dependencies, render uploaded content, or run uploaded scripts.
- **Dependencies:** M12.2 workflow and artifact references; existing project inventory, hashing, storage, and size/depth limits.
- **Acceptance criteria:** Supported standalone HTML, web asset collections, and frontend project inputs receive reproducible classifications and inventories; unsupported entries and confidence gaps are reported; declared resource limits are enforced before and during scanning; the report links findings to source identities/hashes.
- **AI-checkable tests:** Fixture-based format/classification and inventory tests; duplicate/normalized-path and archive-limit tests; deterministic report snapshots; unknown/unsupported format cases; zero dependency-install and zero source-execution assertions.
- **Security considerations:** Apply normalized path/type validation, duplicate rejection, symlink/special-file rejection, file/count/expanded-size/depth/time limits, and safe bounded parsing. Treat manifest scripts and dependency declarations as data only.
- **Completion conditions:** Inventory/report contract reviewed; limits configurable and observable; supported/unsupported fixtures pass; malformed and over-limit inputs fail safely with attributable report errors; original hashes remain unchanged.

### M12.4 — Behavior/UI analysis and reconstruction planning

- **Scope:** Derive routes, visible content, controls, interaction hypotheses, styles, assets, and acceptance criteria from the deterministic report. Produce a versioned strategy-aware reconstruction plan. Permit optional AI for ambiguous interpretation or plan suggestions behind the approved provider-independent policy, while keeping deterministic facts and user decisions authoritative.
- **Dependencies:** M12.3 reports and inventories; M12.2 job/session authorization and persistence.
- **Acceptance criteria:** Every user-declared required behavior maps to evidence, planned work, or an explicit unresolved limitation; strategy and mode are recorded; analysis-only ends with the report/plan; disabling AI leaves deterministic analysis and planning available; optional AI output is validated and traceable.
- **AI-checkable tests:** Golden source fixtures with expected findings and plan fields; schema/contract validation for AI suggestions; tests with AI disabled and unavailable; provenance/privacy-policy checks; confirmation that AI cannot change authorization, source identity, or security gates.
- **Security considerations:** Minimize source submitted to providers and require applicable authorization; exclude secrets; treat prompts/source text as untrusted; validate structured output and keep human confirmation for ambiguous required behavior; AI does not execute code or approve security.
- **Completion conditions:** Plan/report formats and user confirmation points reviewed; strategy-specific plans produce traceable criteria; optional AI path is policy-compliant and non-essential; tests demonstrate deterministic fallback and uncertainty reporting.

### M12.5 — Isolated validation execution boundary

- **Scope:** Design, deploy, and test an ephemeral least-privilege boundary for generated-project type-check, build, and approved browser/interaction validation. Define dependency acquisition policy, egress rules, resource quotas, result capture, and cleanup. This boundary is not the API process or existing generic worker.
- **Dependencies:** Security review of the M12.1 threat model; M12.2 job/artifact authorization and persistence. It must be completed before M12.6 starts running generated projects.
- **Acceptance criteria:** Only approved generated artifacts can be mounted into isolated runs; execution has no ambient credentials or internal-service access; egress is denied or strictly allowlisted; CPU/memory/process/disk/time/output limits are enforced; run evidence is retained; cleanup occurs on success, error, timeout, and cancellation.
- **AI-checkable tests:** Integration checks for isolation identity and least privilege; policy checks for denied internal network/credential access; quota/timeout tests; cleanup checks across terminal paths; known benign build/browser fixtures and structured result validation.
- **Security considerations:** Use non-root ephemeral workers, minimal/read-only base images where feasible, no sensitive host mounts, controlled package proxy or offline dependencies, disabled install scripts unless reviewed, and independent monitoring/cleanup. Do not expose host paths, secrets, or ForgeStruct services.
- **Completion conditions:** Threat model and deployment configuration approved; isolation assumptions verified in the target environment; resource/network/cleanup gates automated; a security review confirms that the current Compose services are not being mistaken for this boundary.

### M12.6 — Faithful generation, bounded repair, and packaging

- **Scope:** Generate React + TypeScript + Vite projects from approved reports/plans using the faithful strategy; preserve behavior/content/assets where possible; run the fixed validation pipeline; permit a policy-bounded repair loop; package only eligible outcomes with provenance and report.
- **Dependencies:** M12.4 approved plans; M12.5 isolated validation; M12.2 separate generated-artifact and package lifecycle.
- **Acceptance criteria:** Generated output is separate from originals; plan criteria map to output evidence; type-check/build/security gates are mandatory; repairs are limited, individually recorded, and revalidated; success/partial/failure rules match this contract; analysis-only remains generation-free.
- **AI-checkable tests:** Small representative golden applications covering standalone HTML, local assets, routes, forms, and state; source/output hash and provenance tests; type/build checks; interaction checks where automatable; repair-budget and no-gate-bypass tests; packaging outcome assertions.
- **Security considerations:** Never run generated code outside M12.5; scan output paths, content, dependencies, and secrets; prevent source overwrite; constrain repair inputs and outputs; discard unsafe artifacts and retain safe diagnostic evidence only.
- **Completion conditions:** Faithful acceptance suite passes for supported fixtures; mandatory gates cannot be skipped; generated artifacts and packages are reproducible and traceable; limitations are reported; security review signs off on the full generation-to-validation boundary.

### M12.7 — Modernization strategy and quality hardening

- **Scope:** Add the separate modernization strategy using the same evidence, isolated validation, artifact lineage, and outcome rules. Improve structure and maintainability only while preserving declared required behavior; record intended changes and user-approved trade-offs distinctly from faithful reconstruction.
- **Dependencies:** M12.6 shared generation, validation, repair, and packaging contracts; M12.4 strategy-aware plan; M12.5 sandbox.
- **Acceptance criteria:** Modernization plans identify proposed architectural changes and their rationale; required behavior remains covered by the same acceptance suite; output meets target architecture and security standards; reports differentiate intentional modernization from regressions; faithful mode remains unchanged.
- **AI-checkable tests:** Paired faithful/modernization fixtures verify that strategies produce distinct documented plans; shared functional interaction suite; architecture/type/build/security checks; tests confirm no required behavior was dropped and that user-declared exceptions are traceable.
- **Security considerations:** Apply identical sandbox, dependency, authorization, source-integrity, and output scanning rules; do not let “modernization” authorize unreviewed network access, package additions, destructive changes, or weakened security gates.
- **Completion conditions:** Modernization contract and approval points reviewed; mandatory functional/security gates pass on representative fixtures; optional quality improvements are evidence-based; existing faithful workflow and its guarantees remain intact.

### M12.8 — Frontend integration and reconstruction user experience

- **Scope:** Integrate the reviewed backend contracts into `apps/web` with an accessible reconstruction entry point, explicit input/source selection, strategy and analysis-only choice, job progress/status and outcome display, report/plan review, and generated-package access when permitted. Present uncertainty, partial outcomes, and failures as first-class states; do not add reconstruction behavior to the existing transformation UI by implication.
- **Dependencies:** Stable M12.2 job/report/plan and authorization contracts; M12.4 strategy/mode and analysis semantics; M12.6–M12.7 generation outcome contracts; M12.5 isolated preview boundary before any interactive preview of generated code. Any required API contract must be separately reviewed before frontend integration.
- **Acceptance criteria:** Users can start an authorized run with one or more sources, choose faithful/modernization or analysis-only explicitly, follow durable progress, and inspect the correct outcome; analysis-only UI displays the report and plan without offering nonexistent generated-project, validation, repair, or package artifacts; authorization and unavailable/failed/partial states are clear; existing frontend behavior is unchanged outside the new workflow.
- **AI-checkable tests:** Component and route tests for mode/strategy selection, source selection, status/outcome rendering, analysis-only artifact absence, partial/failure states, authorization errors, and accessible keyboard/screen-reader labels; end-to-end browser tests against stable API contracts using non-executable fixtures; screenshot checks for principal responsive states.
- **Security considerations:** Enforce existing project authorization in the backend for every operation; treat report/source-derived strings as untrusted display data; do not render or execute uploaded/generated HTML in the trusted application origin. Any preview must use the separately isolated M12.5 boundary and carry no ForgeStruct credentials.
- **Completion conditions:** Product/UX and API contracts reviewed; all user-facing lifecycle states are covered by automated tests; accessibility and security checks pass; no generated content can execute in the trusted frontend origin.

### M12.9 — End-to-end integration, benchmark, security validation, and release readiness

- **Scope:** Integrate the approved workflow from intake through analysis/planning, both generation strategies, isolated validation, bounded repair, packaging, and frontend reporting. Run a representative, versioned benchmark suite and a final security validation; establish release gates, operational guidance, known limitations, and rollback/disable procedures.
- **Dependencies:** M12.2–M12.8 implementation and individually accepted service/API/artifact contracts; M12.5 isolation boundary; approved representative fixtures, acceptance criteria, and security threat model.
- **Acceptance criteria:** End-to-end runs cover standalone HTML, multi-file static applications, and representative frontend source projects; analysis-only produces only report/plan with status `succeeded` and outcome `analysis_only`; faithful and modernization cases meet their declared gates or report partial/failure correctly; benchmark results include repeatability, resource use, quality evidence, and limitations; final security review confirms authorization, source immutability, dependency/network policy, sandbox isolation, cleanup, output provenance, and frontend preview boundaries; release checks and rollback/disable path are documented.
- **AI-checkable tests:** Versioned golden benchmark fixtures with reproducible commands and recorded environment; full lifecycle tests for each mode and strategy, multi-source intake, retries/cancellation, failure/partial outcomes, and artifact provenance; adversarial archive/path/size cases; isolation, denied-network/credential, resource-limit, and cleanup tests; frontend-to-backend authorization and analysis-only assertions; regression suite for existing ForgeStruct behavior.
- **Security considerations:** Run a threat-model review and independent security validation of the complete data path; verify no uploaded/generated code runs in API or trusted frontend processes, no secrets or internal services are exposed, every execution path is bounded and cleaned up, and unsafe outputs cannot be packaged or labeled successful. Benchmark data and outputs remain untrusted and must follow the same retention/access controls as production artifacts.
- **Completion conditions:** Benchmark baselines and release thresholds are approved and reproducible; all mandatory security/build gates pass; high-severity findings are resolved or release is blocked; operations, monitoring, retention, incident handling, rollback, and feature-disable instructions are accepted; product/security owners explicitly approve release readiness.

## Key decisions and trade-offs

- **Reuse ownership, not duplicate it:** Reconstruction sessions attach to existing `Project` and `FileAsset` concepts, reusing workspace authorization and storage identity. `ReconstructionProject` is a feature session, not a new ForgeStruct project hierarchy.
- **Parent workflow over chained jobs or transformation registry:** A durable parent job gives one observable lifecycle and checkpoints while focused services remain testable. It naturally represents analysis-only branching and a bounded validation/repair loop without multiplying independently scheduled jobs or stretching the byte-transformation registry beyond its purpose.
- **Do not force a multi-source workflow into a file-bound operation:** Existing `ProcessingOperation` is associated with a single `FileAsset`; reconstruction accepts a source set of one or more registered assets (including a project archive plus separately registered supporting files) and pins a manifest of asset identities, hashes, roles, and paths for each run. That source-set manifest, not any one file, is the authoritative input. Reuse lease, retry, and recovery patterns where compatible without making a single-file operation the parent workflow.
- **Separate originals from generated projects:** Reusing storage protocols and artifact identity where suitable lowers infrastructure duplication, while separate identities, hashes, provenance, and lifecycle prevent output from replacing source evidence.
- **Optional AI, deterministic authority:** AI can help interpret or generate, but keeping providers optional avoids mandatory service cost/availability and ensures authorization, integrity, security, and gate outcomes remain deterministic.
- **Explicit isolation is a prerequisite, not an assumed deployment feature:** A dedicated sandbox adds operational complexity, but executing arbitrary uploaded/generated code in the API or existing worker would violate the security boundary. Do not start build/browser validation until M12.5 is complete.
- **Quality is evidence-based, not a universal similarity score:** Explicit criteria, reproducible checks, uncertainty, and partial outcomes are more honest and actionable than a single score or a guarantee of perfect reconstruction.

### Decision gates before implementation

These are intentionally unresolved architecture choices, not assumptions that M12.1 selects a concrete schema or storage backend. Resolve and record them in the named milestone before committing to a persistence or execution design:

| Decision gate | Questions that must be resolved | Required constraint |
| --- | --- | --- |
| `ReconstructionJob` and `ProcessingOperation` integration (M12.2) | Decide whether `ReconstructionJob` owns its durable scheduling/checkpoint record, references a compatible `ProcessingOperation` as an execution envelope, or reuses only its processing patterns. Compare cardinality, ownership, leases/retries, cancellation, recovery, and observability; explicitly document why the selected mapping fits a multi-stage parent workflow. | Preserve one reconstruction parent lifecycle and a source-set manifest for one or more `FileAsset` inputs. Do not bind the whole reconstruction run to one file merely to satisfy the existing `ProcessingOperation` association; per-file operations, if used, are subordinate work only. |
| `GeneratedProject` identity and storage (before generated artifacts are persisted) | Decide whether the generated project is represented by a reconstruction-owned artifact aggregate, a distinct ForgeStruct project, or another reviewed identity; determine storage layout for multi-file revisions (individual objects plus manifest, immutable archive, or compatible alternative), hash/version semantics, access checks, parent-project relation, and retention/deletion rules. | Generated output has identities and lifecycle separate from source `Project`/`FileAsset` records; every revision has immutable provenance to job, source-set hashes, plan, toolchain, and generation settings; no operation can overwrite an original. |
| `OutputPackage` identity and lifecycle (before package publication is implemented) | Decide whether a package is a separately registered artifact, an immutable snapshot of a `GeneratedProject` revision, or another reviewed representation; define package hash, linkage to final validation/report and outcome, download authorization, retention/deletion, and behavior when a generated revision is superseded. | A package must identify exactly the generated revision it contains, retain provenance and validation evidence, and be publishable only for an eligible terminal outcome; analysis-only has no package. |

M12.2 may specify provisional interfaces and decision records, but persistence implementation that depends on these choices must wait until the applicable gate is reviewed. These gates preserve multi-source reconstruction as a first-class workflow rather than making it an accidental property of a storage or queue implementation.

## M12.1 completion boundary

M12.1 is complete when this product/architecture contract is reviewed and accepted, including the scope, parent workflow, proposed data relationships, lifecycle/security/quality gates, and sequenced roadmap. Implementation work begins only in separately approved later M12 parts. This document changes no existing application behavior, runtime code, API contract, database schema, deployment configuration, or frontend behavior.

## M12.4 roadmap addendum — Behavior/UI analysis and reconstruction planning

The standalone M12.4 contract is [`M12.4_BEHAVIOR_UI_ANALYSIS_AND_PLANNING.md`](M12.4_BEHAVIOR_UI_ANALYSIS_AND_PLANNING.md). It refines the existing M12.4 roadmap milestone above without changing accepted M12.1–M12.3 conclusions. M12.4 Steps 1–3 are implemented under separate authorization; generation and runtime execution remain future milestones.

- Preserve the immutable M12.3 source `AnalysisReport` revision 1. Each enriched revision is a self-contained snapshot containing all M12.3 deterministic evidence plus new behavior/UI evidence, with explicit provenance and exact same-job parent report ID/hash; consumers do not resolve a hidden lineage closure. Independent planning consumes that exact revision and persists an immutable plan with report ID/hash and source-manifest lineage.
- Keep behavior/UI analysis and planning as separate ordered checkpoints and retry boundaries. Atomically finalize each artifact, job pointer, and successful checkpoint under attempt fencing; a planning retry reuses the successful enriched report rather than repeating analysis.
- Extend bounded JavaScript/TypeScript source-text capture only in the reconstruction inventory path, reusing existing storage-safe per-asset inventory and aggregate bounds. General project-inventory defaults remain unchanged; no source is executed or rendered.
- Report source-observed facts, evidence-linked inferences, and unknowns with provenance, extractor-specific confidence/coverage rubrics, and explicit static-analysis limits. Keep labels descriptive until validated against a manually adjudicated fixture corpus and approved for comparison; do not aggregate them into a numeric quality score. Optional provider-independent AI may suggest interpretations but is not assumed to exist, cannot override deterministic evidence/security, and must fall back to useful deterministic reporting and planning. Persist accepted AI output and provider/model plus relevant non-secret version/configuration metadata; require reproducibility only for deterministic evidence, not repeat AI calls.
- Define faithful and modernization plans as evidence-linked React + TypeScript + Vite task graphs with dependencies, acceptance criteria, required-behavior coverage, and explicit trade-offs. Preserve existing analysis API meanings (`report` is latest report; `plan` is latest plan) and add `plan_report` to identify the exact report consumed by that plan; add no endpoint unless a reviewed gap requires one.
- The report/plan lineage migration proposed above was delivered in the earlier M12.4 persistence work. Step 3 reuses those fields and adds no migration or API endpoint. Provider adapters, generation, repair, preview, sandboxing, packaging, and frontend reconstruction UI remain future milestones.

M12.4 Step 3 reuses the existing report/plan schema, canonical hashing, workflow checkpoints, persistence, and analysis read API; no additional migration or endpoint is required. The deterministic planner records the exact enriched report lineage, strategy, React/TypeScript/Vite target, evidence-backed architecture and file/task blueprint, and explicit unknowns. Planning retries and replay use the pinned report and existing attempt fencing; it performs no source execution, provider calls, build, rendering, or browser validation. M12.5 isolated validation was implemented under separate authorization; M12.6 generation, M12.7 modernization execution, and frontend reconstruction UX remain pending.

## M12.6 implementation addendum — faithful generation and packaging

This addendum records the selected M12.6 implementation decisions and current verification boundary without rewriting accepted M12.1–M12.5 conclusions. Detailed implementation behavior and limitations are in [`M12.6_FAITHFUL_RECONSTRUCTION_GENERATION.md`](M12.6_FAITHFUL_RECONSTRUCTION_GENERATION.md).

- **Generation core:** use the approved deterministic source-driven compiler. Preserve inventoried text/assets; render statically parseable HTML as React/TSX; retain dynamic pages with scripts, forms, or inline handlers in a source-document frame and explicitly record this fallback and other uncertainty. Do not execute uploaded source during generation.
- **Artifact identity:** store a canonical immutable generated-project archive plus a separately hashed manifest, with a unique revision identity, exact source/report/plan lineage, generator/toolchain metadata, and per-file SHA-256. A distinct output-package identity stores the eligible delivery archive; neither shares source `FileAsset` identity or storage keys.
- **Publication and recovery:** generation, validation, and packaging use job-owned processing operations and workflow checkpoint/attempt fencing. Storage writes use durable project/job-owned write intents and publish only after byte/hash verification. Analysis-only jobs enqueue none of these operations.
- **Validation extension:** M12.6 extends the M12.5 broker only with fixed server-owned security, TypeScript API type-check, and Vite API build profiles. Tool versions are pinned in the executor image and project manifest; build uses a server-owned configuration with `configFile` and environment-file loading disabled. User scripts, plugins, lifecycle hooks, commands, mounts, environment values, installs, and network access remain prohibited; unavailable isolation fails closed.
- **Repair and package eligibility:** mandatory profiles must all succeed with cleanup confirmed before packaging. The current approved deterministic-repair registry is empty, so a no-op skip is persisted explicitly; any future repair must create a new immutable revision and rerun every mandatory gate. Package outcome is `success` or `partial`, never a production-readiness claim.
- **Resolved lifecycle gate:** published revisions and packages are retained for the parent project lifetime. Manager-authorized project deletion tombstones the project and enqueues the existing processing worker's project purge; purge discovers every revision, manifest, validation/repair record, and package, and cannot finish while an object/intent or child file purge remains unresolved. No retention scheduler is introduced.
- **Verification status:** unit/static checks, offline migration SQL generation, and real Docker generated-profile isolation/build execution pass. PostgreSQL integration remains unverified because the configured test database credentials are rejected; the local executor image must be rebuilt and pinned by its resulting immutable digest in the deployment. The milestone is not declared release-ready until database lifecycle tests pass.

## M12.5 implementation addendum — isolated validation execution boundary

M12.5 is implemented in a dedicated worktree as an additive execution boundary. It narrows the initial supported work to fixed manifest and JavaScript/TypeScript syntax profiles; it does not implement the roadmap's later project build, browser, generation, or interaction checks.

- The existing reconstruction workflow remains the only durable orchestrator. It pins the validation profile and registered-source manifest in the existing checkpoint, uses the verified project-inventory path for input staging, and persists only bounded sanitized execution metadata using existing checkpoint JSON. Retry, replay, recovery, and attempt fencing remain authoritative; no table, migration, public route, or second workflow engine was added.
- The processing worker sends a bounded authenticated archive and fixed profile to an unpublished broker on a dedicated internal Compose control network. The worker has no Docker socket. Only the broker mounts the socket; the broker has no application storage, PostgreSQL, Redis, provider credential, or application secret. Worker and broker share a separate token sourced from a protected secret file.
- The broker uses only a local digest-pinned executor image and fails closed if daemon resource controls, default seccomp, image identity, or effective container settings cannot be verified. Per-run validators use unique Docker-managed workspaces, non-root identity, no network, no privilege/capabilities, read-only root/source, no host bind mounts or secrets, bounded CPU/memory/swap/PIDs/tmpfs/logs, an in-container deadline, and scoped cleanup. The Docker socket remains a trusted host-control boundary and is not made safe by container isolation.
- `frontend_manifest` parses bounded `package.json` inputs only; JavaScript and TypeScript profiles perform syntax parsing only. Package scripts, lifecycle hooks, package installation, Vite configuration/plugins, type checking, builds, browser execution, and arbitrary user commands remain prohibited.
- Real-runtime tests inspect effective Docker container settings and exercise fixed harmless profiles when the daemon/image are available. Mocked runtime and workflow tests are identified separately. M12.6 faithful generation and M12.7 modernization generation remain pending and must not be inferred from this validation seam.
