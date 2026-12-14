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

Schema comparison also reported the existing `file_assets.deleted_at` timezone-type mismatch (`TIMESTAMP(timezone=True)` versus `DateTime()`); this unrelated drift was not changed. Alembic additionally warned about unresolved foreign-key cycles between `file_assets` and `processing_operations` during that check. No follow-up migration was generated for these pre-existing schema issues.

## Limitations and deferred work

- TXT currently supports UTF-8 and BOM-marked UTF-16 only.
- Timeouts on thread-backed parsers bound the caller's wait but do not forcibly terminate a thread that is already running; parser ownership and resources remain tracked until it exits.
- The existing `file_assets.deleted_at` timezone-type drift remains unchanged; Alembic also reported the foreign-key-cycle warning noted above.
- OCR, scanned-document recognition, image extraction, advanced reconstruction, AI extraction, embeddings, and XLS/XLSB processing remain future work outside M5.
- Spreadsheet editing, formatting, charts, and formula calculation also remain future work outside M5.
