---
sessionId: session-261218-102635-1h9d
---

# M12.5 — Isolated validation execution boundary

## Accepted boundary

Use the isolated runtime broker selected for M12.5. The processing worker calls a private authenticated API and never receives the Docker socket. Only the broker mounts the socket; it has no application storage, PostgreSQL, Redis, provider credential, or general application secret. Worker and broker mount a separately scoped one-file token directory read-only. The broker and executor accept only fixed application-owned profiles and bounded verified inputs. M12.6/M12.7 generation, AI, repair, preview, packaging, public validation API, and a second workflow engine remain out of scope.

## Delivery steps

### ✓ Step 1: Establish the M12.5 implementation worktree from the approved M12.4 commit
Created `C:\Projects\forgestruct-m12.5-implementation` on `junie/m12.5-isolated-validation-boundary`, based exactly on M12.4 commit `c0d4e28251e1525bc97e072a73f6e24e3e604c4f`. The original checkout was not modified.

### ✓ Step 2: Implement the authenticated broker contract and safe input staging
Added typed fixed-profile request/result contracts, strict broker and worker configuration, a private authenticated API/client, bounded tar transfer, path/hash/special-file validation, diagnostic sanitation, and staging from the existing authorized reconstruction inventory path.

### ✓ Step 3: Provision disposable containers with enforced runtime controls
Added a digest-pinned Node/TypeScript executor image, the Docker Engine adapter, no-pull preflight, one-shot Docker-managed volumes, an in-container deadline, effective container-policy inspection, no-network/read-only/non-root/resource controls, scoped cleanup, and an isolated unpublished Compose broker.

### ✓ Step 4: Connect validation to the existing reconstruction checkpoint lifecycle
Added the internal validation-stage runner with fixed-profile pinning, registered-source lineage, bounded checkpoint metadata, idempotent replay, retry/recovery support, cancellation, and stale-attempt fencing. No migration or public API change was added.

### ✓ Step 5: Document the threat model, verify, review, and commit M12.5
Threat-model and operations documentation are updated; focused tests and security checks pass, and the reviewed change set is ready for its single authorized commit.
- Unit: 882 passed; 15 symlink tests skipped because this Windows environment cannot create symlinks.
- PostgreSQL: five focused validation/stage-order cases passed, covering replay, retry/profile pinning, stale fencing, analysis-only restrictions, and existing stage order. Project-inventory integration also passed.
- Runtime: three real Docker execution/isolation tests and one live Compose broker/API smoke test passed; fake lifecycle tests are reported separately.
- Quality: Ruff check/format, backend Mypy (174 files), `uv lock --check`, Alembic single-head, Compose configuration, and `git diff --check` passed. No migration was added.
- The full reconstruction workflow integration module exceeded a prior 20-minute command budget; its focused validation and stage-order tests passed.

## Milestone status

- M12.4 deterministic planning remains complete and its original worktree tracker is preserved.
- M12.5 implementation and verification are complete; the authorized single commit is the final delivery action.
- M12.6/M12.7 and later generation/UI milestones remain pending.