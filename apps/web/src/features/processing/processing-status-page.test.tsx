import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/api/client";
import { ProcessingStatusPage } from "@/features/processing/processing-status-page";

afterEach(() => {
  setAccessToken(null);
  vi.unstubAllGlobals();
});

describe("processing status page", () => {
  it("shows terminal failure codes and does not display active polling", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "operation-1",
          file_asset_id: "asset-1",
          operation_type: "pdf_extraction",
          status: "failed",
          attempt_count: 2,
          last_error_code: "pdf_parse_failed",
          last_error: "secret parser traceback",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/operation-1",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Failure code: pdf_parse_failed")).toBeVisible();
    expect(screen.getByText(
      "The file may be malformed, encrypted, or in an unsupported format. Check the original file and try a valid copy.",
    )).toBeVisible();
    expect(screen.queryByText("secret parser traceback")).not.toBeInTheDocument();
    expect(screen.queryByText("Status refreshes automatically while active.")).not.toBeInTheDocument();
  });

  it("links completed CSV operations to extracted rows", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "csv-operation",
          file_asset_id: "asset-1",
          operation_type: "csv_extraction",
          status: "completed",
          attempt_count: 1,
          last_error_code: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:01:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/csv-operation",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("link", { name: "View extracted rows" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/asset-1/extractions/csv",
    );
  });

  it("shows terminal CSV failure codes without offering unavailable rows", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "csv-operation",
          file_asset_id: "asset-1",
          operation_type: "csv_extraction",
          status: "failed",
          attempt_count: 1,
          last_error_code: "CSV_MALFORMED",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:01:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/csv-operation",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Failure code: CSV_MALFORMED")).toBeVisible();
    expect(screen.queryByRole("link", { name: "View extracted rows" })).not.toBeInTheDocument();
  });

  it("keeps retry-wait CSV operations in the active polling state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "csv-operation",
          file_asset_id: "asset-1",
          operation_type: "csv_extraction",
          status: "retry_wait",
          attempt_count: 2,
          last_error_code: "CSV_EXTRACTION_FAILED",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:01:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/csv-operation",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Status: retry wait")).toBeVisible();
    expect(screen.getByText("Status refreshes automatically while active.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "View extracted rows" })).not.toBeInTheDocument();
  });

  it("links completed text extraction operations to their line preview", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({
          id: "text-operation",
          file_asset_id: "asset-1",
          operation_type: "txt_extraction",
          status: "completed",
          attempt_count: 1,
          last_error_code: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:01:00Z",
        }), { status: 200 }),
      ),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          initialEntries={[
            "/workspaces/workspace-1/projects/project-1/files/asset-1/operations/text-operation",
          ]}
        >
          <Routes>
            <Route
              path="/workspaces/:workspaceId/projects/:projectId/files/:fileAssetId/operations/:operationId"
              element={<ProcessingStatusPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("link", { name: "View extracted text" })).toHaveAttribute(
      "href",
      "/workspaces/workspace-1/projects/project-1/files/asset-1/extractions/txt",
    );
  });
});