# M6 Transformation Engine Closeout

**Status:** M6 COMPLETE
**Verified:** 2026-12-15
**Baseline:** `855b7dae86498d382c8ad162937216243088229c`

## Acceptance assessment

M6 is complete against its declared transformation contract. All eight supported pairs are registry-discovered, admitted through the shared durable operation model, executed by the existing fenced processing worker, published as distinct project-owned file assets, and exposed through authorized status/download APIs and the capability-driven React workflow. The original source asset remains immutable; no parallel queue, service, or database migration was introduced.

## Supported matrix

| Source | Target | Registry identifier | Contract |
|---|---|---|---|
| XLSX | CSV | `xlsx-to-csv` | One selected persisted worksheet; cached formula values only; formula-looking text is escaped. |
| CSV | JSON | `csv-to-json` | Bounded CSV rows become header-based records or arrays, according to `has_header`. |
| JSON | CSV | `json-to-csv` | JSON array-of-object records become deterministic CSV with formula-prefix escaping. |
| CSV | XLSX | `csv-to-xlsx` | CSV records become text cells; malformed CSV and spreadsheet limits are enforced. |
| JSON | XLSX | `json-to-xlsx` | Uses the JSON-to-CSV object-record contract, then emits safe spreadsheet text. |
| XLSX | JSON | `xlsx-to-json` | Requires a completed source-hash-matched extraction; returns sparse cell coordinates and cached formula values only. |
| JSON | HTML | `json-to-html` | Valid JSON becomes escaped deterministic text in a static HTML document. |
| CSV | HTML | `csv-to-html` | Bounded CSV data becomes an escaped static table; header row is configurable. |

Intentionally unsupported: HTML as a source, PDF/DOCX conversions, other spreadsheet formats, transformation chaining, and inline previews. XLSX → JSON requires completed XLSX extraction; XLSX → CSV additionally requires a worksheet selection.

## Architecture and lifecycle

`TransformationRegistry` owns adapters and capability declarations. Admission validates the source asset format, available state, project authorization, normalized allowlisted options, and any required extraction, then persists the transformation, existing `XLSX_CSV_TRANSFORMATION` processing operation, and storage-write intent in PostgreSQL. Existing workers own claims, leases, fencing, retries, safe failure codes, and durable operation state; no Redis-only state or second queue was added.

CSV/JSON bytes are copied into private temporary storage, checked against registered size/hash metadata, and parsed with configured input, row, column, cell, cell-byte, nesting, and output bounds. XLSX adapters consume persisted extraction rows whose source hash matches the original workbook. XLSX writers preserve untrusted values as strings and respect spreadsheet row/column/cell constraints; formulas are never executed. HTML renderers escape source text and emit no source-generated scripts or links.

The shared completion publisher validates adapter metadata and provenance, rechecks the source hash at the final fenced commit, writes the result through the existing storage abstraction and intent flow, and creates a separate output `FileAsset` in the same project. The generic API is:

- `GET /projects/{project_id}/transformation-capabilities`
- `POST /files/{file_asset_id}/transformations`
- `GET /files/{file_asset_id}/transformations/{transformation_id}`
- `GET /files/{file_asset_id}/transformations/{transformation_id}/content`

Submission requires project writer permission and an `Idempotency-Key`; status and downloads require reader permission. The content endpoint additionally verifies completion, project ownership, output availability, declared media type, configured maximum size, and SHA-256 before serving a generated filename from a private temporary path. A terminal retry submits a new idempotent request while preserving normalized options. Existing XLSX→CSV, CSV→JSON, and JSON→CSV endpoints remain compatible.

The React file list now links CSV, JSON, and XLSX files to registry discovery. The shared discovery view provides encoding/delimiter/header controls where applicable; XLSX requires an existing extraction and offers worksheet selection. One format-neutral status page covers queued/running/completed/failed states, output metadata, retry-by-resubmission, and authorized downloads.

## Security, provenance, and resource controls

