---
sessionId: session-261217-105104-1dt9
---

# Requirements

### Overview & Goals
Implement the approved M12.4 persistence and immutable evidence-revision foundation in an isolated worktree based exactly on M12.3 commit `e574bea7183e1edf65e057c4a5bc3ad2f10d0e75`. Preserve M12.3 report revision 1 and the accepted design contract/roadmap. This implementation step does not implement analyzers, AI adapters, planning logic, frontend behavior, source execution, sandboxing, generation, or packaging.

### Scope
- Add immutable, complete enriched `AnalysisReport` snapshots with exact parent revision/hash lineage and a versioned canonical content-hash domain.
- Add a safe migration with transactional legacy hash backfill compatible with the M12.2 immutable-row triggers, preserving ordinary write protections and guarded downgrade semantics.
- Add domain persistence and retrieval contracts for new report revisions; establish independently retryable behavior-analysis/planning checkpoint boundaries, idempotency, and stale-attempt fencing without implementing analyzer or planner logic.
- Preserve existing M12.2/M12.3 authorization, transaction preconditions, source-manifest integrity, and analysis-only behavior.
- Carry the approved `docs/M12.4_BEHAVIOR_UI_ANALYSIS_AND_PLANNING.md` and additive M12.4 section in `docs/M12_RECONSTRUCTION_ARCHITECTURE.md` into this worktree unchanged.

### Exclusions
- No behavior/UI analyzer, AI provider, reconstruction planner, frontend change, generated-project execution, sandbox, generation, repair, or package publication.
- No changes to general project-inventory defaults, original uploads, existing transformation behavior, or unrelated infrastructure.
- Do not modify the original checkout or existing worktrees; do not commit or push.

### Acceptance Criteria
- M12.3 revision 1 remains byte/payload/lineage stable. An enriched report is a complete snapshot with exact same-job parent ID/hash and pinned manifest lineage.
- Hashes use canonical JSON envelopes containing payload schema version, canonicalization version, and payload; readback verifies hashes.
- Migration backfills legacy rows transactionally with locks and trigger restoration, fails atomically on invalid data, and blocks downgrade if enriched lineage would be lost.
- Report artifact, job pointer, and behavior checkpoint finalization are atomic and fenced; stage retry is idempotent and stale attempts cannot persist.
- Planning is independently claimable/retryable only after enriched report success, and captures exact report ID/hash without adding planner behavior.
- PostgreSQL-backed tests cover migration/backfill/rollback/trigger protection, report lineage and snapshots, hash vectors, idempotency/retry/fencing, and M12.2/M12.3 compatibility.

# Technical Design

### Decisions and Constraints
- Use the accepted versioned-evidence-stage design; do not add a separate evidence entity or combine analysis and planning.
- Root legacy reports retain nullable parent lineage; new enriched reports require a same-job parent and parent hash. Payload hashes exclude IDs, timestamps, and mutable job pointers.
- Migration parent is M12.3 Alembic head `a82d10f44c6e`; exactly one head must remain.
- Copy accepted M12.4 design files from the design worktree, leaving that worktree and the original checkout untouched.

### Testing
- Use a disposable PostgreSQL instance only; never reuse developer, production, or shared test databases.
- Run focused migration/workflow/report tests, relevant M12.2/M12.3 regression tests, Ruff, Mypy, Alembic upgrade/downgrade/head checks, and `git diff --check`.
- Do not weaken assertions or database immutability safeguards to obtain passing results.

# Delivery Steps

### ✓ Step 1: Immutable report revision and versioned hash persistence
Implement report schema and canonical hash support, the trigger-safe M12.4 migration/backfill/downgrade guard, and domain persistence/retrieval for complete enriched report revisions. Keep revision 1 and accepted design documents unchanged.

- Add model fields/constraints for report parent ID/hash, content hash, payload schema version, and canonicalization version; add compatible plan hash metadata only where required for legacy backfill integrity.
- Add versioned hash helper and test vectors; verify complete snapshots and exact parent/source-manifest lineage.
- Implement migration after `a82d10f44c6e`, preserving and restoring M12.2 immutability triggers transactionally.
- Add focused model/migration tests, including failure rollback and ordinary update/delete rejection.

### ✓ Step 2: Independent workflow checkpoint and idempotency foundations
Finalize enriched-report persistence atomically with the behavior/UI checkpoint and preserve planning as a separate, independently recoverable stage boundary without implementing analysis or planning behavior.

- Enforce report parent/revision and pinned manifest checks under the job lock and attempt fence.
- Ensure duplicate finalization is idempotent only for the same attempt and content; stale attempts cannot write pointers/artifacts/checkpoints.
- Make planning capture the exact enriched report ID/hash and retain successful behavior evidence across planning failure/retry.
- Preserve analysis-only and existing authorization/transaction semantics; add regression tests.

### ✓ Step 3: Compatibility verification and delivery review
Run focused database-backed verification and quality checks, inspect the complete diff, and confirm exclusions and isolation.

- Verify M12.2/M12.3 compatibility, migration upgrade/downgrade and one Alembic head on a disposable database.
- Run focused reconstruction workflow/report tests, relevant regression suites, Ruff, Mypy, and whitespace checks.
- Confirm the branch base, exact changed-file set, no generated-analysis/planner/UI/execution functionality, and untouched original/design/source worktrees.