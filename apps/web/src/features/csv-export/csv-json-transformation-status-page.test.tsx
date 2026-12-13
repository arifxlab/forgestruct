import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { transformationsApi } from "@/api/transformations";
import { CsvJsonTransformationStatusPage } from "@/features/csv-export/csv-json-transformation-status-page";

function renderStatusPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[
          "/workspaces/workspace-1/projects/project-1/files/file-1/csv-json-transformations/transformation-1",
        ]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/csv-json-transformations/:transformationId"
            element={<CsvJsonTransformationStatusPage />}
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
    transformation_identifier: "csv-to-json",
    processing_operation_id: "operation-1",
    processing_operation_status: "completed",
    processing_operation_attempt_count: 1,
    processing_operation_last_error_code: null,
    output_file_asset_id: "output-1",
    output_file_asset: {
      id: "output-1",
      project_id: "project-1",
      original_filename: "report.json",
      original_extension: ".json",
      declared_media_type: "application/json",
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

describe("CSV JSON transformation status", () => {
  it("requests JSON content using the file-scoped content endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("[]\n", {
      status: 200,
      headers: { "Content-Disposition": 'attachment; filename="report.json"' },
    }));
    vi.stubGlobal("fetch", fetchMock);

    const download = await transformationsApi.downloadCsvJson("file-1", "transformation-1");

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/api/files/file-1/csv-json-transformations/transformation-1/content",
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Accept")).toBe("application/json");
    expect(download.filename).toBe("report.json");
  });

  it("previews the completed JSON output", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      if (String(input) === "/api/files/file-1/csv-json-transformations/transformation-1") {
        return Promise.resolve(new Response(JSON.stringify(statusResponse()), { status: 200 }));
      }
      throw new Error(`Unexpected request: ${String(input)}`);
    });
    const downloadOutput = vi.spyOn(transformationsApi, "downloadCsvJson").mockResolvedValue({
      blob: {
        text: vi.fn().mockResolvedValue('[{"name":"Ada"}]\n'),
      } as unknown as Blob,
      filename: "report.json",
    });
    vi.stubGlobal("fetch", fetchMock);
    renderStatusPage();

    expect(await screen.findByText("Output: report.json · 20 bytes")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Preview JSON" }));

    expect(await screen.findByText('[{"name":"Ada"}]')).toBeVisible();
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(downloadOutput).toHaveBeenCalledTimes(1);
    expect(downloadOutput).toHaveBeenCalledWith("file-1", "transformation-1");
  });

  it("does not offer output access until the registered asset is available", async () => {
    const pending = statusResponse();
    pending.output_file_asset = { ...pending.output_file_asset!, status: "registered" };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify(pending), { status: 200 }),
    ));
    renderStatusPage();

    expect(await screen.findByText("The JSON output is not available for preview or download yet.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Download JSON" })).toBeDisabled();
  });
});