- Source assets and extraction records are never modified by conversion; output artifacts have their own assets and hashes.
- CSV/JSON conversion verifies source bytes against the registered checksum. XLSX extraction provenance is checked at admission and execution; all output provenance is checked during completion.
- Parser errors and internal diagnostics are mapped to safe stable operation error codes; unsupported formats/options are rejected rather than silently coerced.
- XLSX output is protected from formula execution, HTML content is escaped, download paths are server-generated, and downloads revalidate output size and hash.
- Existing `PROCESSING_CSV_*` bounds and `PROCESSING_XLSX_MAX_OUTPUT_BYTES` are reused; JSON nesting is capped at 64 levels.
- Application bounds do not provide a hard process CPU/RSS sandbox. Deployments requiring hard isolation must additionally apply OS/container quotas.

## Verification results

The figures below are the original M6 closeout evidence at baseline `855b7dae86498d382c8ad162937216243088229c`; they are retained as historical results. The final stabilization rerun is recorded separately below.

- **Backend:** `pytest tests -q` — **991 passed, 15 skipped**. Skips are Windows symbolic-link capability skips; the suite includes every adapter, registry pair, generic API contracts/authentication, worker success/failure, idempotency, output publication/provenance, and storage cleanup coverage.
- **Frontend:** `npm run test -- --run` — **108 passed across 23 files**.
- **Ruff:** `ruff check backend tests` — passed.
- **Mypy:** `mypy backend` — passed, 153 source files.
- **TypeScript and production build:** `npm run build` (`tsc -b && vite build`) — passed.
- **OpenAPI:** generated API parity passed: 45 paths, 56 operations, 81 component schemas, and 179 local references.
- **PostgreSQL and migrations:** the disposable PostgreSQL integration database was migrated and exercised by the full suite; `alembic check` reports **No new upgrade operations detected**. The original run emitted the FK-cycle warning; final stabilization removed that metadata warning without adding or rewriting a migration.
- **Diff hygiene:** `git diff --check` — passed.
- **Microsoft Edge:** local authenticated UI journey covered project/file screens, upload and XLSX extraction, CSV/JSON/XLSX transformation discovery, representative XLSX/JSON/CSV/HTML executions, operation statuses, and output downloads. Downloaded XLSX and HTML responses were inspected in Edge; JSON output content was parsed and asserted in backend integration tests. A content request without authentication returned **401**. Existing project, extraction, AI-capability, and search UI requests were observed without regressions.
- **Source immutability:** the backend lifecycle test confirms source bytes, size, and SHA-256 remain unchanged while the published output is a distinct asset.

## Documentation and migration outcome

Updated `README.md`, `docs/ARCHITECTURE.md`, `docs/DATA_FLOW.md`, `docs/OPERATIONS.md`, and `docs/ROADMAP.md`; added `docs/TRANSFORMATIONS.md`. No schema change was required, so no Alembic migration was added. This closeout records the verified acceptance result rather than the earlier three-pair Sprint 19 implementation snapshot.

## Limitations and deferred work

M6 does not include HTML as a source format, other spreadsheet formats, PDF/DOCX transformations, transformation chaining, inline previews, or OS-level parser sandboxing. These are intentionally deferred; no M9 search/retrieval, M10, or M11 work is included.

## M0–M8 stabilization revalidation (2026-12-15)

- Backend: 1,000 passed, 15 Windows symbolic-link skips, 0 failed on disposable PostgreSQL 17/Redis.
- Frontend: 113 Vitest tests passed across 23 files; TypeScript and production build passed (137 modules).
- Ruff lint/format passed across all 264 Python files; mypy passed for 154 backend source files.
- OpenAPI parity passed with 46 paths, 57 operations, 81 schemas, and 180 local references.
- Fresh database migrations through `c8d41e7f2a90` and `alembic check` passed with no schema drift or FK-cycle warning.
- Edge replay exercised login, existing project/file flows, CSV/JSON/XLSX/HTML transformation routes, output responses, PDF full-text search, and deterministic mock AI, but did not complete source deletion/revocation or a live worker interruption. The current browser evidence is partial and is not represented as a complete M6 journey.
- `npm ci` did not complete on the existing Windows worktree because a native `lightningcss` file was locked; a clean-checkout installation remains unverified.

See `docs/M0_M8_FINAL_STABILIZATION_CLOSEOUT.md` for the acceptance matrix, precise browser evidence, root causes, and final verdict.