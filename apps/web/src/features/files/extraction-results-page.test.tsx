import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { ExtractionResultsPage } from "@/features/files/extraction-results-page";
import { TransformationStatusPage } from "@/features/csv-export/transformation-status-page";

function renderResults(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[path]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/extractions/:kind"
            element={<ExtractionResultsPage />}
          />
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformations/:transformationId"
            element={<TransformationStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status });
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("extraction results", () => {
  it("renders PDF pages with metadata and explicit empty-page text", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      id: "extraction-1",
      file_asset_id: "asset-1",
      processing_operation_id: "operation-1",
      source_sha256: "a".repeat(64),
      extractor_version: "1.0",
      created_at: "2026-01-01T00:00:00Z",
      title: "Quarterly report",
      author: "Analyst",
      subject: null,
      creator: null,
      producer: null,
      page_count: 2,
      pages: [
        { page_number: 1, text: "Revenue increased." },
        { page_number: 2, text: "" },
      ],
    })));
    renderResults("/workspaces/workspace-1/projects/project-1/files/asset-1/extractions/pdf");

    expect(await screen.findByText("Quarterly report")).toBeVisible();
    expect(screen.getByText("Revenue increased.")).toBeVisible();
    expect(screen.getByText("No text on this page.")).toBeVisible();
  });

  it("renders ordered DOCX blocks and table cells", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      id: "extraction-2",
      file_asset_id: "asset-2",
      processing_operation_id: "operation-2",
      source_sha256: "b".repeat(64),
      extractor_version: "1.0",
      created_at: "2026-01-02T00:00:00Z",
      title: "Procedure",
      subject: null,
      author: "Editor",
      keywords: null,
      comments: null,
      category: null,
      content_status: null,
      identifier: null,
      language: "en",
      last_modified_by: null,
      last_printed: null,
      document_created_at: null,
      document_modified_at: null,
      revision: null,
      version: null,
      blocks: [
        {
          sequence_number: 2,
          block_type: "paragraph",
          style: null,
          text: "Last paragraph",
          table_data: null,
        },
        {
          sequence_number: 1,
          block_type: "table",
          style: null,
          text: "",
          table_data: [["Step", "Action"], ["1", "Inspect"]],
        },
      ],
    })));
    renderResults("/workspaces/workspace-1/projects/project-1/files/asset-2/extractions/docx");

    const tableCell = await screen.findByText("Inspect");
    const paragraph = screen.getByText("Last paragraph");
    expect(tableCell).toBeVisible();
    expect(tableCell.compareDocumentPosition(paragraph) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("selects XLSX worksheets and pages cells with row/column cursors", async () => {
    const cellPage = (coordinate: string, value: string, nextRow: number | null, nextColumn: number | null) => ({
      items: [{
        row_index: 1,
        column_index: 1,
        coordinate,
        value_type: "string",
        value,
        formula: null,
        cached_value_type: null,
        cached_value: null,
      }],
      limit: 1,
      next_after_row: nextRow,
      next_after_column: nextColumn,
    });
    const cellPages: Record<string, unknown[]> = {
      "worksheet-1": [cellPage("A1", "First", 1, 1), cellPage("A2", "Second", null, null)],
      "worksheet-2": [cellPage("B1", "Other sheet", null, null)],
    };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/files/asset-1/xlsx-extraction") {
        return Promise.resolve(jsonResponse({
          id: "extraction-3",
          file_asset_id: "asset-1",
          processing_operation_id: "operation-3",
          source_sha256: "c".repeat(64),
          extractor_version: "1.0",
          created_at: "2026-01-03T00:00:00Z",
          title: "Workbook",
          creator: "Author",
          workbook_created_at: null,
          workbook_modified_at: null,
          date_system: "1900",
          worksheets: [
            {
              id: "worksheet-1",
              ordinal: 1,
              name: "Summary",
              visibility: "visible",
              min_row: 1,
              max_row: 2,
              min_column: 1,
              max_column: 2,
            },
            {
              id: "worksheet-2",
              ordinal: 2,
              name: "Details",
              visibility: "visible",
              min_row: 1,
              max_row: 1,
              min_column: 1,
              max_column: 1,
            },
          ],
        }));
      }
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({ items: [{ id: "workspace-1", name: "Research", role: "viewer" }] }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "project-1",
            workspace_id: "workspace-1",
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/projects/project-1/transformation-capabilities?source_format=xlsx") {
        return Promise.resolve(jsonResponse({
          items: [{
            identifier: "xlsx-to-csv",
            source_format: "xlsx",
            target_format: "csv",
            output_extension: ".csv",
            output_media_type: "text/csv",
          }],
          source_formats: ["xlsx"],
          target_formats: ["csv"],
        }));
      }
      if (url.startsWith("/api/files/asset-1/xlsx-extraction/worksheets/")) {
        const path = new URL(url, "http://test").pathname;
        const worksheetId = path.split("/")[6];
        const params = new URL(url, "http://test").searchParams;
        const pages = cellPages[worksheetId];
        const index = params.has("after_row") ? 1 : 0;
        const result = pages?.[index];
        if (result) {
          return Promise.resolve(jsonResponse(result));
        }
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderResults("/workspaces/workspace-1/projects/project-1/files/asset-1/extractions/xlsx");

    expect(await screen.findByText("First")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Second")).toBeVisible();
    const nextCellRequest = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("after_row=1"),
    );
    expect(nextCellRequest).toBeDefined();
    expect(String(nextCellRequest?.[0])).toContain("after_column=1");

    fireEvent.change(screen.getByLabelText("Worksheet"), { target: { value: "worksheet-2" } });
    expect(await screen.findByText("Other sheet")).toBeVisible();
    expect(screen.getByRole("option", { name: "Details · visible" })).toBeVisible();
  });

  it("submits an idempotent worksheet transformation and opens its status route", async () => {
    const transformation = {
      id: "transformation-1",
      source_file_asset_id: "asset-1",
      transformation_identifier: "xlsx-to-csv",
      transformation_options: {},
      worksheet_id: "worksheet-1",
      worksheet_name: "Summary",
      processing_operation_id: "operation-1",
      processing_operation_status: "pending",
      processing_operation_attempt_count: 1,
      processing_operation_last_error_code: null,
      output_file_asset_id: null,
      output_file_asset: null,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/files/asset-1/xlsx-extraction") {
        return Promise.resolve(jsonResponse({
          id: "extraction-3",
          file_asset_id: "asset-1",
          processing_operation_id: "operation-3",
          source_sha256: "c".repeat(64),
          extractor_version: "1.0",
          created_at: "2026-01-03T00:00:00Z",
          title: null,
          creator: null,
          workbook_created_at: null,
          workbook_modified_at: null,
          date_system: "1900",
          worksheets: [{
            id: "worksheet-1",
            ordinal: 1,
            name: "Summary",
            visibility: "visible",
            min_row: null,
            max_row: null,
            min_column: null,
            max_column: null,
          }],
        }));
      }
      if (url === "/api/workspaces") {
        return Promise.resolve(jsonResponse({ items: [{ id: "workspace-1", name: "Research", role: "member" }] }));
      }
      if (url === "/api/workspaces/workspace-1/projects") {
        return Promise.resolve(jsonResponse({
          items: [{
            id: "project-1",
            workspace_id: "workspace-1",
            name: "Active project",
            description: null,
            status: "active",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }],
        }));
      }
      if (url === "/api/projects/project-1/transformation-capabilities?source_format=xlsx") {
        return Promise.resolve(jsonResponse({
          items: [{
            identifier: "xlsx-to-csv",
            source_format: "xlsx",
            target_format: "csv",
            output_extension: ".csv",
            output_media_type: "text/csv",
          }],
          source_formats: ["xlsx"],
          target_formats: ["csv"],
        }));
      }
      if (url.startsWith("/api/files/asset-1/xlsx-extraction/worksheets/")) {
        return Promise.resolve(jsonResponse({
          items: [],
          limit: 100,
          next_after_row: null,
          next_after_column: null,
        }));
      }
      if (url === "/api/files/asset-1/xlsx-csv-transformations" && init?.method === "POST") {
        return Promise.resolve(jsonResponse(transformation, 202));
      }
      if (url === "/api/files/asset-1/transformations/transformation-1") {
        return Promise.resolve(jsonResponse(transformation));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderResults("/workspaces/workspace-1/projects/project-1/files/asset-1/extractions/xlsx");

    fireEvent.click(await screen.findByRole("button", { name: "Export worksheet to CSV" }));

    expect(await screen.findByRole("heading", { name: "CSV transformation" })).toBeVisible();
    expect(await screen.findByText("Status: pending")).toBeVisible();
    const startRequest = fetchMock.mock.calls.find(([input, init]) =>
      String(input) === "/api/files/asset-1/xlsx-csv-transformations" && init?.method === "POST",
    );
    expect(startRequest).toBeDefined();
    expect(new Headers(startRequest?.[1]?.headers).get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/i);
    expect(JSON.parse(String(startRequest?.[1]?.body))).toEqual({ worksheet_id: "worksheet-1" });
  });

  it("renders paginated plain-text lines and source provenance", async () => {
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/files/asset-4/txt-extraction?limit=100&after_sequence=0") {
        return Promise.resolve(jsonResponse({
          id: "text-extraction-1",
          file_asset_id: "asset-4",
          processing_operation_id: "text-operation-1",
          source_sha256: "d".repeat(64),
          extractor_version: "1.0",
          created_at: "2026-01-04T00:00:00Z",
          encoding: "utf-8",
          line_count: 2,
          character_count: 12,
          items: [
            { sequence_number: 1, text: "First line" },
            { sequence_number: 2, text: "Second line" },
          ],
          limit: 100,
          next_after_sequence: null,
        }));
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderResults("/workspaces/workspace-1/projects/project-1/files/asset-4/extractions/txt");

    expect(await screen.findByText("First line")).toBeVisible();
    expect(screen.getByRole("heading", { name: "Plain-text extraction" })).toBeVisible();
    expect(screen.getByText("Second line")).toBeVisible();
    expect(screen.getByText("utf-8")).toBeVisible();
    expect(screen.getByText("1.0")).toBeVisible();
    expect(screen.getByRole("link", { name: "text-operation-1" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/asset-4/operations/text-operation-1",
    );
  });
});