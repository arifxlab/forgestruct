# Transformation API and usage

ForgeStruct transformations are deterministic, registry-backed conversions. Capability discovery, admission, worker execution, output publication, status, and download share the existing `XLSX_CSV_TRANSFORMATION` PostgreSQL operation and fenced storage-write-intent lifecycle. Original file assets are immutable; every result is a separate derived asset in the same project.

## Supported matrix

| Source | Target | Identifier | Semantics |
|---|---|---|---|
| XLSX | CSV | `xlsx-to-csv` | One selected worksheet; persisted cell values only; formulas use cached values and are never evaluated. |
| CSV | JSON | `csv-to-json` | Bounded CSV rows become a JSON array of records when headers are enabled, otherwise arrays of strings. |
| JSON | CSV | `json-to-csv` | A JSON array of objects becomes deterministic CSV; values that could be formulas are escaped. |
| CSV | XLSX | `csv-to-xlsx` | CSV records become strings in a single worksheet; no cell is interpreted as a formula. |
| JSON | XLSX | `json-to-xlsx` | Uses the JSON-to-CSV record contract, then writes safe text cells. |
| XLSX | JSON | `xlsx-to-json` | Completed persisted workbook extraction becomes JSON with sparse row/column coordinates and cached formula values only. |
| JSON | HTML | `json-to-html` | Any valid JSON value is rendered as escaped, deterministic text in a static HTML document. |
| CSV | HTML | `csv-to-html` | Bounded CSV values are escaped in a static table; the first row is a header by default. |

PDF/DOCX conversions, HTML as a source format, other spreadsheets, transformation chaining, and inline previews are intentionally unsupported in M6. XLSX → JSON requires completed XLSX extraction; XLSX → CSV additionally requires a worksheet identifier.

## Discover and submit

Discover pairs for a file format in a project the caller can read:

```http
GET /projects/{project_id}/transformation-capabilities?source_format=csv
```

The response is derived from the adapter registry and includes the identifier, source and target format, output extension, and output media type. Submit one discovered capability with project writer access:

```http
POST /files/{file_asset_id}/transformations
Idempotency-Key: 7ed5e898-4c26-4429-a263-d75a765a257c
Content-Type: application/json

{
  "transformation_identifier": "csv-to-html",
  "options": {
    "encoding": "utf-8-sig",
    "delimiter": ",",
    "has_header": true
  }
}
```

Options are allowlisted per capability. Text inputs accept `utf-8` or `utf-8-sig`; CSV inputs additionally accept one safe delimiter character, and CSV → HTML accepts the `has_header` boolean. JSON → CSV uses `include_header` instead. XLSX → CSV requires `worksheet_id`; other conversions reject worksheet selection. Unknown fields, unsupported encodings, unsafe delimiters, and unsupported identifiers are rejected before admission.

The idempotency key is unique within the source asset's project. Reusing the same key and identical source, transformation, worksheet, and normalized options returns the existing operation. Reusing it for different transformation inputs returns a conflict. Submission is durable and returns `202 Accepted` with a `PENDING` operation status; workers may later report `QUEUED`, `PROCESSING`, `COMPLETED`, `FAILED`, or `NEEDS_ATTENTION` according to the shared processing state machine.

## Status and output

Poll a transformation using reader access to the source file:

```http
GET /files/{file_asset_id}/transformations/{transformation_id}
```

The response includes the registered identifier and normalized options, operation status and safe failure code, selected worksheet when relevant, and output asset metadata when publication completes. A completed response is not a download authorization by itself; the content route independently enforces reader access, completed operation state, project ownership, output availability, declared media type, configured size bounds, and the published output's SHA-256.

```http
GET /files/{file_asset_id}/transformations/{transformation_id}/content
```

The response is an attachment using the registry-declared media type and a generated filename. Retry a terminal failure by submitting a new request with a new idempotency key and the same transformation, worksheet, and normalized options. Existing XLSX → CSV, CSV → JSON, and JSON → CSV API endpoints remain available for compatibility; the capability-driven frontend uses the common status and download workflow.

## Resource and safety behavior

CSV and JSON source size, row, column, cell, cell-byte, and output limits use the existing `PROCESSING_CSV_*` configuration; XLSX output is bounded by `PROCESSING_XLSX_MAX_OUTPUT_BYTES` and spreadsheet row/column maxima. JSON nesting is limited to 64 levels. Source byte hashes are checked against registered metadata before conversion; XLSX-derived transformations additionally require extraction provenance to match the original workbook hash. Output publication remains fenced and idempotent through the existing storage-intent mechanism.

HTML output contains escaped text only, not scripts, links, or executable source content. XLSX output cells are strings; formulas are not evaluated. XLSX → JSON exports cached values only. These application bounds do not provide a hard OS CPU/RSS sandbox; deployments requiring hard isolation must additionally set container or operating-system resource limits.