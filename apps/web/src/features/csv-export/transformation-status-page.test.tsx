import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { TransformationStatusPage } from "@/features/csv-export/transformation-status-page";

function renderTransformationStatus() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        initialEntries={[
          "/workspaces/workspace-1/projects/project-1/files/asset-1/transformations/transformation-1",
        ]}
      >
        <Routes>
          <Route
            path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/transformations/:transformationId"
            element={<TransformationStatusPage />}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function transformationResponse(
  status: string,
  outputStatus: string | null,
  lastErrorCode: string | null = null,
) {
  return {
    id: "transformation-1",
    source_file_asset_id: "asset-1",
    transformation_identifier: "xlsx-to-csv",
    transformation_options: {},
    worksheet_id: "worksheet-1",
    worksheet_name: "Summary",
    processing_operation_id: "operation-1",
    processing_operation_status: status,
    processing_operation_attempt_count: 2,
    processing_operation_last_error_code: lastErrorCode,
    output_file_asset_id: outputStatus ? "output-1" : null,
    output_file_asset: outputStatus ? {
      id: "output-1",
      project_id: "project-1",
      original_filename: "summary.csv",
      original_extension: ".csv",
      declared_media_type: "text/csv",
      size_bytes: 20,
      sha256: "b".repeat(64),
      status: outputStatus,
      created_at: "2026-01-01T00:00:00Z",
    } : null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("CSV transformation status", () => {
  it("blocks downloading until the completed output asset is available", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify(transformationResponse("completed", "registered")), { status: 200 }),
    ));
    renderTransformationStatus();

    expect(await screen.findByText("The transformed output is not available for download yet.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Download transformed file" })).toBeDisabled();
  });

  it("shows terminal transformation failure codes", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response(JSON.stringify(transformationResponse("failed", null, "csv_write_failed")), { status: 200 }),
    ));
    renderTransformationStatus();

    expect(await screen.findByText("Failure code: csv_write_failed")).toBeVisible();
    expect(screen.getByRole("button", { name: "Download transformed file" })).toBeDisabled();
  });

  it("downloads a completed CSV with bearer auth and its attachment filename", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input) === "/api/files/asset-1/transformations/transformation-1") {
        return Promise.resolve(new Response(JSON.stringify(transformationResponse("completed", "available")), {
          status: 200,
        }));
      }
      if (String(input) === "/api/files/asset-1/transformations/transformation-1/content") {
        return Promise.resolve(new Response("name,value\nalpha,1\n", {
          status: 200,
          headers: {
            "Content-Type": "text/csv",
            "Content-Disposition": 'attachment; filename="summary.csv"',
          },
        }));
      }
      throw new Error(`Unexpected request: ${String(input)}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const createObjectURL = vi.fn().mockReturnValue("blob:csv-download");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { createObjectURL, revokeObjectURL });
    setAccessToken("download-token");
    const clickedAnchors: HTMLAnchorElement[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      clickedAnchors.push(this);
    });
    renderTransformationStatus();

    fireEvent.click(await screen.findByRole("button", { name: "Download transformed file" }));

    expect(await screen.findByText("Output: summary.csv · 20 bytes")).toBeVisible();
    expect(await screen.findByRole("button", { name: "Download transformed file" })).toBeEnabled();
    await screen.findByRole("heading", { name: "CSV transformation" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const contentRequest = fetchMock.mock.calls.find(([input]) => String(input).endsWith("/content"));
    expect(new Headers(contentRequest?.[1]?.headers).get("Accept")).toBe("text/csv");
    expect(new Headers(contentRequest?.[1]?.headers).get("Authorization")).toBe("Bearer download-token");
    expect(contentRequest?.[1]?.credentials).toBe("omit");
    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(clickedAnchors[0]?.download).toBe("summary.csv");
    expect(clickedAnchors[0]?.href).toBe("blob:csv-download");
  });

  it("retries a failed transformation with its original options", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/files/asset-1/transformations/transformation-1") {
        return Promise.resolve(new Response(JSON.stringify(transformationResponse(
          "failed",
          null,
          "TRANSFORMATION_MALFORMED_INPUT",
        )), { status: 200 }));
      }
      if (path === "/api/files/asset-1/transformations") {
        expect(init?.method).toBe("POST");
        expect(JSON.parse(String(init?.body))).toEqual({
          transformation_identifier: "xlsx-to-csv",
          worksheet_id: "worksheet-1",
          options: {},
        });
        return Promise.resolve(new Response(JSON.stringify({
          ...transformationResponse("queued", null),
          id: "transformation-2",
          worksheet_id: null,
          worksheet_name: null,
        }), { status: 202 }));
      }
      if (path === "/api/files/asset-1/transformations/transformation-2") {
        return Promise.resolve(new Response(JSON.stringify({
          ...transformationResponse("queued", null),
          id: "transformation-2",
          worksheet_id: null,
          worksheet_name: null,
        }), { status: 200 }));
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("crypto", { randomUUID: () => "retry-key" });
    renderTransformationStatus();

    fireEvent.click(await screen.findByRole("button", { name: "Retry transformation" }));

    expect(await screen.findByText("Status: queued")).toBeVisible();
    expect(fetchMock.mock.calls.some(([, init]) =>
      new Headers(init?.headers).get("Idempotency-Key") === "retry-key",
    )).toBe(true);
  });
});