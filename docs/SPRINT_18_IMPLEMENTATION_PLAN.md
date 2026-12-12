# Sprint 18 — Worker Operations & Recovery

**Status:** Implemented; PostgreSQL integration verification intentionally pending

**Scope:** Add operational control to the existing PostgreSQL-backed processing workers without introducing a second durable queue.

## Delivery stages

1. **Backend visibility — implemented:** live lifecycle counts, pending/retry age, expired lease count, recent safe diagnostics, filtered listing, and operation details.
2. **Safe recovery — implemented:** PostgreSQL clock checks, row-level locking, generation fencing, file-state eligibility, retry backoff/limits, idempotent repeats, and recorded successful recovery metadata.
3. **Operator APIs — implemented:** server-side platform-operator authorization, bounded filters/pagination, details, retry, and recovery endpoints.
4. **Frontend dashboard — implemented and validated:** routed operator dashboard with polling, refresh, health metrics, filters/pagination, diagnostics, confirmation, action feedback, 74 passing frontend tests, and a passing production build.
5. **Verification — final regression complete:** The complete database-independent backend suite passes (593 passed, 15 Windows symbolic-link skips); all 74 frontend tests and the production build pass. Ruff formatting is clean across 278 files, and changed Sprint 18 modules have no Ruff lint findings. Repository-wide lint still reports 12 pre-existing findings in two older Alembic revisions. PostgreSQL integration execution and applying the migration remain pending because the configured database is not confirmed disposable.

## Safety decisions

- PostgreSQL remains authoritative for operation status, lease expiry, locking, and retry scheduling.
- Lease expiry is not treated as proof a worker has stopped; recovery increments the existing lease generation before scheduling work.
- File-purge recovery is restricted to deleted assets and never clears or recreates the tombstone.
- Operator endpoints return operation identifiers, lifecycle data, error codes, and sanitized diagnostics only; storage locators and file contents are excluded.
- Authorization is enforced on every server route; tenant/workspace filters are applied to listing queries.

## Verification record

- `uv run pytest tests/unit`: 593 passed, 15 skipped (608 collected; Windows symbolic-link creation unavailable for skipped cases).
- `uv run --no-sync pytest tests\integration\test_processing_operations_admin_integration.py --collect-only`: 6 collected; not executed.
- Focused backend unit suite (`test_processing_operations_admin.py`, lease, failure, worker, executor): 88 passed.
- `npm --prefix apps\web test`: 74 passed; `npm --prefix apps\web run build`: production build passed.
- `uv run ruff format --check .`: 278 files already formatted. `uv run ruff check .`: 12 existing findings, all in `49972ecf9ff8_add_pdf_extraction_persistence.py` and `6448b1dfa444_add_durable_processing_operations.py`; targeted Ruff checks for Sprint 18 modules passed. Targeted mypy across four changed backend modules: passed.
- Final diff review confirmed unrelated formatter edits are formatting-only; `git diff --check` passed.
- `uv run --no-sync alembic heads`: `ab18cd27ef90` is the single head; the migration has not been applied.
- PostgreSQL database integration and migration checks were withheld because the configured database is named `forgestruct` and was not confirmed disposable. Worktree changes were not staged or committed.