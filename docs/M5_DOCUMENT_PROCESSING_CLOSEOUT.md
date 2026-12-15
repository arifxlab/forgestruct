# ForgeStruct M5 — Document Processing & Extraction Closeout

**Status:** Complete

**Milestone:** M5 — Document Processing and Extraction

**Closeout date:** 2026-12-14

## Summary

M5 delivers durable, bounded extraction for PDF, DOCX, XLSX, CSV, and TXT. Results retain format-appropriate structure and are available through authorized APIs and the web application. Existing processing-operation infrastructure is reused for admission, worker execution, retries, leases, and fenced completion; no parallel processing system was introduced.

## Delivered capabilities

| Format | Persisted extraction representation |
|---|---|
| PDF | Document metadata and ordered page-level extracted content. |
| DOCX | Core properties and ordered paragraphs, headings, and table content. |
| XLSX | Workbook metadata, ordered worksheets, and typed cell/formula content. |
| CSV | Detected encoding and delimiter with persisted, paginated rows. |
| TXT | Detected supported encoding, character and line counts, and ordered, paginated lines. |

The representations remain format-specific rather than flattening every document into a common structure that would discard useful information.

## Shared extraction lifecycle and contract

- Available registered assets are submitted as durable processing operations and handled by the existing worker lifecycle, including retries, renewable leases, and generation-fenced completion.
- Successful results are persisted in format-specific relational models. Completion and result persistence use the existing fenced transaction boundaries so stale workers cannot publish successful results.
- Extraction API responses share provenance fields: `file_asset_id`, `processing_operation_id`, `source_sha256`, `extractor_version`, and `created_at`. Historical results without recorded provenance retain the `legacy` extractor-version marker.
- Operation status and safe failure codes provide diagnostics for processing failures; result endpoints do not present incomplete extraction as a successful result.
- Parsers apply configured input, output, archive, structure, and execution-time bounds appropriate to each format. TXT defaults are 20 MiB input, 20 MiB UTF-8 output, 100,000 lines, and a 60-second asynchronous wait. Large row, cell, and line results use bounded pagination.
- The web application presents extraction status and failures alongside persisted, format-specific results and provenance, with links to the associated processing operation.

## Verification evidence

The following verification was reported for the completed M5 implementation:

| Area | Result |
|---|---|
| Backend unit suite (`uv run --no-sync pytest tests/unit`) | 789 passed, 15 skipped. |
| TXT PostgreSQL/storage/API/worker integration (`tests/integration/test_txt_extraction_integration.py`) | 3 passed against disposable PostgreSQL and isolated storage fixtures. |
| Processing-operation admission integration | 8 passed. |
| Authorization integration | Passed. |
| Focused frontend extraction/status/file-list tests | 18 passed. |
| Production frontend build | TypeScript compilation and Vite build passed. |
| Ruff lint and format checks | Passed for the changed Python files. |
| `git diff --check` | Passed. |

Migration `f0e2d17c8a9b` (`add_extraction_provenance_and_txt`) was applied and verified on a disposable PostgreSQL database only. It adds shared extraction provenance and TXT extraction persistence and operation support. No shared development database was migrated.

The original M5 verification reported `file_assets.deleted_at` timezone drift and an Alembic foreign-key-cycle warning. Final stabilization revalidation on a fresh PostgreSQL 17 database found no schema drift or cycle warning after making the existing named deletion-operation foreign key use `use_alter=True`; no migration revision or history was changed.

## Limitations and deferred work

- TXT currently supports UTF-8 and BOM-marked UTF-16 only.
- Timeouts on thread-backed parsers bound the caller's wait but do not forcibly terminate a thread that is already running; parser ownership and resources remain tracked until it exits.
- OS-level parser sandboxing and hard memory/CPU limits remain outside M5; the historical Alembic warning is resolved as documented above.
- OCR, scanned-document recognition, image extraction, advanced reconstruction, AI extraction, embeddings, and XLS/XLSB processing remain future work outside M5.
- Spreadsheet editing, formatting, charts, and formula calculation also remain future work outside M5.

## Stabilization revalidation (2026-12-15)

- Backend: 1,000 passed, 15 Windows symbolic-link skips, 0 failed on the disposable PostgreSQL 17/Redis setup.
- Frontend: 113 Vitest tests passed across 23 files; TypeScript and the production Vite build passed.
- Static checks: Ruff lint and format passed across all 264 Python files; mypy passed for 154 backend source files.
- OpenAPI parity passed with 46 paths, 57 operations, 81 schemas, and 180 local references.
- `alembic upgrade head` applied all 19 revisions to a fresh database; `alembic check` reported no new upgrade operations and no cycle warning.
- The complete browser extraction replay was not repeated; see `docs/M0_M8_FINAL_STABILIZATION_CLOSEOUT.md` for current browser evidence and limitations.
