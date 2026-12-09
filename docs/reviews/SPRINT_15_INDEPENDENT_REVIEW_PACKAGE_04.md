# Frontend Evidence — CSV Upload, Status, Results, Activity

This appendix maps the complete current frontend source and tests to the Sprint 15 changes. Each relative source link opens the complete file in this checkout; focused code snippets below show the key API and navigation contracts.

## Browser-to-API flow

1. The project-files page accepts `.csv`, maps `.csv` to the `csv` extraction kind, and offers the extraction action only for available files when the existing project-access hook allows writes. It starts the existing generic processing operation and navigates to its status page.
2. The generic operation status page polls active states. A completed `csv_extraction` links to the existing result route with kind `csv`; failures show only the safe error code, and retry-wait remains in the polling state.
3. The extraction results dispatcher selects `CsvExtractionResults`. It pages over rows using the API's exclusive `after_sequence` and displays cell values as React text in a named, focusable, scrollable semantic table.
4. The file activity page lists CSV through the existing generic processing-operation source and sends its details link to the generic operation status route.

Client route protection and `canWrite` only shape the UI. The API independently enforces reader/writer membership; a caller cannot gain access by navigating directly to a client route.

## Complete current frontend source files

| Concern | Full source |
|---|---|
| CSV picker, start action, activity link, existing project-files pagination | [`project-files-page.tsx`](../../apps/web/src/features/files/project-files-page.tsx) |
| CSV typed operation kind and `POST` / file activity API methods | [`files.ts`](../../apps/web/src/api/files.ts) |
| CSV result query contract and keyset request | [`extractions.ts`](../../apps/web/src/api/extractions.ts) |
| Protected activity/status/extraction routes | [`routes.tsx`](../../apps/web/src/app/routes.tsx) |
| Polling and completed CSV results link | [`processing-status-page.tsx`](../../apps/web/src/features/processing/processing-status-page.tsx) |
| Existing result dispatcher with CSV component branch | [`extraction-results-page.tsx`](../../apps/web/src/features/files/extraction-results-page.tsx) |
| Complete CSV loading/error/empty/table/paging implementation | [`csv-extraction-results.tsx`](../../apps/web/src/features/files/csv-extraction-results.tsx) |
| Existing activity display and deep links | [`file-activity-page.tsx`](../../apps/web/src/features/files/file-activity-page.tsx) |
| Generated OpenAPI declarations | [`schema.d.ts`](../../apps/web/src/api/generated/schema.d.ts) |

The CSV row view uses these typed calls:

```ts
export type ExtractionKind = "pdf" | "docx" | "xlsx" | "csv";

startExtraction(fileAssetId: string, kind: ExtractionKind): Promise<ProcessingOperationResponse> {
  return apiPost(`/files/${encodeURIComponent(fileAssetId)}/${kind}-extraction`);
}

csv(fileAssetId: string, limit = 100, afterSequence = 0): Promise<CsvExtractionPage> {
  const query = new URLSearchParams({
    limit: String(limit),
    after_sequence: String(afterSequence),
  });
  return apiGet(`/files/${encodeURIComponent(fileAssetId)}/csv-extraction?${query.toString()}`);
}
```

The complete table component is linked above. Review points in it include the `aria-label="Scrollable extracted CSV rows"` region, `tabIndex={0}`, table caption/headers, `aria-live` page number, and interpolation of cell strings as ordinary React children. No formula interpreter or raw HTML insertion is present. Formula-like text is inert in this preview; future spreadsheet export would require separate injection mitigation.

## Frontend test source and coverage

| Test file | Covered behavior |
|---|---|
| [`csv-extraction-results.test.tsx`](../../apps/web/src/features/files/csv-extraction-results.test.tsx) | Loading, empty CSV, escaped script-like and formula-like text, accessible scroll region, exclusive cursor paging in both directions, retryable 409 and activity link. |
| [`project-files-page.test.tsx`](../../apps/web/src/features/files/project-files-page.test.tsx) | `.csv` picker acceptance, CSV admission/status navigation, existing project-files pagination URL, activity links, and no activity-list API query. |
| [`processing-status-page.test.tsx`](../../apps/web/src/features/processing/processing-status-page.test.tsx) | Completed CSV result link, safe terminal malformed code, no result link before success, retry-wait active polling. |
| [`file-activity-page.test.tsx`](../../apps/web/src/features/files/file-activity-page.test.tsx) | CSV processing label/status/details navigation plus activity loading/empty/error and cursor pages. |
| [`extraction-results-page.test.tsx`](../../apps/web/src/features/files/extraction-results-page.test.tsx) | Existing extraction results regressions; full current test remains available at this link. |

Recorded frontend result: `npm --prefix 'apps/web' run 'test'` — **54 passed, 0 failed across 11 test files**. The app-scoped TypeScript check and production build also passed; exact commands/results are in package 01.

## Relevant integration changes

`apps/web/src/app/routes.tsx` imports `FileActivityPage` and nests `/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/activity` and `/.../extractions/:kind` under `ProtectedRoute`.

`apps/web/src/features/files/extraction-results-page.tsx` adds:

```tsx
if (kind === "csv") {
  return <CsvExtractionResults fileAssetId={fileAssetId} workspaceId={workspaceId} projectId={projectId} />;
}
```

`apps/web/src/features/processing/processing-status-page.tsx` maps `csv_extraction` to `csv`; only when `status === "completed"` does it render “View extracted rows”. It retains the existing shared `getOperationPollInterval` behavior for active and retry-wait operation states.

## Review boundaries

- The upload accept attribute and file extension mapping are convenience affordances only; server parsing and stored-byte checks determine validity.
- The frontend test suite passed, but these tests use mocked HTTP responses. They do not prove the real API, authorization, persistence, or migration works against PostgreSQL.
- No frontend implementation changes were made while preparing this package.