import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { transformationsApi } from "@/api/transformations";
import { JsonCsvTransformationStatusPage } from "@/features/csv-export/json-csv-transformation-status-page";

function renderStatusPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[
          "/workspaces/workspace-1/projects/project-1/files/file-1/json-csv-transformations/transformation-1",
        ]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/json-csv-transformations/:transformationId"
            element={<JsonCsvTransformationStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function statusResponse() {
  return {
    id: "transformation-1",
    source_file_asset_id: "file-1",
    transformation_identifier: "json-to-csv",
    processing_operation_id: "operation-1",
    processing_operation_status: "completed",
    processing_operation_attempt_count: 1,
    processing_operation_last_error_code: null,
    output_file_asset_id: "output-1",
    output_file_asset: {
      id: "output-1",
      project_id: "project-1",
      original_filename: "records.csv",
      original_extension: ".csv",
      declared_media_type: "text/csv",
      size_bytes: 20,
      sha256: "a".repeat(64),
      status: "available",
      created_at: "2026-12-13T00:00:00Z",
    },
    created_at: "2026-12-13T00:00:00Z",
    updated_at: "2026-12-13T00:00:00Z",
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("JSON CSV transformation status", () => {
  it("requests CSV content using the file-scoped content endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("name\nAda\n", {
      status: 200,
      headers: { "Content-Disposition": 'attachment; filename="records.csv"' },
    }));
    vi.stubGlobal("fetch", fetchMock);

    const download = await transformationsApi.downloadJsonCsv("file-1", "transformation-1");

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/api/files/file-1/json-csv-transformations/transformation-1/content",
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Accept")).toBe("text/csv");
    expect(download.filename).toBe("records.csv");
  });

  it("previews completed CSV output", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(statusResponse()), { status: 200 }),
    );
    const downloadOutput = vi.spyOn(transformationsApi, "downloadJsonCsv").mockResolvedValue({
      blob: { text: vi.fn().mockResolvedValue("name\nAda\n") } as unknown as Blob,
      filename: "records.csv",
    });
    vi.stubGlobal("fetch", fetchMock);
    renderStatusPage();

    expect(await screen.findByText("Output: records.csv · 20 bytes")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Preview CSV" }));

    expect((await screen.findByLabelText("CSV output preview")).textContent).toBe("name\nAda\n");
    expect(downloadOutput).toHaveBeenCalledWith("file-1", "transformation-1");
  });

  it("does not offer output access until the registered CSV asset is available", async () => {
    const pending = statusResponse();
    pending.output_file_asset = { ...pending.output_file_asset!, status: "registered" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify(pending), { status: 200 }),
    ));
    renderStatusPage();

    expect(await screen.findByText("The CSV output is not available for preview or download yet.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Download CSV" })).toBeDisabled();
  });
});